"""本地 Web 服務：靜態 UI + JSON API + SSE 流。只用標準庫。"""
import base64
import json
import os
import mimetypes
import re
import shutil
import sys
import threading
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import config as C
from . import folders as fd
from . import firstrun
from .agent import Agent, Busy
from .firstrun import problems
from .llm import LLM
from .runtime import Runtime, apply_profile, build_args, find_server, profiles
from .store import Store

if sys.stdout is None or "--log" in sys.argv:
    # pythonw / exe 啟動器下沒有控制台：輸出寫到日誌檔
    (C.DATA / "logs").mkdir(parents=True, exist_ok=True)
    _log = open(C.DATA / "logs" / "harness.log", "a", encoding="utf-8", errors="replace", buffering=1)
    sys.stdout = sys.stderr = _log
elif hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    sys.stderr.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)


class App:
    def __init__(self):
        self.cfg = C.load()
        C.DATA.mkdir(parents=True, exist_ok=True)
        (C.DATA / "media").mkdir(exist_ok=True)
        self.store = Store(C.DATA / "horizon.db")
        self.llm = LLM(self.cfg)
        self.runtime = Runtime(self.cfg)
        self.embedder = None
        if self.cfg["embedding"].get("enabled"):
            from .embed import Embedder
            self.embedder = Embedder(self.store, self.cfg)
            self.store.listeners.append(lambda mid, t, c: self.embedder.submit(mid, t + "\n" + c))
        from .providers.manager import CloudManager
        from .thermal import Thermal
        from .workspace import Workspace
        self.workspace = Workspace(self.store, self.llm)
        self.cloud = CloudManager(self.cfg)
        self.thermal = Thermal(self.cfg)
        # 正在運行的這一輪的事件記錄：任何頁面（重新打開視窗、切走再切回會話）都能接上，從頭重播再實時跟隨
        self.live = None
        self.agent = Agent(self.store, self.llm, self.cfg, self.embedder, runtime=self.runtime,
                           workspace=self.workspace, cloud=self.cloud, thermal=self.thermal)
        self.cloud.start()
        self.thermal.start(lambda: self.agent.busy.locked())
        threading.Thread(target=self._vision_idle_loop, daemon=True).start()

    def _vision_idle_loop(self):
        """按需模式：視覺模組閒置超過 vision_idle_minutes 就卸載回 SSD（重啟為純文字模式）。"""
        while True:
            time.sleep(30)
            r = self.cfg["runtime"]
            if r.get("vision_mode", "on_demand") != "on_demand":
                continue
            idle = time.time() - self.agent.last_vision_use
            if idle < float(r.get("vision_idle_minutes", 10)) * 60 or not self.llm.vision_loaded():
                continue
            if not self.agent.busy.acquire(blocking=False):
                continue
            try:
                self.agent.switch_vision(False)
            except Exception as e:  # noqa: BLE001
                print("卸載視覺模組失敗：", e)
            finally:
                self.agent.busy.release()

    def warmup_async(self):
        """模型載入後預熱：用系統提示 + 工具定義跑一次預填，把 CPU 端的專家權重從 SSD 讀進記憶體，
        避免第一條消息冷啟動（實測冷預填約 100 t/s，熱的 500+ t/s）。走輔助槽位。"""
        def run():
            for _ in range(300):
                if self.llm.health()["ok"]:
                    break
                time.sleep(2)
            else:
                return
            from .budget import SYSTEM_PROMPT
            from .llm import think_kwargs
            from .tools import TOOL_SPECS
            t0 = time.time()
            try:
                filler = (SYSTEM_PROMPT + "\n") * 3
                self.llm.chat({"messages": [{"role": "system", "content": SYSTEM_PROMPT},
                                            {"role": "user", "content": filler + "\n請回答：好"}],
                               "tools": TOOL_SPECS, "max_tokens": 8, "chat_template_kwargs": think_kwargs("off"),
                               "cache_prompt": False, "id_slot": 1}, timeout=600)
                print(f"預熱完成 {time.time() - t0:.1f}s")
            except Exception as e:  # noqa: BLE001
                print("預熱失敗：", e)
        threading.Thread(target=run, daemon=True).start()

    def status(self):
        h = self.llm.health()
        props = self.llm.props(refresh=True) if h["ok"] else None
        r = self.cfg["runtime"]
        exe = find_server(self.cfg)
        model_name = None
        n_ctx = None
        modalities = {}
        if props:
            model_name = Path(props.get("model_path", "")).name or None
            n_ctx = (props.get("default_generation_settings") or {}).get("n_ctx")
            modalities = props.get("modalities") or {}
        return {
            "server": h, "managed": self.runtime.running(), "exe": str(exe) if exe else None,
            "model": model_name or Path(r["model"]).name, "n_ctx": n_ctx, "ctx_cfg": r["ctx_size"],
            "mtp": bool(r.get("use_mtp")),
            "vision": {"enabled": bool(r.get("use_vision")), "mode": r.get("vision_mode", "on_demand"),
                       "loaded": bool(modalities.get("vision")),
                       "idle_left": max(0, int(float(r.get("vision_idle_minutes", 10)) * 60 - (time.time() - self.agent.last_vision_use)))},
            "threads": r.get("threads"),
            "profile": {"ctx_size": r["ctx_size"], "ubatch_size": r.get("ubatch_size"), "options": self._profiles()},
            "busy": self.agent.busy.locked(), "running_session": self.agent.running_session,
            "timings": self.agent.last_timings,
            "budget": self.cfg["budget"], "generation": self.cfg["generation"],
            "roots": self.cfg["workspace"]["roots"],
            "embedding": {"enabled": bool(self.embedder), "ready": bool(self.embedder and self.embedder.ready),
                          "error": self.embedder.error if self.embedder else None},
            "exit_code": self.runtime.exited_with_error(),
            "cloud_mode": self.cloud.preflight.report.get("mode", "local"),
            "cloud_ready": self.cloud.ready_names(),
            "thermal": self.thermal.status(),
            "setup_needed": bool(problems(self.cfg)),
        }

    def _profiles(self):
        try:
            return profiles(self.cfg)
        except Exception:  # noqa: BLE001  硬體偵測失敗時只列目前設定
            return profiles(self.cfg, max_ctx=self.cfg["runtime"]["ctx_size"])

    def switch_profile(self, ctx_size, ubatch_size):
        """切換上下文方案：寫入設定；模型在跑就重啟（上下文大小變了，KV 快取不能沿用）。"""
        want = {"ctx_size": int(ctx_size), "ubatch_size": int(ubatch_size)}
        if want not in self._profiles():
            raise ValueError("不支援的方案")
        if not self.agent.busy.acquire(blocking=False):
            return None
        try:
            apply_profile(self.cfg, **want)
            C.save(self.cfg)
            restarted = False
            if self.runtime.running():
                self.runtime.stop()
                time.sleep(1.5)
                self.runtime.start()
                self.warmup_async()
                restarted = True
            return restarted
        finally:
            self.agent.busy.release()

    def context_preview(self, sid):
        s = self.store.get_session(sid)
        from .tools import TOOL_SPECS
        _, stats, _ = self.agent.ctx.build(s, TOOL_SPECS, None)
        stats["tiers"] = self.store.tier_stats(s)
        return stats


