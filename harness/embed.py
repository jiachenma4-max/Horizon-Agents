"""可選的 L3 向量索引：用本機 EmbeddingGemma 2（獨立進程、預設 CPU，不搶 LLM 顯存）。
config.json 裏 embedding.enabled=true 才啟用；不可用時自動退回純全文檢索。"""
import itertools
import json
import math
import queue
import subprocess
import threading
from pathlib import Path


class Embedder:
    def __init__(self, store, cfg, log=print):
        self.store, self.cfg, self.log = store, cfg["embedding"], log
        self.proc = None
        self.ready = False
        self.error = None
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self._q = queue.Queue()
        threading.Thread(target=self._boot, daemon=True).start()

    def _boot(self):
        py, model = Path(self.cfg["python"]), Path(self.cfg["model_dir"])
        if not py.exists() or not model.exists():
            self.error = f"找不到向量模型環境：{py} / {model}"
            self.log(self.error)
            return
        worker = Path(__file__).with_name("embed_worker.py")
        try:
            self.proc = subprocess.Popen([str(py), "-I", str(worker), str(model), self.cfg.get("device", "cpu"),
                                         str(self.cfg.get("dimensions", 256))],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        text=True, encoding="utf-8", bufsize=1,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            first = json.loads(self.proc.stdout.readline() or "{}")
            self.ready = bool(first.get("ready"))
            self.log(f"向量索引已就緒（{first.get('device')}）")
        except Exception as e:  # noqa: BLE001
            self.error = str(e)
            self.log(f"向量模型啟動失敗：{e}")
            return
        threading.Thread(target=self._indexer, daemon=True).start()
        for m in self.store.memories_without_vectors(limit=500):
            self._q.put((m["id"], m["title"] + "\n" + m["content"]))

    def _call(self, texts, task):
        with self._lock:
            rid = next(self._ids)
            self.proc.stdin.write(json.dumps({"id": rid, "texts": texts, "task": task}, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()
            out = json.loads(self.proc.stdout.readline())
        if "error" in out:
            raise RuntimeError(out["error"])
        return out["vectors"]

    def _indexer(self):
        while True:
            mid, text = self._q.get()
            try:
                self.store.set_vector(mid, self._call([text[:6000]], "Document")[0])
            except Exception as e:  # noqa: BLE001
                self.log(f"向量化 #{mid} 失敗：{e}")

    def submit(self, mid, text):
        if self.ready:
            self._q.put((mid, text))

    def scores(self, query, session, tiers=("L2", "L3"), top=20):
        if not self.ready:
            return None
        try:
            q = self._call([query], "SearchQuery")[0]
        except Exception:  # noqa: BLE001
            return None
        res = []
        for mid, v in self.store.all_vectors(session, tiers):
            s = sum(a * b for a, b in zip(q, v))
            if s > 0.3:
                res.append((s, mid))
        res.sort(reverse=True)
        return {mid: round(s, 4) for s, mid in res[:top]} or None

    @staticmethod
    def cosine(a, b):
        return sum(x * y for x, y in zip(a, b)) / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)) or 1)
