"""Codex（本機 Codex CLI，用你的 ChatGPT 訂閱登入，不需要 API Key）。

每次請教都是一次獨立的 `codex exec`，並且鎖死成「只回答」：
- --disable shell_tool / in_app_browser / browser_use / computer_use / plugins / apps：不能執行命令、不能上網瀏覽、不能動電腦；
- -s read-only + -C 空資料夾：即使有工具也只能唯讀，工作目錄裏什麼都沒有；
- --ephemeral：不在本機保存會話紀錄；--ignore-rules：不載入外部規則檔；
- 答案從 --output-last-message 讀，用完即刪。
用量算在 ChatGPT 訂閱的額度裏。"""
import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path

from ..config import DATA
from .base import Provider, ProviderUnavailable

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
WORK = DATA / "codex-consult"          # 空的工作目錄（Codex 的「專案」）
OUT = DATA / "codex-consult-out"       # 答案暫存（不在工作目錄裏）
DISABLED = ["shell_tool", "in_app_browser", "browser_use", "computer_use", "plugins", "apps"]
GUARD = ("【規則】你此刻只是顧問：不要執行任何命令、不要讀寫檔案、不要瀏覽網頁或調用任何工具，"
         "只根據下面提供的內容直接回答。\n\n")


CREATE_GUARD = """【規則】你在一個專用的輸出資料夾裏工作：{dir}
- 所有產出檔案都直接存到這個資料夾（目前目錄），檔名用有意義的英文或中文；
- 不要讀取、修改或刪除這個資料夾以外的使用者檔案，不要上網下載東西；
- 畫圖：用內建 image_gen 工具生成，再把選定的圖片複製到目前目錄；
- GIF 動畫：可以用本機 Python 的 Pillow 合成（先生成或繪製每一幀，再存成 .gif，記得設定 duration 和 loop=0）；
- 完成後用一兩句話說明產出了哪些檔案、各是什麼。

任務：
"""


class CodexError(Exception):
    def __init__(self, msg, kind="client", status=None, retry_after=None):
        super().__init__(msg)
        self.kind, self.status, self.retry_after = kind, status, retry_after


