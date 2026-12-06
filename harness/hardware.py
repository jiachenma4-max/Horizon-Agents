"""硬體偵測，以及給 Qwen4-35B-A3B 推薦運行參數。只用標準庫（winreg + ctypes），不拉起 PowerShell。

支援範圍
- CPU：Intel（含 P 核 / E 核混合架構）、AMD、ARM64（NVIDIA、Qualcomm）。
- GPU：NVIDIA（CUDA）、AMD（Vulkan，可選 HIP）、Intel Arc 獨顯和內顯（Vulkan，可選 SYCL）、
  Qualcomm Adreno（OpenCL）。都不支援時用純 CPU。

推薦的依據
- 模型權重約 33GB（Q4_K_M 三個分卷合計）。顯存放不下的 MoE 專家權重由 llama-server 的 `--fit`
  自動留在記憶體，交給 CPU 計算，所以「顯存 + 記憶體」要放得下整個模型。
- KV 快取用 q8_0 時每 token 約 13.33 KiB（只有 1/4 的層是全注意力），上下文主要受顯存限制。
- 生成速度受記憶體頻寬限制，線程數超過一定數量不會變快：混合架構取「P 核 + E 核 / 4」，
  其他取物理核心數，最多 16。

命令列：python -m harness hardware   （印出偵測結果和推薦參數，JSON）
"""
import ctypes
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

MODEL_GB = 33.0          # Qwen4-35B-A3B Q4_K_M 權重
KV_KIB_PER_TOKEN = 13.33  # q8_0 KV 快取
OS_RESERVE_GB = 6.0       # 留給系統和其他程式的記憶體
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

GPU_VENDORS = {"10de": "nvidia", "nvda": "nvidia", "1002": "amd", "1022": "amd", "8086": "intel",
               "5143": "qualcomm", "qcom": "qualcomm"}
VENDOR_LABEL = {"intel": "Intel", "amd": "AMD", "nvidia": "NVIDIA", "qualcomm": "Qualcomm", "arm": "ARM", "unknown": "?"}

# llama.cpp 官方 Release 的 Windows 構建，按後端分（檔名例：llama-b6000-bin-win-vulkan-x64.zip）
BACKENDS = {
    "cuda": "NVIDIA CUDA",
    "vulkan": "Vulkan（NVIDIA / AMD / Intel 通用）",
    "hip": "AMD HIP（ROCm）",
    "sycl": "Intel SYCL（oneAPI）",
    "opencl": "Qualcomm Adreno OpenCL",
    "cpu": "純 CPU",
}
_ASSET_KEY = {"cuda": r"cuda", "vulkan": r"vulkan", "hip": r"rocm|hip(?:-radeon)?", "sycl": r"sycl",
              "opencl": r"opencl(?:-adreno)?", "cpu": r"cpu"}
# CUDA 構建需要的最低驅動版本（Windows）：12.x 從 527.41 起向下相容，13.x 需要 580 起
CUDA_MIN_DRIVER = {12: 527.41, 13: 580.0}


# ---------------------------------------------------------------- 偵測
def _reg(root, path, name, default=None):
    try:
        import winreg
        with winreg.OpenKey(root, path) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return default


def _arch():
    """作業系統的原生架構。x64 版 Python 在 ARM64 電腦上以模擬方式運行時，platform.machine() 會說 AMD64，所以查登錄檔。"""
    if sys.platform == "win32":
        import winreg
        a = _reg(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
                 "PROCESSOR_ARCHITECTURE") or os.environ.get("PROCESSOR_ARCHITEW6432") or os.environ.get("PROCESSOR_ARCHITECTURE", "")
    else:
        import platform
        a = platform.machine()
    a = a.lower()
    return "arm64" if a in ("arm64", "aarch64") else "x64" if a in ("amd64", "x86_64", "x64") else a


