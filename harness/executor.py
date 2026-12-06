"""本機執行：讓模型跑命令和 Python（做影片、跑實驗、驗證程式碼）。

權限（config.json → exec）：
- 一律攔截 DENY_PATTERNS：格式化、關機、刪登錄檔、遞迴刪磁碟根目錄這類不可挽回的操作；
- mode = "allowlist"（預設）：命令裏每一段（用 ; && || | 分開）的程式都在 auto_allow 裏才直接執行，否則彈確認卡片；
  mode = "confirm_all"：每條都要確認；mode = "auto"：除攔截清單外都直接執行。
  注意：python 在放行清單裏，而 Python 腳本本身能做任何事，所以放行清單是「省得一直點確認」，不是沙盒；
- 工作目錄只能在允許的根目錄內（會話資料夾、workspace.roots、Qwen 工作區）；
- 每條命令（含結果、耗時）寫進 data/logs/exec-audit.jsonl。

前景執行有超時，停止 / 立即傳送會連同子進程一起終止；長任務（渲染影片）用背景任務，之後查進度或中止。
Python 用專用虛擬環境 data/pyenv（由 exec.python 指定的直譯器建立），命令裏的 python / pip 也指向它。
"""
import json
import os
import re
import shlex
import subprocess
import threading
import time
import uuid
from pathlib import Path

from .config import DATA

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
JOBS_DIR = DATA / "jobs"
AUDIT = DATA / "logs" / "exec-audit.jsonl"
VENV = DATA / "pyenv"

DEFAULT_ALLOW = [
    "python", "python3", "py", "pythonw", "ffmpeg", "ffprobe", "manim", "node", "npx",
    "dir", "ls", "type", "cat", "echo", "where", "whoami", "pwd", "cd", "tree", "findstr", "sort", "more",
    "get-childitem", "gci", "get-content", "gc", "select-string", "sls", "measure-object", "measure",
    "select-object", "select", "sort-object", "where-object", "foreach-object", "format-table", "ft", "format-list", "fl",
    "out-string", "write-output", "write-host", "test-path", "get-item", "resolve-path", "get-date", "get-location",
    "set-location", "join-path", "split-path", "convertto-json", "convertfrom-json",
    "git status", "git diff", "git log", "git show", "git branch",
    "pip list", "pip show", "pip freeze", "python -m pip list", "python -m pip show",
    "nvidia-smi",
]
# 不可挽回的操作：不管什麼模式都攔下
DENY_PATTERNS = [
    (r"\bformat(\.com)?\s+[a-z]:", "格式化磁碟"),
    (r"\b(diskpart|bcdedit|vssadmin|cipher\s+/w|wbadmin|reagentc)\b", "系統磁碟 / 開機設定工具"),
    (r"\b(shutdown|restart-computer|stop-computer|logoff)\b", "關機 / 重開機 / 登出"),
    (r"\breg(\.exe)?\s+(delete|add|import)\b|remove-item\s+[^|;]*hk(lm|cu|cr|u)\b", "修改登錄檔"),
    (r"\b(rm|del|erase|rd|rmdir|remove-item|ri)\b[^|;&]*\s['\"]?[a-z]:[\\/]?['\"]?(\s|$)", "刪除整個磁碟根目錄"),
    (r"\brm\s+-[a-z]*r[a-z]*f?\s+/(\s|$)|\brm\s+-rf\s+~", "遞迴刪除根目錄 / 家目錄"),
    (r"\b(takeown|icacls)\b[^|;]*\s[a-z]:[\\/]?(windows|program files)", "改系統目錄權限"),
    (r"set-mppreference|disable-?realtime|netsh\s+advfirewall\s+set", "關閉防毒 / 防火牆"),
    (r"invoke-expression|\biex\b\s*\(?\s*\(?\s*(new-object|invoke-webrequest|iwr|irm)", "下載後直接執行"),
]


# 不管命令開頭是什麼（包括 python），只要做了這些事就一定要確認：裝東西、上網下載、改寫 git 歷史
CONFIRM_PATTERNS = [
    (r"\bpip3?\s+(install|uninstall|download)\b|-m\s+pip\s+(install|uninstall|download)\b", "安裝 / 移除 Python 套件（會連網下載）"),
    (r"\b(npm|pnpm|yarn)\s+(i|install|add|remove)\b|\b(winget|choco|scoop)\s+\w+", "安裝 / 移除軟體"),
    (r"\b(invoke-webrequest|iwr|invoke-restmethod|irm|curl|wget|start-bitstransfer)\b", "連網下載 / 上傳"),
    (r"\bgit\s+(push|reset\s+--hard|clean\s+-[a-z]*f|checkout\s+--\s|rebase|filter-branch)\b", "會改寫或丟棄 git 歷史 / 推送到遠端"),
]


