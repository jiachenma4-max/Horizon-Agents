"""Thermal Guardian 硬體溫度守護。
- GPU：NVIDIA 用 nvidia-smi（免管理員權限）；AMD / Intel 顯卡用 HorizonSensors（LibreHardwareMonitor）讀；
- CPU / 記憶體 / SSD：Windows 不提供免權限的讀法，支援兩種外部來源（裝了就自動用）：
    1. LibreHardwareMonitor 運行中（WMI 命名空間 root/LibreHardwareMonitor）；
    2. HWiNFO 的 CSV 日誌（config.json thermal.hwinfo_csv 填路徑）。
- 連續 2 次採樣超過警戒值 → 在兩次推理之間暫停，先自動保存任務狀態，降到警戒值 -5°C 以下再繼續；
- GPU 超過警戒值 +8°C → 立即中止目前這一步生成。"""
import csv
import subprocess
import threading
import time
from pathlib import Path

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SENSORS = ("cpu", "gpu", "ram", "ssd")
LABELS = {"cpu": "CPU", "gpu": "GPU", "ram": "記憶體", "ssd": "SSD"}


def find_lhm():
    """LibreHardwareMonitorLib 所在目錄：launcher/lhm.txt 指定的，或安裝目錄 runtime/ 和專案旁邊的 LibreHardwareMonitor*。"""
    from .config import ROOT
    custom = ROOT / "launcher" / "lhm.txt"
    cands = [Path(custom.read_text(encoding="utf-8").strip())] if custom.exists() else []
    cands += sorted((ROOT / "runtime").glob("LibreHardwareMonitor*"), reverse=True) + sorted(ROOT.parent.glob("LibreHardwareMonitor*"), reverse=True)
    return next((c for c in cands if (c / "LibreHardwareMonitorLib.dll").exists()), None)