def _cpu_vendor(name, vid):
    s = f"{name} {vid}".lower()
    for key, v in (("nvidia", "nvidia"), ("qualcomm", "qualcomm"), ("snapdragon", "qualcomm"), ("genuineintel", "intel"),
                   ("intel", "intel"), ("authenticamd", "amd"), ("amd", "amd"), ("ryzen", "amd"), ("arm", "arm")):
        if key in s:
            return v
    return "unknown"


def _cores():
    """用 GetLogicalProcessorInformationEx 數物理核心、邏輯處理器，以及各核心的效率等級（區分 P 核 / E 核）。"""
    out = {"physical": os.cpu_count() or 1, "logical": os.cpu_count() or 1, "p_cores": 0, "e_cores": 0}
    if sys.platform != "win32":
        return out
    k32 = ctypes.windll.kernel32
    size = ctypes.c_ulong(0)
    k32.GetLogicalProcessorInformationEx(0, None, ctypes.byref(size))  # RelationProcessorCore = 0
    if not size.value:
        return out
    buf = ctypes.create_string_buffer(size.value)
    if not k32.GetLogicalProcessorInformationEx(0, buf, ctypes.byref(size)):
        return out
    raw, off, classes, logical = buf.raw, 0, [], 0
    mask_size = ctypes.sizeof(ctypes.c_size_t)
    while off < size.value:
        rel, sz = int.from_bytes(raw[off:off + 4], "little"), int.from_bytes(raw[off + 4:off + 8], "little")
        if sz <= 0:
            break
        if rel == 0:
            classes.append(raw[off + 9])  # EfficiencyClass：數字越大越偏效能
            groups = int.from_bytes(raw[off + 30:off + 32], "little")
            for g in range(groups):
                m = off + 32 + g * (mask_size + 8)
                logical += bin(int.from_bytes(raw[m:m + mask_size], "little")).count("1")
        off += sz
    if classes:
        out["physical"], out["logical"] = len(classes), logical or out["logical"]
        hi = max(classes)
        if hi != min(classes):
            out["p_cores"] = sum(1 for c in classes if c == hi)
            out["e_cores"] = len(classes) - out["p_cores"]
    return out


def _ram_gb():
    if sys.platform != "win32":
        try:
            return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2 ** 30
        except (ValueError, OSError, AttributeError):
            return 0.0

    class MS(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
    m = MS()
    m.dwLength = ctypes.sizeof(MS)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.ullTotalPhys / 2 ** 30


def detect_cpu():
    name, vid = "", ""
    if sys.platform == "win32":
        import winreg
        key = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
        name = (_reg(winreg.HKEY_LOCAL_MACHINE, key, "ProcessorNameString") or "").strip()
        vid = (_reg(winreg.HKEY_LOCAL_MACHINE, key, "VendorIdentifier") or "").strip()
    name = re.sub(r"\s+", " ", name) or os.environ.get("PROCESSOR_IDENTIFIER", "")
    return {"name": name, "vendor": _cpu_vendor(name, vid), **_cores()}


def _nvidia_driver(win_ver):
    """Windows 驅動版本 32.0.15.8180 → NVIDIA 版本 581.80（取最後 5 位數字）。"""
    digits = "".join((win_ver or "").split(".")[2:])
    return round(int(digits[-5:]) / 100, 2) if len(digits) >= 5 and digits.isdigit() else None


def _is_integrated(vendor, name, vram_gb, arch):
    n = name.lower()
    if vendor == "qualcomm":
        return True
    if vendor == "nvidia":
        return arch == "arm64"  # ARM64 筆電上的 NVIDIA GPU 和 CPU 共用記憶體
    if vendor == "intel":
        return not re.search(r"\barc\b.*\b(pro\s+)?[ab]\d{2,3}\b", n)  # Arc A770 / B580 / Pro B60 是獨顯；Arc 140V / Arc Graphics 是內顯
    if vendor == "amd":
        if re.search(r"radeon\(tm\) graphics|radeon graphics|\b\d{3}m\b|\b80[56]0s\b|vega \d+ graphics", n):
            return True
        return vram_gb < 2
    return vram_gb < 2


def _nvidia_smi():
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10, creationflags=NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    rows = []
    for line in out.strip().splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) >= 3 and p[1].isdigit():
            try:
                rows.append({"name": p[0], "vram_gb": int(p[1]) / 1024, "driver": float(p[2].split(".")[0] + "." + (p[2].split(".") + ["0"])[1][:2])})
            except ValueError:
                pass
    return rows