def _audit(rec):
    AUDIT.parent.mkdir(parents=True, exist_ok=True)
    rec = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), **rec}
    with open(AUDIT, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def kill_tree(pid):
    subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, creationflags=NO_WINDOW)


class Executor:
    def __init__(self, cfg):
        self.cfg = cfg
        self.jobs = {}  # id -> {"proc", "cmd", "cwd", "log", "started", "ended", "code"}
        self._lock = threading.Lock()

    def ecfg(self):
        return self.cfg.setdefault("exec", {})

    # ---------------- Python 環境 ----------------
    def venv_python(self):
        return VENV / "Scripts" / "python.exe"

    def ensure_venv(self, emit=None):
        """第一次用時，用 exec.python（Python 3.12）建立專用虛擬環境。不需要下載任何東西。"""
        py = self.venv_python()
        if py.exists():
            return py
        base = self.ecfg().get("python")
        if not base or not Path(base).is_file():
            raise RuntimeError(f"找不到 exec.python 指定的直譯器：{base}（在 config.json → exec.python 設定 Python 3.12 的路徑）")
        if emit:
            emit({"type": "notice", "text": "第一次執行 Python：正在建立專用虛擬環境 data/pyenv（約 10 秒）…"})
        r = subprocess.run([base, "-m", "venv", str(VENV)], capture_output=True, text=True, creationflags=NO_WINDOW, timeout=180)
        if not py.exists():
            raise RuntimeError(f"建立虛擬環境失敗：{(r.stderr or r.stdout)[-500:]}")
        return py

    def env(self):
        e = dict(os.environ)
        scripts = str(VENV / "Scripts")
        if Path(scripts).is_dir():
            e["PATH"] = scripts + os.pathsep + e.get("PATH", "")  # 命令裏的 python / pip 指向專用環境
            e["VIRTUAL_ENV"] = str(VENV)
        e.update(PYTHONIOENCODING="utf-8", PYTHONUTF8="1", PYTHONUNBUFFERED="1")
        return e

    # ---------------- 權限 ----------------
    @staticmethod
    def segments(cmd):
        """按 ; && || | 換行 切成幾段，但引號裏的不算（python -c "a; b" 是一段）。"""
        segs, cur, q, i = [], [], None, 0
        while i < len(cmd):
            c = cmd[i]
            if q:
                if c == q:
                    q = None
                cur.append(c)
            elif c in "'\"":
                q = c
                cur.append(c)
            elif c in ";|\n" or (c == "&" and cmd[i:i + 2] == "&&"):
                segs.append("".join(cur))
                cur = []
                if cmd[i:i + 2] in ("&&", "||"):
                    i += 1
            else:
                cur.append(c)
            i += 1
        segs.append("".join(cur))
        return [s.strip() for s in segs if s.strip()]

    @staticmethod
    def normalize(seg):
        """「& 'C:\\x\\python.exe' a.py」→「python a.py」：取出程式名（去掉引號、路徑、副檔名）。"""
        m = re.match(r"""^\s*(?:[&.]\s+)?(?:"([^"]+)"|'([^']+)'|(\S+))(.*)$""", seg, re.S)
        if not m:
            return seg.strip()
        prog = m.group(1) or m.group(2) or m.group(3)
        prog = re.split(r"[\\/]", prog)[-1]
        prog = re.sub(r"\.(exe|cmd|bat|ps1|com)$", "", prog)
        return (prog + m.group(4)).strip()

    def policy(self, cmd):
        """返回 ("deny" | "allow" | "confirm", 原因)。"""
        low = cmd.lower()
        for rx, why in DENY_PATTERNS:
            if re.search(rx, low):
                return "deny", why
        mode = self.ecfg().get("mode", "allowlist")
        if mode == "auto":
            return "allow", "自動模式"
        if mode == "confirm_all":
            return "confirm", "設定為每條命令都確認"
        for rx, why in CONFIRM_PATTERNS:
            if re.search(rx, low):
                return "confirm", why
        allow = [a.lower() for a in (self.ecfg().get("auto_allow") or DEFAULT_ALLOW)]
        for seg in self.segments(low):
            seg = self.normalize(seg)
            if not any(seg == a or seg.startswith(a + " ") for a in allow):
                return "confirm", f"「{seg[:60]}」不在自動放行清單裏"
        return "allow", "在自動放行清單裏"

    # ---------------- 執行 ----------------
    def _argv(self, cmd, shell):
        if shell == "cmd":
            return ["cmd.exe", "/d", "/s", "/c", cmd]
        # PowerShell：輸出用 UTF-8，避免中文亂碼；出錯時讓 $LASTEXITCODE 反映出來
        prefix = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; $OutputEncoding=[Text.Encoding]::UTF8; "
                  "$ProgressPreference='SilentlyContinue'; $global:LASTEXITCODE=$null\n")
        # PowerShell -Command 不會把外部程式的結束碼傳出來（python 的 exit 3 會變成 1），這裏補上
        suffix = "\n$__ok=$?; if ($LASTEXITCODE -ne $null) { exit $LASTEXITCODE } elseif (-not $__ok) { exit 1 }"
        return ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", prefix + cmd + suffix]

    def run(self, cmd, cwd, shell="powershell", timeout=120, stop=None, progress=None):
        """前景執行。返回 dict(code, output, seconds, timed_out, stopped)。"""
        t0 = time.time()
        p = subprocess.Popen(self._argv(cmd, shell), cwd=str(cwd), env=self.env(), stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        chunks = []
        reader = threading.Thread(target=lambda: chunks.extend(iter(lambda: p.stdout.read(4096), b"")), daemon=True)
        reader.start()
        timed_out = stopped = False
        last = t0
        while p.poll() is None:
            time.sleep(0.2)
            if stop is not None and stop.is_set():
                stopped = True
                kill_tree(p.pid)
                break
            if time.time() - t0 > timeout:
                timed_out = True
                kill_tree(p.pid)
                break
            if progress and time.time() - last > 3:
                last = time.time()
                progress(int(time.time() - t0))
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            pass
        reader.join(3)
        out = b"".join(chunks)
        text = out.decode("utf-8", errors="replace")
        if text.count("\ufffd") > 20:  # 不是 UTF-8（舊程式用系統代碼頁輸出）
            text = out.decode("mbcs", errors="replace")
        return {"code": p.returncode, "output": text.replace("\r\n", "\n"), "seconds": round(time.time() - t0, 1),
                "timed_out": timed_out, "stopped": stopped}

    def start_job(self, cmd, cwd, shell="powershell"):
        JOBS_DIR.mkdir(parents=True, exist_ok=True)
        jid = "job" + uuid.uuid4().hex[:6]
        log = JOBS_DIR / f"{jid}.log"
        fh = open(log, "wb")
        p = subprocess.Popen(self._argv(cmd, shell), cwd=str(cwd), env=self.env(), stdout=fh, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        with self._lock:
            self.jobs[jid] = {"proc": p, "fh": fh, "cmd": cmd, "cwd": str(cwd), "log": log, "started": time.time(),
                              "ended": None, "code": None}
        return jid

    def job(self, jid):
        j = self.jobs.get(jid)
        if not j:
            return None
        if j["ended"] is None and j["proc"].poll() is not None:
            j["ended"], j["code"] = time.time(), j["proc"].returncode
            j["fh"].close()
        return j

    def job_tail(self, jid, lines=40):
        j = self.job(jid)
        raw = j["log"].read_bytes() if j and j["log"].exists() else b""
        text = raw.decode("utf-8", errors="replace").replace("\r\n", "\n")
        # 進度條常用 \r 覆蓋同一行：只保留每行最後的狀態
        text = "\n".join(l.rsplit("\r", 1)[-1] for l in text.split("\n"))
        return "\n".join(text.splitlines()[-lines:])

    def stop_job(self, jid):
        j = self.job(jid)
        if not j:
            return None
        if j["ended"] is None:
            kill_tree(j["proc"].pid)
            try:
                j["proc"].wait(10)
            except subprocess.TimeoutExpired:
                pass
            self.job(jid)
        return j

    def shutdown(self):
        for jid in list(self.jobs):
            self.stop_job(jid)

    def audit(self, **rec):
        _audit(rec)