class CodexProvider(Provider):
    name = "codex"
    label = "Codex"
    host = "chatgpt.com"
    status_url = "https://status.openai.com/api/v2/status.json"
    default_model = ""  # 留空 = 用 Codex 自己設定的預設模型

    def exe(self):
        p = self.pcfg().get("exe")
        cands = [p] if p else []
        cands.append(str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "OpenAI" / "Codex" / "bin" / "codex.exe"))
        cands.append(shutil.which("codex") or "")
        for c in cands:
            if c and Path(c).is_file():
                return c
        return None

    def available(self):
        if not self.exe():
            return False, "找不到 Codex CLI（codex.exe）"
        return True, ""

    def sdk(self):  # 不用 SDK
        return None

    def model(self):
        return self.pcfg().get("model") or "（Codex 預設）"

    def _run(self, args, stdin=None, timeout=60):
        exe = self.exe()
        if not exe:
            raise ProviderUnavailable("找不到 Codex CLI")
        try:
            return subprocess.run([exe] + args, input=stdin, capture_output=True, timeout=timeout,
                                  creationflags=NO_WINDOW, encoding="utf-8", errors="replace")
        except subprocess.TimeoutExpired:
            raise CodexError(f"Codex 超過 {timeout} 秒沒有回應", "network") from None

    def auth_check(self):
        r = self._run(["login", "status"], timeout=30)
        text = (r.stdout + r.stderr).strip()
        if r.returncode != 0 or "logged in" not in text.lower():
            raise CodexError(f"Codex 未登入：{text[:200]}（在命令行執行 codex login）", "auth", 401)
        return {"models": [], "login": text.splitlines()[0] if text else ""}

    def consult(self, system, prompt, max_tokens, effort):
        WORK.mkdir(parents=True, exist_ok=True)
        OUT.mkdir(parents=True, exist_ok=True)
        out_file = OUT / f"{uuid.uuid4().hex}.txt"
        args = ["exec", "--skip-git-repo-check", "--ephemeral", "--ignore-rules", "-s", "read-only",
                "-C", str(WORK), "--color", "never", "-o", str(out_file)]
        for f in DISABLED:
            args += ["--disable", f]
        eff = {"off": "low"}.get(effort, effort) or "high"
        args += ["-c", f'model_reasoning_effort="{eff}"']
        if self.pcfg().get("model"):
            args += ["-m", self.pcfg()["model"]]
        args.append("-")
        text = system + "\n\n" + GUARD + prompt
        r = self._run(args, stdin=text, timeout=int(self.pcfg().get("timeout", 300)))
        log = (r.stdout or "") + "\n" + (r.stderr or "")
        try:
            answer = out_file.read_text(encoding="utf-8", errors="replace").strip() if out_file.exists() else ""
        finally:
            try:
                out_file.unlink()
            except OSError:
                pass
        if r.returncode != 0 or not answer:
            raise self._error(log, r.returncode)
        m = re.search(r"tokens used\s*\n\s*([\d,]+)", log)
        model = re.search(r"Model metadata for `([^`]+)`", log) or re.search(r"model:\s*([\w.\-]+)", log)
        return {"text": answer, "model": model.group(1) if model else self.model(),
                "usage": {"total": int(m.group(1).replace(",", "")) if m else None}}

    # ---------------- 搜尋模式：只開 OpenAI 官方的 web_search，其餘和顧問模式一樣鎖死 ----------------
    SEARCH_PROMPT = ("【規則】用網路搜尋查找下面的內容，只回報搜尋結果，不要回答問題本身，不要執行命令或讀寫檔案。\n"
                     "只輸出一個 JSON 陣列，不要任何其他文字，最多 {n} 筆，每筆："
                     '{{"title": "頁面標題", "url": "網址", "snippet": "頁面上和搜尋內容相關的原文摘錄，150 字以內"}}。\n\n'
                     "搜尋：{q}")

    def search(self, query, n=8):
        WORK.mkdir(parents=True, exist_ok=True)
        OUT.mkdir(parents=True, exist_ok=True)
        out_file = OUT / f"{uuid.uuid4().hex}.txt"
        args = ["--search", "exec", "--skip-git-repo-check", "--ephemeral", "--ignore-rules", "-s", "read-only",
                "-C", str(WORK), "--color", "never", "-o", str(out_file)]
        for f in DISABLED:
            args += ["--disable", f]
        args += ["-c", 'model_reasoning_effort="low"']
        if self.pcfg().get("model"):
            args += ["-m", self.pcfg()["model"]]
        args.append("-")
        r = self._run(args, stdin=self.SEARCH_PROMPT.format(n=n, q=query), timeout=int(self.pcfg().get("search_timeout", 120)))
        log = (r.stdout or "") + "\n" + (r.stderr or "")
        try:
            answer = out_file.read_text(encoding="utf-8", errors="replace").strip() if out_file.exists() else ""
        finally:
            try:
                out_file.unlink()
            except OSError:
                pass
        if r.returncode != 0 or not answer:
            raise self._error(log, r.returncode)
        return answer

    # ---------------- 創作模式：畫圖、做 GIF、產出檔案 ----------------
    def create(self, task, job_dir, effort, emit=None):
        """在專用輸出資料夾裏讓 Codex 產出檔案。和顧問模式的差別：
        - 允許執行命令（複製 image_gen 的輸出、用 Pillow 合成 GIF 需要），但沙盒是 workspace-write：只能寫入 job_dir；
        - 仍然關閉瀏覽器、computer use、外掛、apps；--ephemeral 不保存會話。
        用 --json 讀事件流，把進度轉成前端通知。返回 (答案文字, 用量)。"""
        import json
        import threading
        import time
        job_dir.mkdir(parents=True, exist_ok=True)
        OUT.mkdir(parents=True, exist_ok=True)
        out_file = OUT / f"{uuid.uuid4().hex}.txt"
        exe = self.exe()
        if not exe:
            raise ProviderUnavailable("找不到 Codex CLI")
        args = [exe, "exec", "--skip-git-repo-check", "--ephemeral", "--ignore-rules", "-s", "workspace-write",
                "-C", str(job_dir), "--color", "never", "--json", "-o", str(out_file)]
        for f in ("in_app_browser", "browser_use", "computer_use", "plugins", "apps"):
            args += ["--disable", f]
        eff = {"off": "low"}.get(effort, effort) or "high"
        args += ["-c", f'model_reasoning_effort="{eff}"']
        if self.pcfg().get("model"):
            args += ["-m", self.pcfg()["model"]]
        args.append("-")
        prompt = CREATE_GUARD.format(dir=job_dir) + task
        timeout = int(self.pcfg().get("create_timeout", 900))
        p = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             creationflags=NO_WINDOW, encoding="utf-8", errors="replace")
        err_lines = []
        threading.Thread(target=lambda: err_lines.extend(p.stderr), daemon=True).start()
        p.stdin.write(prompt)
        p.stdin.close()
        killer = threading.Timer(timeout, p.kill)
        killer.start()
        usage, last_emit, raw = None, 0.0, []
        try:
            for line in p.stdout:
                raw.append(line)
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                usage = self._usage_from(ev) or usage
                msg = self._progress(ev)
                if msg and emit and time.time() - last_emit > 2:
                    emit({"type": "notice", "text": "Codex：" + msg})
                    last_emit = time.time()
            p.wait()
        finally:
            killer.cancel()
        log = "".join(raw[-40:]) + "".join(err_lines[-40:])
        try:
            answer = out_file.read_text(encoding="utf-8", errors="replace").strip() if out_file.exists() else ""
        finally:
            try:
                out_file.unlink()
            except OSError:
                pass
        if p.returncode != 0 and not answer:
            if p.returncode in (-9, 1) and not raw:
                raise CodexError(f"Codex 超過 {timeout} 秒沒有完成", "network")
            raise self._error(log, p.returncode)
        return answer or "（Codex 沒有留下說明）", usage

    @staticmethod
    def _usage_from(ev):
        u = ev.get("usage") or (ev.get("msg") or {}).get("usage") if isinstance(ev, dict) else None
        if isinstance(u, dict):
            tot = u.get("total_tokens") or ((u.get("input_tokens") or 0) + (u.get("output_tokens") or 0)) or None
            return {"total": tot}
        return None

    @staticmethod
    def _progress(ev):
        """把 Codex 的 JSONL 事件轉成一句人話（格式不認識就忽略）。"""
        item = ev.get("item") if isinstance(ev.get("item"), dict) else ev
        t = str(item.get("type") or ev.get("type") or "")
        if "command" in t:
            cmd = item.get("command") or ""
            if isinstance(cmd, list):
                cmd = " ".join(map(str, cmd))
            cmd = str(cmd)
            m = re.search(r"-Command\s+(.*)", cmd, re.S)  # PowerShell 包了一層，取出真正的命令
            if m:
                cmd = m.group(1).strip().strip('"')
            return "執行命令 " + re.sub(r"\s+", " ", cmd)[:80]
        if "image" in t:
            return "生成圖片中…"
        if "file_change" in t or "patch" in t:
            return "寫入檔案…"
        if "reasoning" in t:
            return "思考中…"
        return None

    @staticmethod
    def _error(log, code):
        low = log.lower()
        tail = log.strip()[-300:]
        if "usage limit" in low or "rate limit" in low or " 429" in low:
            mm = re.search(r"try again in\s*(\d+)\s*(second|minute|hour)", low)
            ra = None
            if mm:
                ra = int(mm.group(1)) * {"second": 1, "minute": 60, "hour": 3600}[mm.group(2)]
            return CodexError(f"Codex 額度或頻率限制：{tail}", "rate", 429, ra or 600)
        if "401" in low or "unauthorized" in low or "not logged in" in low or "login" in low and "expired" in low:
            return CodexError(f"Codex 登入失效：{tail}", "auth", 401)
        if "403" in low or "forbidden" in low or "unsupported_country" in low or "not available in your" in low:
            return CodexError(f"Codex 拒絕存取：{tail}", "forbidden", 403)
        if re.search(r"\b5\d\d\b", low) or "overloaded" in low or "internal server error" in low:
            return CodexError(f"Codex 服務端錯誤：{tail}", "server", 500)
        if "timed out" in low or "connection" in low or "network" in low:
            return CodexError(f"Codex 網路問題：{tail}", "network")
        return CodexError(f"Codex 失敗（exit {code}）：{tail}", "client")

    def classify(self, e):
        if isinstance(e, CodexError):
            return e.kind, e.status, e.retry_after
        return "client", None, None