APP = None


def _display_messages(store, sid):
    out = []
    for m in store.messages(sid, include_archived=True):
        c = m["content"]
        if isinstance(c, list):
            c = [{**p, "url": "/media/" + p["path"].split("/", 1)[1]} if p.get("type") == "image" else p for p in c]
        out.append({"id": m["id"], "turn": m["turn"], "role": m["role"], "content": c, "reasoning": m["reasoning"],
                    "tool_calls": m["tool_calls"], "tool_call_id": m["tool_call_id"], "name": m["name"],
                    "archived": bool(m["archived"]), "meta": m["meta"], "tokens": m["tokens"], "created": m["created"]})
    return out


def _save_image(data_url, name):
    m = re.match(r"data:(image/[\w.+-]+);base64,(.*)", data_url, re.S)
    if not m:
        raise ValueError("圖片格式錯誤")
    ext = mimetypes.guess_extension(m.group(1)) or ".png"
    if ext == ".jpe":
        ext = ".jpg"
    fn = f"{uuid.uuid4().hex[:10]}{ext}"
    (C.DATA / "media" / fn).write_bytes(base64.b64decode(m.group(2)))
    return {"type": "image", "path": f"media/{fn}", "name": name or fn}


OUTPUT_TOOLS = ("fs_write", "fs_edit")
PREVIEW_KIND = {".png": "image", ".jpg": "image", ".jpeg": "image", ".gif": "image", ".webp": "image", ".bmp": "image",
                ".svg": "image", ".mp4": "video", ".webm": "video", ".mov": "video", ".html": "html", ".htm": "html",
                ".pdf": "pdf", ".mp3": "audio", ".wav": "audio"}


def _session_roots(s):
    from .workspace import WS
    roots = ([s["folder"]] if s.get("folder") else []) + list(APP.cfg["workspace"]["roots"]) + [str(WS), str(C.DATA / "uploads")]
    return [Path(r).resolve() for r in roots]