class Thermal:
    def __init__(self, cfg):
        self.cfg = cfg
        self.readings = {k: None for k in SENSORS}
        self.sources = {k: None for k in SENSORS}
        self.over_count = {k: 0 for k in SENSORS}
        self.paused = False
        self.history = []
        self._lhm_ok = None
        self._lhm_retry = 0

    def tcfg(self):
        return self.cfg.setdefault("thermal", {})

    def limits(self):
        lim = {"cpu": 90, "gpu": 85, "ram": 75, "ssd": 70}
        lim.update(self.tcfg().get("limits") or {})
        return lim

    # ---------------- 採樣 ----------------
    def _gpu(self):
        try:
            out = subprocess.run(["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=5, creationflags=NO_WINDOW).stdout
            return float(out.strip().splitlines()[0])
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            return None

    def _lhm(self):
        # 沒裝 LibreHardwareMonitor 時每 5 分鐘才重新探測一次，避免頻繁拉起 PowerShell
        if self._lhm_ok is False and time.time() < self._lhm_retry:
            return {}
        ps = ("Get-CimInstance -Namespace root/LibreHardwareMonitor -ClassName Sensor -ErrorAction Stop | "
              "Where-Object SensorType -eq 'Temperature' | ForEach-Object { $_.Identifier + '|' + $_.Name + '|' + $_.Value }")
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True,
                                 timeout=10, creationflags=NO_WINDOW).stdout
        except (OSError, subprocess.SubprocessError):
            self._lhm_ok, self._lhm_retry = False, time.time() + 300
            return {}
        res = {}
        for line in out.splitlines():
            try:
                ident, name, val = line.split("|")
                v = float(val)
            except ValueError:
                continue
            il = ident.lower()
            if "/cpu" in il and ("package" in name.lower() or "core max" in name.lower()):
                res["cpu"] = max(res.get("cpu", 0), v)
            elif ("/ram" in il or "/memory" in il or "dimm" in name.lower()):
                res["ram"] = max(res.get("ram", 0), v)
            elif "/nvme" in il or "/hdd" in il or "/ssd" in il:
                res["ssd"] = max(res.get("ssd", 0), v)
        self._lhm_ok = bool(res)
        if not res:
            self._lhm_retry = time.time() + 300
        return res

    def _hwinfo(self):
        path = self.tcfg().get("hwinfo_csv")
        if not path or not Path(path).exists():
            return {}
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                rows = list(csv.reader(f))
        except OSError:
            return {}
        if len(rows) < 2:
            return {}
        head, last = rows[0], rows[-1]
        if not last or last[0].startswith("Date"):
            last = rows[-2] if len(rows) > 2 else last
        res = {}
        for h, v in zip(head, last):
            if "°C" not in h and "[C]" not in h:
                continue
            try:
                val = float(v)
            except ValueError:
                continue
            hl = h.lower()
            key = ("cpu" if "cpu" in hl and ("package" in hl or "tctl" in hl or "core max" in hl) else
                   "ram" if "dimm" in hl or "memory" in hl or "spd hub" in hl else
                   "ssd" if "drive temperature" in hl or "nvme" in hl or "ssd" in hl else None)
            if key:
                res[key] = max(res.get(key, 0), val)
        return res

    def _helper(self):
        """啟動器以管理員權限拉起的 HorizonSensors.exe 每 2 秒寫一次 data/thermal-lhm.json。"""
        from .config import DATA
        f = DATA / "thermal-lhm.json"
        try:
            import json
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.helper_alive = False
            return {}
        self.helper_alive = time.time() - float(d.get("ts", 0)) < 15
        if not self.helper_alive:
            return {}
        return {k: d[k] for k in SENSORS if d.get(k) is not None}

    def start_helper(self):
        """重新以管理員權限拉起 HorizonSensors.exe（會彈 UAC）。介面上點「需管理員權限」時用。"""
        import ctypes
        import os
        from .config import DATA, ROOT
        self._helper()
        if getattr(self, "helper_alive", False):
            return {"ok": True}
        exe = ROOT / "launcher" / "HorizonSensors.exe"
        lhm = find_lhm()
        if not exe.exists() or not lhm:
            return {"ok": False, "error": "找不到 HorizonSensors.exe 或 LibreHardwareMonitor"}
        # 舊的感測器還沒退出時先等它（它結束時會刪掉溫度檔）
        for _ in range(30):
            out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq HorizonSensors.exe", "/NH"],
                                 capture_output=True, text=True, creationflags=NO_WINDOW).stdout
            if "HorizonSensors.exe" not in out:
                break
            time.sleep(0.2)
        # 感測器跟著啟動器（Horizon.exe）一起結束；找不到啟動器（例如用 啟動.cmd 開的）就跟著 harness
        owner = os.getpid()
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Horizon.exe", "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, creationflags=NO_WINDOW).stdout
        for line in out.splitlines():
            parts = [x.strip('"') for x in line.split('","')]
            if len(parts) > 1 and parts[0].lower() == "horizon.exe" and parts[1].isdigit():
                owner = int(parts[1])
                break
        args = f'"{lhm}" "{DATA / "thermal-lhm.json"}" {owner}'
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", str(exe), args, str(exe.parent), 0)
        if rc <= 32:
            return {"ok": False, "error": "已取消（UAC 選了「否」）" if rc == 5 else f"啟動失敗（{rc}）"}
        for _ in range(20):  # 第一份讀數約 1–3 秒後寫出
            time.sleep(0.5)
            self._helper()
            if self.helper_alive:
                self.sample()
                return {"ok": True}
        return {"ok": False, "error": "感測器已啟動，但還沒讀到溫度"}

    def sample(self):
        r = {"gpu": self._gpu()}
        src = {"gpu": "nvidia-smi" if r["gpu"] is not None else None}
        for k, v in self._helper().items():
            if k == "gpu" and r["gpu"] is not None:
                continue
            r[k], src[k] = v, "HorizonSensors"
        for name, fn in (("HWiNFO", self._hwinfo), ("LibreHardwareMonitor", self._lhm)):
            for k, v in fn().items():
                if r.get(k) is None:
                    r[k], src[k] = v, name
        for k in SENSORS:
            self.readings[k] = r.get(k)
            self.sources[k] = src.get(k)
        lim = self.limits()
        for k in SENSORS:
            v = self.readings[k]
            self.over_count[k] = self.over_count[k] + 1 if v is not None and v >= lim[k] else 0
        self.history.append((time.time(), dict(self.readings)))
        self.history = self.history[-120:]

    def loop(self, busy_fn):
        while True:
            if self.tcfg().get("enabled", True):
                try:
                    self.sample()
                except Exception as e:  # noqa: BLE001
                    print("溫度採樣失敗：", e)
            time.sleep(3 if busy_fn() else 15)

    def start(self, busy_fn):
        threading.Thread(target=self.loop, args=(busy_fn,), daemon=True).start()

    # ---------------- 判斷 ----------------
    def hot(self):
        lim = self.limits()
        return [k for k in SENSORS if self.over_count[k] >= 2 and self.readings[k] is not None and self.readings[k] >= lim[k]]

    def critical(self):
        g = self.readings.get("gpu")
        return g is not None and g >= self.limits()["gpu"] + 8

    def cooled(self):
        lim = self.limits()
        return all(self.readings[k] is None or self.readings[k] < lim[k] - 5 for k in SENSORS)

    def describe(self, keys):
        return "、".join(f"{LABELS[k]} {self.readings[k]:.0f}°C（警戒 {self.limits()[k]}°C）" for k in keys)

    def status(self):
        lim = self.limits()
        from .firstrun import LHM_JOB, PAWNIO_PAGE
        return {"enabled": self.tcfg().get("enabled", True), "paused": self.paused,
                "helper": getattr(self, "helper_alive", False),
                "lhm": bool(find_lhm()), "lhm_job": dict(LHM_JOB), "pawnio_page": PAWNIO_PAGE,
                "sensors": {k: {"value": self.readings[k], "limit": lim[k], "source": self.sources[k]} for k in SENSORS}}