def detect_gpus(arch=None):
    """從顯示卡驅動的登錄檔讀名稱、廠商、顯存（WMI 的 AdapterRAM 超過 4GB 會溢位，不用它）。"""
    arch = arch or _arch()
    gpus, seen = [], set()
    if sys.platform == "win32":
        import winreg
        cls = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        try:
            root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, cls)
        except OSError:
            root = None
        i = 0
        while root:
            try:
                sub = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            if not sub.isdigit():
                continue
            path = cls + "\\" + sub
            dev = (_reg(winreg.HKEY_LOCAL_MACHINE, path, "MatchingDeviceId") or "").lower()
            m = re.search(r"ven_([0-9a-z]{4})", dev)
            if not m:
                continue  # 遠端桌面、虛擬顯示器、Microsoft Basic Display 等沒有實體廠商代碼
            vendor = GPU_VENDORS.get(m.group(1), "unknown")
            name = (_reg(winreg.HKEY_LOCAL_MACHINE, path, "DriverDesc") or "").strip()
            mem = _reg(winreg.HKEY_LOCAL_MACHINE, path, "HardwareInformation.qwMemorySize")
            if mem is None:
                mem = _reg(winreg.HKEY_LOCAL_MACHINE, path, "HardwareInformation.MemorySize")
                if isinstance(mem, bytes):
                    mem = int.from_bytes(mem[:8], "little")
            vram = (mem or 0) / 2 ** 30
            drv = _reg(winreg.HKEY_LOCAL_MACHINE, path, "DriverVersion") or ""
            key = (name, dev.split("&subsys")[0])
            if key in seen:
                continue
            seen.add(key)
            gpus.append({"name": name, "vendor": vendor, "vram_gb": round(vram, 1), "driver": drv,
                         "cuda_driver": _nvidia_driver(drv) if vendor == "nvidia" else None})
    smi = _nvidia_smi()  # NVIDIA 以 nvidia-smi 為準（顯存、驅動版本更準）
    for s in smi:
        g = next((g for g in gpus if g["vendor"] == "nvidia" and g["name"].lower() == s["name"].lower()), None)
        if g is None:
            g = {"name": s["name"], "vendor": "nvidia", "driver": ""}
            gpus.append(g)
        g["vram_gb"], g["cuda_driver"] = round(s["vram_gb"], 1), s["driver"]
    for g in gpus:
        g["integrated"] = _is_integrated(g["vendor"], g["name"], g.get("vram_gb") or 0, arch)
    return gpus


def detect():
    arch = _arch()
    return {"os": sys.platform, "arch": arch, "cpu": detect_cpu(), "ram_gb": round(_ram_gb(), 1),
            "gpus": detect_gpus(arch), "at": time.time()}


_cache = {}


