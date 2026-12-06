"""管理 llama-server 進程：拼參數、啟動、停止、日誌。"""
import os
import subprocess
import time
from pathlib import Path

from .config import DATA, ROOT

LOG = DATA / "logs" / "llama-server.log"
PIDFILE = DATA / "llama-server.pid"


def find_server(cfg):
    p = cfg["runtime"].get("llama_server")
    if p and Path(p).exists():
        return Path(p)
    # 自動找：安裝程式下載的 runtime/llama.cpp/*，以及專案旁邊的官方 llama.cpp 構建（llama-b*）
    from .hardware import find_servers
    cands = find_servers()
    return Path(cands[0]) if cands else None


def build_args(cfg, vision=False):
    r = cfg["runtime"]
    exe = find_server(cfg)
    if not exe:
        raise FileNotFoundError("找不到 llama-server.exe：請在設定頁下載或選擇（config.json → runtime.llama_server）")
    if not r.get("model") or not Path(r["model"]).exists():
        raise FileNotFoundError("還沒有選擇 Qwen4-35B-A3B 模型檔：請在設定頁選擇（config.json → runtime.model）")
    # 兩個槽位共享同一個 KV 池：slot 0 給主對話，slot 1 給壓縮 / 起標題，互不覆蓋快取
    args = [str(exe), "-m", r["model"], "-c", str(r["ctx_size"]), "-np", "2", "--kv-unified",
            "-b", str(r.get("batch_size", 2048)), "-ub", str(r.get("ubatch_size", 2048)),
            "-ctk", r["cache_type_k"], "-ctv", r["cache_type_v"], "-fa", "on",
            "--host", r["host"], "--port", str(r["port"]),
            "--jinja", "--reasoning-format", "deepseek",
            "--slot-save-path", str(DATA / "slots"), "--metrics"]
    from . import hardware as HW
    # 生成速度受記憶體頻寬限制：實測 Ultra 9 275HX（8P+16E）上 12 線程和 24 線程一樣快，CPU 佔用少約四分之一
    args += ["-t", str(r.get("threads") or HW.recommend_threads(HW.cached()["cpu"]))]
    if r.get("device"):
        args += ["-dev", str(r["device"])]
    extra = [str(a) for a in r.get("extra_args") or []]
    if "--cache-ram" not in extra and "-cram" not in extra:
        args += ["--cache-ram", str(r.get("cache_ram") or HW.cache_ram_mib(int(r["ctx_size"])))]
    if r.get("use_mtp") and r.get("mtp") and Path(r["mtp"]).exists():
        args += ["--spec-type", "draft-mtp", "-md", r["mtp"], "--spec-draft-n-max", str(r.get("spec_draft_n_max", 3))]
    if vision and r.get("use_vision") and r.get("mmproj") and Path(r["mmproj"]).exists():
        args += ["--mmproj", r["mmproj"]]
        if r.get("image_min_tokens"):
            args += ["--image-min-tokens", str(r["image_min_tokens"])]
        if r.get("image_max_tokens"):
            args += ["--image-max-tokens", str(r["image_max_tokens"])]
    else:
        args += ["--no-mmproj"]
    args += extra
    return args


class Runtime:
    def __init__(self, cfg):
        self.cfg = cfg
        self.proc = None
        self.started_at = None

    def _pid(self):
        if self.proc and self.proc.poll() is None:
            return self.proc.pid
        if PIDFILE.exists():
            try:
                pid = int(PIDFILE.read_text())
                out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
                if "llama-server" in out:
                    return pid
            except (ValueError, OSError):
                pass
        return None

    def running(self):
        return self._pid() is not None

    def default_vision(self):
        r = self.cfg["runtime"]
        return bool(r.get("use_vision")) and r.get("vision_mode", "on_demand") == "always"

    def start(self, vision=None):
        if self.running():
            return {"ok": True, "msg": "已在運行"}
        if vision is None:
            vision = self.default_vision()
        args = build_args(self.cfg, vision)
        (DATA / "slots").mkdir(parents=True, exist_ok=True)
        LOG.parent.mkdir(parents=True, exist_ok=True)
        log = open(LOG, "w", encoding="utf-8", errors="replace")
        log.write("$ " + " ".join(f'"{a}"' if " " in a else a for a in args) + "\n\n")
        log.flush()
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        self.proc = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     cwd=str(Path(args[0]).parent), creationflags=flags)
        PIDFILE.write_text(str(self.proc.pid))
        self.started_at = time.time()
        return {"ok": True, "msg": f"已啟動 pid {self.proc.pid}", "args": args}

    def _port_pid(self):
        """沒有 pid 檔時（例如手動啟動的服務），按端口找 llama-server。"""
        port = int(self.cfg["runtime"]["port"])
        out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[1].endswith(f":{port}") and parts[3] == "LISTENING":
                pid = int(parts[4])
                name = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
                if "llama-server" in name:
                    return pid
        return None

    def stop(self):
        pid = self._pid() or self._port_pid()
        if not pid:
            return {"ok": True, "msg": "未在運行"}
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.proc = None
        try:
            PIDFILE.unlink()
        except OSError:
            pass
        return {"ok": True, "msg": f"已停止 pid {pid}"}

    def log_tail(self, n=80):
        if not LOG.exists():
            return ""
        with open(LOG, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        return "".join(lines[-n:])

    def exited_with_error(self):
        if self.proc and self.proc.poll() is not None:
            return self.proc.returncode
        return None


def env_summary():
    return {"pid": os.getpid()}
