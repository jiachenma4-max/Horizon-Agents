"""長文閱讀模式（doc_digest）：把放不進 L1 的長文件（整部小說、長報告）分段讀完。

做法（map-reduce）：
  1. 抽取全文，按段落切成約 chunk_tokens 的段；
  2. 逐段調用模型（輔助槽位 slot 1、不思考）：輸入 = 之前各段的筆記 + 這一段原文，輸出 = 這一段的筆記。
     筆記只追加，所以「系統提示 + 舊筆記」這段前綴每次都能命中 KV 快取，只需預填新原文；
  3. 全部讀完後，根據全部筆記整合一份全書概覽，作為工具結果交回主對話；完整筆記寫進工作區 notes/。
主對話的上下文只增加一份概覽（幾千 tokens），不會被整本書塞滿、也不會觸發壓縮。
進度保存在 data/doc-cache/digest-*.json：中途停止後用同樣參數再調用，會從斷點繼續。
"""
import hashlib
import json
import re
import time
from pathlib import Path

from .config import DATA
from .docreader import extract
from .llm import think_kwargs

NOTE_SYS = """你在逐段閱讀一份長文件（例如一部小說），為之後的整體分析做筆記。
每次會給你：之前各段的筆記（可能沒有）+ 新的一段原文。只為「新的這一段」寫筆記，不要重複之前筆記裏已有的內容。

閱讀目的：{goal}

筆記格式（Markdown，約 500–900 字，按這一段的實際內容取捨）：
- **情節**：這一段發生了什麼，按順序，具體到人物、地點、時間和事件
- **人物**：新出場或有變化的人物（名字、身分、關係、性格和動機的表現）
- **主題 / 寫法**：值得注意的主題、意象、伏筆、敘事手法、語言風格
- **引文**：1–3 句最有代表性的原文，照抄並加引號
- **問題**：前後矛盾、節奏、邏輯、錯字等（沒有就省略這一項）

用與「閱讀目的」相同的語言書寫（繁體 / 簡體跟隨它）。直接輸出筆記，不要開場白和總結語。"""

FINAL_SYS = """下面是你逐段閱讀《{title}》時寫的全部筆記（共 {n} 段）。請整合成一份全書概覽，供之後寫讀後感、回答問題使用。

閱讀目的：{goal}

概覽包含：
1. 全書主線：按章節 / 時間順序的主要情節
2. 主要人物：身分、關係、各自的變化弧線
3. 主題與思想
4. 寫作特色：結構、敘事視角、語言風格
5. 代表性引文：5–10 句，保留原文
6. 優點與問題（含筆記裏記下的前後矛盾等）
7. 整體評價

不超過 3500 字，用與「閱讀目的」相同的語言。直接輸出概覽。"""


class DigestStopped(Exception):
    pass