def cached(refresh=False):
    """偵測一次要讀幾十個登錄檔鍵、可能跑 nvidia-smi：結果在進程內快取，也寫到 data/hardware.json。"""
    if _cache.get("hw") and not refresh:
        return _cache["hw"]
    from .config import DATA
    f = DATA / "hardware.json"
    if not refresh and f.exists():
        try:
            hw = json.loads(f.read_text(encoding="utf-8"))
            if time.time() - hw.get("at", 0) < 86400:
                _cache["hw"] = hw
                return hw
        except (OSError, ValueError):
            pass
    hw = detect()
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(hw, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass
    _cache["hw"] = hw
    return hw


# ---------------------------------------------------------------- 推薦
def main_gpu(hw):
    """用來跑模型的那張卡：獨顯優先（顯存最大的），其次能用的內顯。"""
    gpus = hw.get("gpus") or []
    disc = sorted((g for g in gpus if not g.get("integrated")), key=lambda g: g.get("vram_gb") or 0, reverse=True)
    if disc:
        return disc[0]
    for vendor in ("nvidia", "amd", "intel", "qualcomm"):
        for g in gpus:
            if g["vendor"] == vendor and _usable_igpu(g):
                return g
    return None


def _usable_igpu(g):
    """太老的內顯（Intel UHD / Iris Xe 之前）用 Vulkan 反而比純 CPU 慢。"""
    n = g["name"].lower()
    if g["vendor"] == "intel":
        return "arc" in n
    return g["vendor"] in ("amd", "nvidia", "qualcomm")


def backend_order(hw, gpu=None):
    """按偏好排的後端列表：第一個是推薦，後面是下載不到時的備選。"""
    gpu = gpu if gpu is not None else main_gpu(hw)
    arm = hw.get("arch") == "arm64"
    v = gpu["vendor"] if gpu else None
    if arm:
        return {"nvidia": ["cuda", "vulkan", "cpu"], "qualcomm": ["opencl", "cpu"]}.get(v, ["vulkan", "cpu"] if v else ["cpu"])
    return {"nvidia": ["cuda", "vulkan", "cpu"], "amd": ["vulkan", "hip", "cpu"], "intel": ["vulkan", "sycl", "cpu"]}.get(v, ["cpu"])


def recommend_threads(cpu):
    p, e, phys = cpu.get("p_cores") or 0, cpu.get("e_cores") or 0, cpu.get("physical") or os.cpu_count() or 4
    n = p + e // 4 if p and e else phys
    return max(2, min(16, n))


def cache_ram_mib(ctx):
    """llama-server 的提示快取（--cache-ram）：剛好放得下一份滿上下文的對話 + 32 個遞迴狀態檢查點。"""
    return int(ctx * KV_KIB_PER_TOKEN / 1024 + 63 * 33 + 32)


def recommend(hw, model_gb=MODEL_GB):
    cpu, ram = hw.get("cpu") or {}, float(hw.get("ram_gb") or 0)
    gpu = main_gpu(hw)
    order = backend_order(hw, gpu)
    backend = order[0]
    warnings = []
    vram = float(gpu.get("vram_gb") or 0) if gpu and not gpu.get("integrated") else 0.0
    if backend == "cpu":
        ctx, tier = 65536, "cpu"
    elif gpu.get("integrated"):
        ctx, tier = (131072 if ram >= 64 else 65536), "igpu"
    elif vram >= 12:
        ctx, tier = 262144, f"{int(round(vram))}gb"
    elif vram >= 8:
        ctx, tier = 131072, f"{int(round(vram))}gb"
    else:
        ctx, tier = 65536, f"{max(1, int(round(vram)))}gb"
    total = ram + vram
    if total and total < model_gb + 2:
        ctx = 32768
        warnings.append(f"顯存 + 記憶體共 {total:.0f}GB，放不下 {model_gb:.0f}GB 的模型權重，會一直從硬碟換頁讀取，速度會非常慢。建議至少 48GB（例如 16GB 顯存 + 32GB 記憶體）。")
    elif total and total < model_gb + OS_RESERVE_GB + 4:
        ctx = min(ctx, 65536)
        warnings.append(f"顯存 + 記憶體共 {total:.0f}GB，勉強放得下模型；運行時請少開其他大型程式。")
    # 提示快取放在記憶體：扣掉留在 RAM 的專家權重和系統預留後，剩多少用多少
    ram_free = ram - max(0.0, model_gb - vram) - OS_RESERVE_GB
    cram = cache_ram_mib(ctx)
    if ram_free * 1024 < cram:
        cram = max(0, int(ram_free * 1024))
    batch = 2048 if vram >= 12 else 1024 if vram >= 8 else 512
    if gpu and gpu["vendor"] == "nvidia" and backend == "cuda" and not gpu.get("cuda_driver"):
        warnings.append("讀不到 NVIDIA 驅動版本，請確認已安裝官方驅動（GeForce / Studio 驅動均可）。")
    if hw.get("arch") == "arm64":
        warnings.append("ARM64 電腦：llama.cpp 官方提供的 Windows ARM64 構建較少，下載不到 GPU 版時會改用純 CPU 版。")
    return {
        "backend": backend, "backends": order, "gpu": gpu, "tier": tier, "warnings": warnings,
        "runtime": {"ctx_size": ctx, "threads": recommend_threads(cpu), "batch_size": batch, "ubatch_size": batch,
                    "cache_type_k": "q8_0", "cache_type_v": "q8_0", "cache_ram": cram, "use_mtp": False},
        "budget": {"l1_tokens": min(65536, ctx // 2)},
    }


def describe(hw=None):
    """一行硬體描述（系統提示和介面用）。"""
    hw = hw or cached()
    cpu = hw.get("cpu") or {}
    parts = [cpu.get("name") or VENDOR_LABEL.get(cpu.get("vendor"), "CPU")]
    g = main_gpu(hw)
    if g:
        parts.append(g["name"] + (f" {g['vram_gb']:.0f}GB" if g.get("vram_gb") and not g.get("integrated") else "（內顯）"))
    if hw.get("ram_gb"):
        parts.append(f"{hw['ram_gb']:.0f}GB 記憶體")
    return " · ".join(parts)


# ---------------------------------------------------------------- llama.cpp 構建與裝置
def pick_assets(assets, backend, arch, cuda_driver=None):
    """從 Release 的資源列表裏挑出這個後端要下載的 zip（CUDA 另外要 cudart 執行庫）。找不到返回 []。"""
    key = _ASSET_KEY[backend]
    pat = re.compile(rf"^llama-.*-bin-win-({key})(?:-([\d.]+))?-{arch}\.zip$", re.I)
    cands = []
    for a in assets:
        m = pat.match(a["name"])
        if m:
            cands.append((m.group(2), a))
    if not cands:
        return []
    if backend != "cuda":
        return [cands[0][1]]

    def ver(v):
        return tuple(int(x) for x in (v or "0").split(".") if x.isdigit())
    ok = [(v, a) for v, a in cands if cuda_driver is None or cuda_driver >= CUDA_MIN_DRIVER.get(ver(v)[0] if v else 12, 999)]
    if not ok:
        return []
    # 驅動未知時選最低的 CUDA 版本（相容性最好）；已知時選驅動支援的最高版本
    v, a = (min if cuda_driver is None else max)(ok, key=lambda x: ver(x[0]))
    out = [a]
    rt = next((x for x in assets if re.match(rf"^cudart-.*win-cuda-{re.escape(v or '')}-{arch}\.zip$", x["name"], re.I)), None)
    if rt:
        out.append(rt)
    return out


def list_devices(server_exe):
    """llama-server --list-devices → [{"id": "CUDA0", "name": "...", "mib": 16275}]"""
    try:
        out = subprocess.run([str(server_exe), "--list-devices"], capture_output=True, text=True, timeout=60,
                             cwd=str(Path(server_exe).parent), creationflags=NO_WINDOW, encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return []
    devs = []
    for line in (out.stdout + out.stderr).splitlines():
        m = re.match(r"^\s+(\w+\d+):\s+(.*?)\s+\((\d+) MiB", line)
        if m:
            devs.append({"id": m.group(1), "name": m.group(2), "mib": int(m.group(3))})
    return devs


def pick_device(devices, gpu):
    """有多個裝置（例如 Vulkan 同時看到內顯和獨顯）時，選和主 GPU 同名的那個；都對不上就選顯存最大的。"""
    if len(devices) <= 1:
        return ""
    if gpu:
        words = [w for w in re.findall(r"[a-z0-9]+", gpu["name"].lower()) if w not in ("nvidia", "amd", "intel", "r", "tm", "graphics", "gpu")]
        best = max(devices, key=lambda d: sum(w in d["name"].lower() for w in words))
        if words and sum(w in best["name"].lower() for w in words):
            return best["id"]
    return max(devices, key=lambda d: d["mib"])["id"]


# ---------------------------------------------------------------- 模型檔
QWEN4_RE = re.compile(r"qwen[-_. ]?4[-_. ]?35b[-_. ]?a3b", re.I)


def is_target_model(path):
    return bool(path and QWEN4_RE.search(Path(path).name) or path and QWEN4_RE.search(Path(path).parent.name))


def model_siblings(model):
    """主模型旁邊的視覺 mmproj 和 MTP 草稿模型。"""
    d = Path(model).parent
    out = {"mmproj": "", "mtp": ""}
    for f in sorted(d.glob("*.gguf")):
        n = f.name.lower()
        if n.startswith("mmproj") and not out["mmproj"]:
            out["mmproj"] = str(f)
        elif n.startswith("mtp") and not out["mtp"]:
            out["mtp"] = str(f)
    return out


def model_size_gb(model):
    """分卷模型（-00001-of-00003）把所有分卷加起來。"""
    p = Path(model)
    m = re.search(r"-(\d{5})-of-(\d{5})\.gguf$", p.name, re.I)
    files = sorted(p.parent.glob(p.name[:m.start()] + "-*-of-" + m.group(2) + ".gguf")) if m else [p]
    try:
        return sum(f.stat().st_size for f in files) / 2 ** 30
    except OSError:
        return 0.0


def find_models(extra_dirs=(), max_depth=4):
    """在常見位置找 Qwen4-35B-A3B 的 GGUF（只看檔名，不讀內容）。"""
    from .config import ROOT
    home = Path.home()
    dirs = [ROOT / "models", ROOT.parent, home / "Downloads", home / "models", home / ".lmstudio" / "models",
            home / ".cache" / "lm-studio" / "models", home / ".cache" / "huggingface" / "hub", home / ".cache" / "modelscope" / "hub"]
    dirs += [Path(d) for d in extra_dirs if d]
    found, seen = [], set()
    for base in dirs:
        if not base.is_dir():
            continue
        base_depth = len(base.parts)
        for cur, subdirs, files in os.walk(base):
            if len(Path(cur).parts) - base_depth >= max_depth:
                subdirs[:] = []
            subdirs[:] = [s for s in subdirs if not s.startswith(".") or s in (".lmstudio", ".cache")]
            for f in files:
                n = f.lower()
                if not n.endswith(".gguf") or n.startswith(("mmproj", "mtp")) or re.search(r"-0000[2-9]-of-", n):
                    continue
                p = Path(cur) / f
                if not is_target_model(p) or str(p).lower() in seen:
                    continue
                seen.add(str(p).lower())
                found.append({"path": str(p), "gb": round(model_size_gb(p), 1), **model_siblings(p)})
    return found


def find_servers():
    """已經在磁碟上的 llama-server.exe：安裝目錄 runtime\\llama.cpp\\* 和專案旁邊的 llama-b*。"""
    from .config import ROOT
    cands = list((ROOT / "runtime" / "llama.cpp").glob("*/llama-server.exe")) + list(ROOT.parent.glob("llama-*/llama-server.exe"))
    cands.sort(key=lambda x: x.stat().st_mtime, reverse=True)
    return [str(c) for c in cands]


def main(argv=None):
    hw = detect()
    print(json.dumps({"hardware": hw, "summary": describe(hw), "recommend": recommend(hw)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