def _allowed_file(s, path):
    try:
        p = Path(path).resolve()
    except (OSError, ValueError):
        return None
    return p if p.is_file() and any(p == r or r in p.parents for r in _session_roots(s)) else None


def _outputs(store, sid):
    """這個會話裏 Qwen 建立 / 修改過的檔案（fs_write、fs_edit、Codex 產出），最新的在前。"""
    msgs = store.messages(sid, include_archived=True)
    results = {m["tool_call_id"]: m for m in msgs if m["role"] == "tool"}
    seen = {}
    for m in msgs:
        for c in m.get("tool_calls") or []:
            fn = c["function"]["name"]
            r = results.get(c["id"])
            if r is not None and (r.get("meta") or {}).get("artifacts"):
                for a in r["meta"]["artifacts"]:
                    seen[a["path"]] = {"path": a["path"], "action": "created", "tool": fn, "at": r["created"]}
            if fn not in OUTPUT_TOOLS or r is None or (r.get("meta") or {}).get("ok") is False:
                continue
            try:
                args = json.loads(c["function"]["arguments"] or "{}")
            except ValueError:
                continue
            m_path = re.search(r"(?:已寫入|已追加|已修改) (.+?)(?:（|：)", r["content"] or "")
            path = m_path.group(1) if m_path else args.get("path")
            if not path:
                continue
            prev = seen.get(path)
            action = "edited" if fn == "fs_edit" or (prev and prev["action"] != "created") else "created"
            if prev and prev["action"] == "created":
                action = "created"  # 建立後又改過，仍算「新建」
            seen[path] = {"path": path, "action": action, "tool": fn, "at": r["created"], "edits": (prev or {}).get("edits", 0) + 1}
    out = []
    for o in sorted(seen.values(), key=lambda x: -x["at"]):
        p = Path(o["path"])
        o["name"] = p.name
        o["exists"] = p.is_file()
        o["size"] = p.stat().st_size if o["exists"] else 0
        o["kind"] = PREVIEW_KIND.get(p.suffix.lower(), "text")
        out.append(o)
    return out


def _save_upload(data_url, name):
    """對話框上傳的文件存到 data/uploads/<日期-隨機>/<原檔名>，返回絕對路徑給模型用 doc_read 讀。"""
    m = re.match(r"data:[^;,]*(;base64)?,(.*)", data_url, re.S)
    if not m or not m.group(1):
        raise ValueError("檔案格式錯誤")
    raw = base64.b64decode(m.group(2))
    if len(raw) > 200e6:
        raise ValueError("檔案超過 200 MB")
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", Path(name).name).strip(" .") or "file"
    d = C.DATA / "uploads" / f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}"
    d.mkdir(parents=True, exist_ok=True)
    f = d / name
    f.write_bytes(raw)
    return {"path": str(f), "name": name, "size": len(raw)}