class Digest:
    def __init__(self, llm, cfg):
        self.llm, self.cfg = llm, cfg

    # ---------------- 切段 ----------------
    def _chunks(self, text, chunk_tokens):
        """按段落切成約 chunk_tokens 的段。先用樣本量出每字 token 數，避免每段都調 tokenize。"""
        sample = text[:30000]
        ratio = max(0.2, self.llm.count(sample) / max(1, len(sample)))  # tokens / 字
        target = int(chunk_tokens / ratio)
        out, i, n = [], 0, len(text)
        while i < n:
            j = min(n, i + target)
            if j < n:  # 往回找段落邊界，找不到再找句號
                k = text.rfind("\n", i + target // 2, j)
                if k < 0:
                    k = max(text.rfind(c, i + target // 2, j) for c in "。！？.!?")
                j = k + 1 if k > 0 else j
            out.append(text[i:j])
            i = j
        return out, ratio

    def _call(self, messages, max_tokens, stop):
        body = {"messages": messages, "max_tokens": max_tokens, "temperature": 0.6, "top_p": 0.95, "top_k": 20,
                "chat_template_kwargs": think_kwargs("off"), "cache_prompt": True, "id_slot": 1}
        text, info = [], None
        for ev, data in self.llm.chat_stream(body, stop):
            if ev == "text":
                text.append(data)
            elif ev == "done":
                info = data
        if info and info.get("finish_reason") == "stopped":
            raise DigestStopped()
        return ("".join(text) or (info or {}).get("content") or "").strip(), (info or {}).get("timings") or {}

    # ---------------- 主流程 ----------------
    def run(self, paths, goal, emit=None, stop=None, between=None, chunk_tokens=16000):
        """paths: [Path]。返回 (概覽, 完整筆記檔路徑, 統計)。被中斷時拋 DigestStopped（進度已保存）。"""
        emit = emit or (lambda ev: None)
        docs = []
        for p in paths:
            d = extract(p)
            parts = [(f"## {u['label']}\n" if len(d["units"]) > 1 else "") + u["text"] for u in d["units"]]
            docs.append((p, "\n\n".join(parts)))
        title = "、".join(p.stem for p in paths)
        if all(len(p.stem) <= 3 for p in paths):  # 1.txt、2.txt 這種檔名看不出書名，改用資料夾名
            title = f"{paths[0].parent.name}（{title}）"

        # 進度檔：同樣的檔案（含修改時間）+ 目的 + 段長 → 同一份進度
        sig = "|".join(f"{p}|{p.stat().st_size}|{p.stat().st_mtime_ns}" for p in paths) + f"|{goal}|{chunk_tokens}"
        state_f = DATA / "doc-cache" / f"digest-{hashlib.sha1(sig.encode('utf-8')).hexdigest()[:16]}.json"
        state = {"notes": [], "final": None}
        if state_f.exists():
            try:
                state = json.loads(state_f.read_text(encoding="utf-8"))
            except ValueError:
                pass

        chunks = []  # (檔名, 段號, 該檔段數, 原文)
        total_tok = 0
        for p, text in docs:
            cs, ratio = self._chunks(text, chunk_tokens)
            total_tok += int(len(text) * ratio)
            chunks += [(p.name, i + 1, len(cs), c) for i, c in enumerate(cs)]
        n = len(chunks)
        done = len(state["notes"])
        sys_msg = {"role": "system", "content": NOTE_SYS.format(goal=goal)}
        t_start = time.time()
        if done < n:
            emit({"type": "notice", "text": f"長文閱讀：{title}，約 {total_tok // 1000}K tokens，分 {n} 段"
                                            + (f"，從第 {done + 1} 段繼續" if done else "")
                                            + f"（預計 {max(1, round(n * 35 / 60))} 分鐘左右）"})
        stats = {"chunks": n, "tokens": total_tok, "prefill": 0, "cache": 0}
        for k in range(done, n):
            if between:
                between()  # 溫度守護等：段與段之間可以暫停
            fname, ci, cn, chunk = chunks[k]
            el = time.time() - t_start
            per = el / (k - done) if k > done else 35
            emit({"type": "phase", "text": f"長文閱讀 {k + 1}/{n}（{fname} 第 {ci}/{cn} 段）· 已用 {int(el // 60)}:{int(el % 60):02d}"
                                           f" · 預計還要約 {max(1, round(per * (n - k) / 60))} 分鐘"})
            prev = "\n\n".join(f"### 第 {x['k']} 段筆記（{x['file']}）\n{x['note']}" for x in state["notes"])
            if len(prev) > 60000:  # 特別長的書：只帶最近的筆記，避免每段的輸入越來越大
                prev = "……（更早的筆記從略）\n\n" + prev[-60000:]
            user = ((f"【之前各段的筆記】\n\n{prev}\n\n" if prev else "")
                    + f"【新的一段原文：第 {k + 1}/{n} 段，{fname} 第 {ci}/{cn} 部分】\n\n{chunk}\n\n"
                    + "請為這一段寫閱讀筆記。")
            note, tm = self._call([sys_msg, {"role": "user", "content": user}], 1400, stop)
            stats["prefill"] += tm.get("prompt_n") or 0
            stats["cache"] += tm.get("cache_n") or 0
            state["notes"].append({"k": k + 1, "file": fname, "part": ci, "note": note})
            state_f.parent.mkdir(parents=True, exist_ok=True)
            state_f.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")

        all_notes = "\n\n".join(f"### 第 {x['k']} 段（{x['file']} 第 {x['part']} 部分）\n{x['note']}" for x in state["notes"])
        if not state.get("final"):
            emit({"type": "phase", "text": f"長文閱讀：{n} 段已讀完，正在整合全書概覽…"})
            final, _ = self._call([{"role": "system", "content": FINAL_SYS.format(title=title, n=n, goal=goal)},
                                   {"role": "user", "content": all_notes}], 5000, stop)
            state["final"] = final
            state_f.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        final = state["final"]

        from .workspace import WS
        safe = re.sub(r'[\\/:*?"<>|\s]+', "_", title)[:40]
        out = WS / "notes" / f"閱讀筆記-{safe}-{time.strftime('%Y%m%d-%H%M')}.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(f"# 《{title}》閱讀筆記\n\n閱讀目的：{goal}\n\n## 全書概覽\n\n{final}\n\n## 分段筆記\n\n{all_notes}\n",
                       encoding="utf-8")
        stats["seconds"] = int(time.time() - t_start)
        return final, out, stats