class Handler(BaseHTTPRequestHandler):
    server_version = "HorizonAgents/0.1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        if "/api/status" in (args[0] if args else ""):
            return
        sys.stderr.write("%s %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

    # ---------- helpers ----------
    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        data = body if isinstance(body, bytes) else (json.dumps(body, ensure_ascii=False).encode("utf-8")
                                                     if not isinstance(body, str) else body.encode("utf-8"))
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n).decode("utf-8") or "{}") if n else {}

    def _check_origin(self):
        # 只接受本機頁面發來的寫請求，防止其他網站跨站調用本地 API
        origin = self.headers.get("Origin")
        if origin and not re.match(r"^http://(127\.0\.0\.1|localhost)(:\d+)?$", origin):
            self._send(403, {"error": "forbidden origin"})
            return False
        return True

    # ---------- GET ----------
    def do_GET(self):
        u = urlparse(self.path)
        p = u.path
        q = parse_qs(u.query)
        try:
            if p in ("/", "/index.html"):
                return self._static("index.html")
            if p.startswith("/static/"):
                return self._static(p[len("/static/"):])
            m = re.match(r"^/artifact/([\w\-]+)/([^/]+)$", p)
            if m:
                from urllib.parse import unquote
                from .workspace import WS
                base = (WS / "codex-out").resolve()
                f = (base / m.group(1) / unquote(m.group(2))).resolve()
                if base not in f.parents or not f.is_file():
                    return self._send(404, {"error": "not found"})
                return self._send(200, f.read_bytes(), mimetypes.guess_type(f.name)[0] or "application/octet-stream")
            if p == "/favicon.ico":
                return self._static("icons/favicon.ico")
            if p == "/manifest.webmanifest":
                return self._static("manifest.webmanifest")
            if p.startswith("/media/"):
                f = (C.DATA / "media" / Path(p[7:]).name)
                if f.exists():
                    return self._send(200, f.read_bytes(), mimetypes.guess_type(f.name)[0] or "application/octet-stream")
                return self._send(404, {"error": "not found"})
            if p == "/api/status":
                return self._send(200, APP.status())
            if p == "/api/runtime/log":
                return self._send(200, {"log": APP.runtime.log_tail(int(q.get("n", ["120"])[0]))})
            if p == "/api/runtime/args":
                try:
                    return self._send(200, {"args": build_args(APP.cfg)})
                except FileNotFoundError as e:
                    return self._send(200, {"args": None, "error": str(e)})
            if p == "/api/setup":
                return self._send(200, firstrun.status(APP.cfg, refresh=bool(q.get("refresh"))))
            if p == "/api/setup/job":
                return self._send(200, dict(firstrun.JOB))
            if p == "/api/setup/models/search":
                from . import models as M
                return self._send(200, {"repos": M.search(q.get("source", ["huggingface"])[0])})
            if p == "/api/setup/models/plan":
                from . import models as M
                src, repo = q.get("source", ["huggingface"])[0], q.get("repo", [M.DEFAULT_REPO])[0]
                plan = M.plan(M.list_files(src, repo), quant=q.get("quant", [None])[0],
                              want_mmproj=q.get("mmproj", ["1"])[0] == "1", want_mtp=q.get("mtp", ["0"])[0] == "1")
                dest = Path(q.get("dest", [M.default_dest(repo)])[0])
                anc = next((x for x in [dest, *dest.parents] if x.exists()), None)
                plan["free_gb"] = round(shutil.disk_usage(anc).free / 2 ** 30, 1) if anc else None
                plan["page"] = M.SOURCES[src]["page"].format(repo=repo)
                plan["files"] = [{"path": f["path"], "gb": round(f["size"] / 2 ** 30, 2)} for f in plan["files"]]
                return self._send(200, plan)
            if p == "/api/setup/models/job":
                from . import models as M
                return self._send(200, M.public_job())
            if p == "/api/sessions":
                return self._send(200, APP.store.list_sessions())
            if p == "/api/cloud":
                return self._send(200, APP.cloud.status())
            if p == "/api/web":
                t = APP.agent.tools
                return self._send(200, {"engines": t.search_engines(), "keys": {k: APP.cloud.creds.describe(k) for k in ("deepseek", "baidu", "brave")},
                                        "codex_ready": "codex" in APP.cloud.ready_names(), "plugins": APP.agent.plugins.status()})
            if p == "/api/cloud/audit":
                return self._send(200, APP.cloud.audit_tail(int(q.get("n", ["50"])[0])))
            if p == "/api/folders":
                recent = [fd.info(x) for x in APP.store.recent_folders(limit=50)]
                recent = [r for r in recent if r["exists"]]
                default = recent[0]["path"] if recent else (APP.cfg["workspace"]["roots"] or [str(Path.home())])[0]
                return self._send(200, {"recent": recent, "default": fd.info(default)})
            if p == "/api/folders/instructions":
                folder = q.get("path", [""])[0]
                f, text = fd.read_instructions(folder)
                return self._send(200, {"file": f, "content": text if f else fd.TEMPLATE, "exists": bool(f),
                                        "target": f or str(Path(folder) / fd.INSTR_NAMES[0])})
            m = re.match(r"^/api/sessions/(\w+)$", p)
            if m:
                s = APP.store.get_session(m.group(1))
                if not s:
                    return self._send(404, {"error": "no session"})
                live = APP.live
                live_turn = live["turn"] if live and live["sid"] == s["id"] and not live["done"] else None
                return self._send(200, {"session": s, "messages": _display_messages(APP.store, s["id"]),
                                        "states": APP.store.list_states(s["id"]),
                                        "folder": fd.info(s["folder"]) if s.get("folder") else None,
                                        "live_turn": live_turn})
            m = re.match(r"^/api/sessions/(\w+)/live$", p)
            if m:
                live = APP.live
                if not live or live["sid"] != m.group(1) or live["done"]:
                    return self._send(409, {"error": "這個會話目前沒有在運行", "not_running": True})
                return self._stream(live)
            m = re.match(r"^/api/sessions/(\w+)/outputs$", p)
            if m:
                return self._send(200, _outputs(APP.store, m.group(1)))
            # 預覽 Qwen 產出的檔案：只能讀會話允許的根目錄；HTML 一律放進沙盒（不同源、碰不到 Horizon 的 API）
            m = re.match(r"^/files/(\w+)/(.+)$", p)
            if m:
                from urllib.parse import unquote
                s = APP.store.get_session(m.group(1))
                f = _allowed_file(s, unquote(m.group(2))) if s else None
                if not f:
                    return self._send(404, {"error": "not found"})
                ctype = mimetypes.guess_type(f.name)[0] or "text/plain"
                if ctype.startswith("text/") or f.suffix.lower() in (".py", ".js", ".json", ".md", ".csv", ".ts", ".css"):
                    ctype = (ctype if ctype.startswith("text/") or ctype.endswith(("javascript", "json")) else "text/plain") + "; charset=utf-8"
                return self._send(200, f.read_bytes(), ctype, extra={
                    "Content-Security-Policy": "sandbox allow-scripts allow-forms allow-popups allow-modals",
                    "X-Content-Type-Options": "nosniff"})
            m = re.match(r"^/api/sessions/(\w+)/context$", p)
            if m:
                return self._send(200, APP.context_preview(m.group(1)))
            m = re.match(r"^/api/sessions/(\w+)/debug$", p)
            if m:
                steps = APP.agent.debug.get(m.group(1), [])
                return self._send(200, {"steps": [{k: v for k, v in s.items() if k != "_body"} for s in steps]})
            if p == "/api/memories":
                sid = q.get("session", [None])[0]
                s = APP.store.get_session(sid) if sid else None
                tier = q.get("tier", ["all"])[0]
                tiers = ("L2", "L3") if tier == "all" else (tier,)
                if q.get("q", [""])[0] and s:
                    rows = APP.store.search(q["q"][0], s, tiers=tiers, limit=40)
                else:
                    rows = APP.store.list_memories(s, tiers=tiers, limit=200)
                return self._send(200, rows)
            m = re.match(r"^/api/memories/(\d+)$", p)
            if m:
                return self._send(200, APP.store.get_memory(int(m.group(1)), touch=False) or {})
            return self._send(404, {"error": "not found"})
        except Exception as e:  # noqa: BLE001
            return self._send(500, {"error": f"{type(e).__name__}: {e}"})

    def _static(self, rel):
        f = (C.UI_DIR / rel).resolve()
        if C.UI_DIR.resolve() not in f.parents or not f.exists():
            return self._send(404, {"error": "not found"})
        ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        data = f.read_bytes()
        lang = (APP.cfg.get("ui") or {}).get("lang") if APP else ""
        if rel == "index.html" and lang in ("zh-Hant", "zh-Hans", "en"):
            # 預設語言（安裝程式寫進 config.json）：在 i18n.js 之前告訴它
            data = data.replace(b'<script src="/static/t2s-data.js">',
                                f'<script>window.HA_DEFAULT_LANG = "{lang}";</script>\n<script src="/static/t2s-data.js">'.encode(), 1)
        return self._send(200, data, ctype)

    # ---------- POST / PATCH / DELETE ----------
    def do_POST(self):
        if not self._check_origin():
            return
        p = urlparse(self.path).path
        try:
            body = self._body()
            if p == "/api/runtime/start":
                r = APP.runtime.start()
                if "pid" in r.get("msg", "") or r.get("args"):
                    APP.warmup_async()
                return self._send(200, r)
            if p == "/api/runtime/stop":
                return self._send(200, APP.runtime.stop())
            if p == "/api/runtime/profile":
                restarted = APP.switch_profile(body.get("ctx_size"), body.get("ubatch_size"))
                if restarted is None:
                    return self._send(409, {"error": "模型正在處理任務，等這一輪結束再切換"})
                return self._send(200, {"restarted": restarted, **APP.status()})
            if p == "/api/setup/pick":
                if body.get("kind") == "folder":
                    path = fd.pick(body.get("initial"))
                else:
                    path = firstrun.pick_file("server" if body.get("kind") == "server" else "model", body.get("initial"))
                return self._send(200, {"path": path} if path else {"cancelled": True})
            if p == "/api/setup/models/download":
                from . import models as M
                return self._send(200, M.start_job(body.get("source") or "huggingface", body.get("repo") or M.DEFAULT_REPO,
                                                   body.get("quant"), bool(body.get("mmproj", True)), bool(body.get("mtp")),
                                                   body.get("dest") or M.default_dest(body.get("repo") or M.DEFAULT_REPO),
                                                   on_done=lambda path: firstrun.apply(APP.cfg, model=path, tune=True)))
            if p == "/api/setup/models/cancel":
                from . import models as M
                return self._send(200, M.cancel_job())
            if p == "/api/setup/fetch-llama":
                return self._send(200, firstrun.start_fetch_job(APP.cfg, body.get("backend") or "auto"))
            if p == "/api/setup/apply":
                firstrun.apply(APP.cfg, llama_server=body.get("llama_server"), model=body.get("model"),
                               region=body.get("region"), tune=bool(body.get("tune", True)))
                restarted = None
                if body.get("restart") and not firstrun.problems(APP.cfg) and not APP.agent.busy.locked():
                    APP.runtime.stop()
                    restarted = APP.runtime.start()
                    APP.warmup_async()
                return self._send(200, {**firstrun.status(APP.cfg), "restarted": restarted})
            if p == "/api/shutdown":
                # 啟動器「退出」：停模型（釋放顯存和記憶體）並結束 harness
                if body.get("stop_model", True):
                    APP.agent.stop()
                    APP.runtime.stop()
                self._send(200, {"ok": True})
                threading.Timer(0.5, lambda: os._exit(0)).start()
                return
            if p == "/api/sessions":
                folder = body.get("folder")
                if folder and not Path(folder).is_dir():
                    return self._send(400, {"error": f"資料夾不存在：{folder}"})
                s = APP.store.create_session(body.get("title") or "新對話", body.get("project") or "預設專案",
                                             folder=str(Path(folder)) if folder else None)
                if body.get("mode") in ("auto", "plan"):  # 新對話頁先選好的權限模式
                    APP.agent.set_mode(s["id"], body["mode"])
                    s = APP.store.get_session(s["id"])
                return self._send(200, s)
            if p == "/api/cloud/settings":
                c, sec = APP.cfg.setdefault("cloud", {}), APP.cfg.setdefault("security", {})
                if "declared_region" in body:
                    sec["declared_region"] = (body["declared_region"] or "").strip().upper()[:2]
                for k in ("check_egress_region", "egress_must_match"):
                    if k in body:
                        sec[k] = bool(body[k])
                if "private_paths" in body:
                    sec["private_paths"] = [x.strip() for x in body["private_paths"] if x.strip()]
                for k in ("confirm_each_call", "effort", "limits", "prefer"):
                    if k in body:
                        c[k] = body[k]
                for name, pc in (body.get("providers") or {}).items():
                    if name in APP.cloud.providers:
                        c.setdefault("providers", {}).setdefault(name, {}).update(
                            {k: v for k, v in pc.items() if k in ("enabled", "model", "reasoning_effort", "timeout")})
                C.save(APP.cfg)
                threading.Thread(target=APP.cloud.preflight.run, daemon=True).start()
                return self._send(200, APP.cloud.status())
            if p == "/api/cloud/key":
                name = body.get("provider")
                if name not in APP.cloud.providers:
                    return self._send(400, {"error": "未知服務"})
                APP.cloud.creds.set(name, body.get("key") or "")
                APP.cloud.breakers[name].reset()  # 換了金鑰，解除 401 熔斷
                APP.cloud.breakers.save()
                threading.Thread(target=APP.cloud.preflight.run, daemon=True).start()
                return self._send(200, {"ok": True, "credential": APP.cloud.creds.describe(name)})
            if p == "/api/web/key":
                name = body.get("provider")
                if name not in ("deepseek", "baidu", "brave"):
                    return self._send(400, {"error": "未知的搜尋服務"})
                APP.cloud.creds.set(name, body.get("key") or "")
                return self._send(200, {"ok": True, "credential": APP.cloud.creds.describe(name), "engines": APP.agent.tools.search_engines()})
            if p == "/api/cloud/preflight":
                APP.cloud.preflight.run()
                return self._send(200, APP.cloud.status())
            if p == "/api/cloud/reset":
                name = body.get("provider")
                if name in APP.cloud.providers:
                    APP.cloud.breakers[name].reset()
                    APP.cloud.breakers.save()
                return self._send(200, APP.cloud.status())
            m = re.match(r"^/api/approvals/(\w+)$", p)
            if m:
                ok = APP.agent.resolve_approval(m.group(1), body.get("allow"), body.get("remember"),
                                                mode=body.get("mode"), feedback=body.get("feedback"))
                return self._send(200 if ok else 404, {"ok": ok})
            m = re.match(r"^/api/sessions/(\w+)/mode$", p)
            if m:
                try:
                    mode = APP.agent.set_mode(m.group(1), body.get("mode"))
                except ValueError as e:
                    return self._send(400, {"error": str(e)})
                return self._send(200, {"mode": mode})
            m = re.match(r"^/api/sessions/(\w+)/local_only$", p)
            if m:
                s = APP.store.get_session(m.group(1))
                st = s["state"]
                st["local_only"] = bool(body.get("on"))
                if not st["local_only"]:
                    st.pop("cloud_auto_approve", None)
                APP.store.update_session(s["id"], state=st)
                return self._send(200, {"local_only": st["local_only"]})
            if p == "/api/workspace/reveal":
                from .workspace import WS
                fd.reveal(str(WS))
                return self._send(200, {"ok": True})
            if p == "/api/thermal/settings":
                APP.cfg.setdefault("thermal", {}).update({k: v for k, v in body.items() if k in ("enabled", "limits", "hwinfo_csv")})
                C.save(APP.cfg)
                return self._send(200, APP.thermal.status())
            if p == "/api/thermal/start-sensors":
                r = APP.thermal.start_helper()
                return self._send(200, {**r, "thermal": APP.thermal.status()})
            if p == "/api/thermal/fetch-lhm":
                # 下載 LibreHardwareMonitor（背景），進度在 /api/status → thermal.lhm_job
                return self._send(200, firstrun.start_lhm_job(APP.cfg))
            if p == "/api/folders/pick":
                path = fd.pick(body.get("initial"))
                if not path:
                    return self._send(200, {"cancelled": True})
                APP.store.touch_folder(path)
                return self._send(200, fd.info(path))
            if p == "/api/folders/forget":
                APP.store.forget_folder(body["path"])
                return self._send(200, {"ok": True})
            if p == "/api/folders/reveal":
                if Path(body["path"]).exists():
                    fd.reveal(body["path"])
                return self._send(200, {"ok": True})
            if p == "/api/folders/instructions":
                folder = Path(body["path"])
                if not folder.is_dir():
                    return self._send(400, {"error": "資料夾不存在"})
                existing, _ = fd.read_instructions(str(folder))
                target = Path(existing) if existing else folder / fd.INSTR_NAMES[0]
                target.write_text(body.get("content", ""), encoding="utf-8")
                APP.store.touch_folder(str(folder))
                return self._send(200, {"file": str(target)})
            m = re.match(r"^/api/sessions/(\w+)/chat$", p)
            if m:
                return self._chat(m.group(1), body)
            m = re.match(r"^/api/sessions/(\w+)/inject$", p)
            if m:
                # 模型運行中的補充：排隊，下一步開始前插入；now=true 立即中止當前這一步
                text = (body.get("text") or "").strip()
                images = [_save_image(i["data"], i.get("name")) for i in body.get("images") or []]
                if not text and not images:
                    return self._send(400, {"error": "空消息"})
                qid = APP.agent.inject(m.group(1), text, images, now=bool(body.get("now")))
                if not qid:
                    return self._send(409, {"error": "這個會話目前沒有在運行", "not_running": True})
                return self._send(200, {"qid": qid})
            m = re.match(r"^/api/sessions/(\w+)/inject/(\w+)$", p)
            if m:
                item = APP.agent.inject_action(m.group(1), m.group(2), body.get("action"))
                if not item:
                    return self._send(409, {"error": "這條補充已經插入或已結束"})
                return self._send(200, {"ok": True, "text": item["text"]})
            if p == "/api/upload":
                return self._send(200, _save_upload(body.get("data") or "", body.get("name") or "file"))
            m = re.match(r"^/api/sessions/(\w+)/debug/prompt$", p)
            if m:
                steps = APP.agent.debug.get(m.group(1), [])
                i = int(body.get("index", len(steps) - 1))
                if not steps or not (0 <= i < len(steps)):
                    return self._send(404, {"error": "沒有這一步的記錄"})
                b = steps[i]["_body"]
                r = APP.llm._json("POST", "/apply-template", {"messages": b["messages"], "tools": b.get("tools"),
                                                               "chat_template_kwargs": b.get("chat_template_kwargs", {})}, timeout=30)
                prompt = re.sub(r"data:image/[^\"']{200,}", "<base64 圖片>", r.get("prompt", ""))
                return self._send(200, {"prompt": prompt, "tokens": APP.llm.count(prompt)})
            m = re.match(r"^/api/sessions/(\w+)/stop$", p)
            if m:
                APP.agent.stop()
                return self._send(200, {"ok": True})
            m = re.match(r"^/api/sessions/(\w+)/compact$", p)
            if m:
                s = APP.store.get_session(m.group(1))
                if APP.agent.busy.locked():
                    return self._send(409, {"error": "模型忙碌中"})
                res = APP.agent.comp.compact(s, force_turns=body.get("turns") or 1)
                return self._send(200, res or {"msg": "沒有可壓縮的輪次"})
            if p == "/api/memories":
                sid = body.get("session")
                s = APP.store.get_session(sid) if sid else None
                mid = APP.store.add_memory(body.get("tier", "L3"), body.get("kind", "note"), body["content"],
                                           title=body.get("title", ""), tags=body.get("tags", ""),
                                           session_id=sid, project=s["project"] if s else None,
                                           tokens=APP.llm.count(body["content"]), pinned=bool(body.get("pinned")))
                return self._send(200, {"id": mid})
            m = re.match(r"^/api/memories/(\d+)/pin$", p)
            if m:
                APP.store.update_memory(int(m.group(1)), pinned=1 if body.get("pinned", True) else 0)
                return self._send(200, {"ok": True})
            if p == "/api/settings":
                for sect in ("budget", "generation", "runtime", "workspace"):
                    if sect in body:
                        APP.cfg[sect].update(body[sect])
                C.save(APP.cfg)
                return self._send(200, APP.status())
            return self._send(404, {"error": "not found"})
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            return self._send(500, {"error": f"{type(e).__name__}: {e}"})

    def do_PATCH(self):
        if not self._check_origin():
            return
        p = urlparse(self.path).path
        body = self._body()
        m = re.match(r"^/api/sessions/(\w+)$", p)
        if m:
            fields = {k: body[k] for k in ("title", "project") if k in body}
            APP.store.update_session(m.group(1), **fields)
            return self._send(200, APP.store.get_session(m.group(1)))
        return self._send(404, {"error": "not found"})

    def do_DELETE(self):
        if not self._check_origin():
            return
        p = urlparse(self.path).path
        m = re.match(r"^/api/sessions/(\w+)$", p)
        if m:
            APP.store.delete_session(m.group(1))
            return self._send(200, {"ok": True})
        m = re.match(r"^/api/memories/(\d+)$", p)
        if m:
            APP.store.delete_memory(int(m.group(1)))
            return self._send(200, {"ok": True})
        return self._send(404, {"error": "not found"})

    # ---------- SSE ----------
    def _chat(self, sid, body):
        text = (body.get("text") or "").strip()
        images = [_save_image(i["data"], i.get("name")) for i in body.get("images") or []]
        if not text and not images:
            return self._send(400, {"error": "空消息"})
        if APP.agent.busy.locked():
            return self._send(409, {"error": "模型正在處理另一個請求"})
        live = {"sid": sid, "turn": None, "events": [], "done": False, "cond": threading.Condition()}
        APP.live = live

        def push(ev):
            with live["cond"]:
                if ev.get("type") == "user_saved":
                    live["turn"] = ev.get("turn")
                live["events"].append(ev)
                if ev.get("type") == "done":
                    live["done"] = True
                live["cond"].notify_all()

        def worker():
            try:
                APP.agent.run_turn(sid, text, images, push)
            except Busy as e:
                push({"type": "error", "text": str(e)})
                push({"type": "done"})

        threading.Thread(target=worker, daemon=True).start()
        return self._stream(live)

    def _stream(self, live):
        """把這一輪的事件從頭送出，再實時跟隨到 done。頁面關掉只是不再送，這一輪照常跑完、結果照常入庫。"""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        i = 0
        while True:
            with live["cond"]:
                if i >= len(live["events"]) and not live["done"]:
                    live["cond"].wait(15)
                batch = live["events"][i:]
                i += len(batch)
                finished = live["done"] and i >= len(live["events"])
            try:
                for ev in batch or [{"type": "ping"}]:
                    self.wfile.write(("data: " + json.dumps(ev, ensure_ascii=False) + "\n\n").encode("utf-8"))
                self.wfile.flush()
            except OSError:
                return
            if finished:
                return


def main():
    global APP
    APP = App()
    ui = APP.cfg["ui"]
    if "--start-model" in sys.argv and not APP.llm.health()["ok"]:
        try:
            print("啟動 llama-server：", APP.runtime.start()["msg"])
            APP.warmup_async()
        except FileNotFoundError as e:
            print("⚠", e)
    class Server(ThreadingHTTPServer):
        daemon_threads = True

        def handle_error(self, request, client_address):
            # 瀏覽器斷開閒置連接屬正常情況，不寫進日誌
            if isinstance(sys.exc_info()[1], (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
                return
            super().handle_error(request, client_address)

    httpd = Server((ui["host"], int(ui["port"])), Handler)
    url = f"http://{ui['host']}:{ui['port']}/"
    print(f"Horizon Agents 已啟動：{url}")
    if ui.get("open_browser") and "--no-browser" not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
