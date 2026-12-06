"""首次啟動設定：偵測硬體 → 下載對應顯卡的 llama.cpp 官方構建 → 找到 Qwen4-35B-A3B 模型 → 寫 config.json。

兩個入口：
- 介面：沒有 config.json、找不到 llama-server 或模型時，介面會先顯示設定頁（/api/setup*）。
- 命令列（安裝程式在最後一步調用）：
    python -m harness setup --region TW --llama auto
    python -m harness setup --llama skip --model D:\\models\\Qwen4-35B-A3B-Q4_K-00001-of-00003.gguf

下載只連 api.github.com 和 GitHub Release 的下載地址（或你指定的鏡像前綴），
每個檔案都用 GitHub 提供的 SHA256 校驗，對不上就刪掉，不會解壓。
"""
import argparse
import hashlib
import json
import re
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from . import config as C
from . import gguf
from . import hardware as HW
from . import models as M

# 每個構建都是一個 b<編號> 的 Release，而且標成 pre-release（所以不能用 /releases/latest，它會跳過 pre-release）
RELEASE_API = "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=15"
UA = "Horizon-Agents-setup"

# 介面上可選的地區（ISO 3166-1 代碼）。用途：雲端服務的地區策略、下載來源（中國大陸用國內鏡像）。
REGIONS = [("TW", "台灣", "Taiwan"), ("HK", "香港", "Hong Kong"), ("MO", "澳門", "Macao"), ("CN", "中國大陸", "Mainland China"),
           ("JP", "日本", "Japan"), ("KR", "韓國", "Korea"), ("SG", "新加坡", "Singapore"), ("MY", "馬來西亞", "Malaysia"),
           ("TH", "泰國", "Thailand"), ("VN", "越南", "Vietnam"), ("PH", "菲律賓", "Philippines"), ("ID", "印尼", "Indonesia"),
           ("IN", "印度", "India"), ("AU", "澳洲", "Australia"), ("NZ", "紐西蘭", "New Zealand"), ("US", "美國", "United States"),
           ("CA", "加拿大", "Canada"), ("GB", "英國", "United Kingdom"), ("DE", "德國", "Germany"), ("FR", "法國", "France"),
           ("NL", "荷蘭", "Netherlands"), ("ES", "西班牙", "Spain"), ("IT", "義大利", "Italy"), ("BR", "巴西", "Brazil")]

# 模型下載頁（介面上「在瀏覽器打開」用）；程式內下載見 models.py
MODEL_PAGES = {
    "huggingface": "https://huggingface.co/ggml-org/Qwen4-35B-A3B-GGUF",
    "modelscope": "https://modelscope.cn/models/ggml-org/Qwen4-35B-A3B-GGUF",
}

LLAMA_DIR = C.ROOT / "runtime" / "llama.cpp"


# ---------------------------------------------------------------- 狀態
def problems(cfg):
    r = cfg["runtime"]
    out = []
    if not C.CONFIG_PATH.exists():
        out.append("還沒有 config.json")
    from .runtime import find_server
    if not find_server(cfg):
        out.append("找不到 llama-server.exe")
    if not r.get("model") or not Path(r["model"]).exists():
        out.append("還沒有選擇模型檔")
    if not (cfg.get("security") or {}).get("declared_region"):
        out.append("還沒有選擇所在地區")
    return out


def status(cfg, refresh=False):
    hw = HW.cached(refresh)
    rec = HW.recommend(hw)
    model = cfg["runtime"].get("model") or ""
    if model and Path(model).exists():
        rec = HW.recommend(hw, max(HW.model_size_gb(model), 1.0))
    from .runtime import find_server
    srv = find_server(cfg)
    return {
        "needed": bool(problems(cfg)), "problems": problems(cfg),
        "hardware": hw, "summary": HW.describe(hw), "recommend": rec, "backends": HW.BACKENDS,
        "servers": HW.find_servers(), "models": M.find_local([str(Path(model).parent.parent)] if model else [], refresh=refresh),
        "current": {"llama_server": str(srv) if srv else "", "model": model, "mmproj": cfg["runtime"].get("mmproj") or "",
                    "mtp": cfg["runtime"].get("mtp") or "", "region": (cfg.get("security") or {}).get("declared_region") or "",
                    "target_model": _target(model) if model else None},
        "regions": REGIONS, "model_pages": MODEL_PAGES, "job": dict(JOB),
        "download": {"repo": M.DEFAULT_REPO, "sources": {k: v["label"] for k, v in M.SOURCES.items()},
                     "source": M.default_source((cfg.get("security") or {}).get("declared_region")),
                     "dest": M.default_dest(), "job": M.public_job()},
    }


def _target(model):
    """先讀檔頭判斷（改過檔名也認得），讀不了再看檔名。"""
    if not Path(model).exists():
        return None
    ok, _ = gguf.identify(model)
    return HW.is_target_model(model) if ok is None else ok


# ---------------------------------------------------------------- 套用
def apply(cfg, llama_server=None, model=None, mmproj=None, mtp=None, region=None, tune=True):
    """把選擇寫進設定。tune=True 時按硬體重新推算上下文、線程、批次、提示快取（已有的手動調整會被覆蓋）。"""
    r = cfg["runtime"]
    if llama_server is not None:
        r["llama_server"] = str(Path(llama_server)) if llama_server else ""
    if model is not None:
        r["model"] = str(Path(model)) if model else ""
        sib = M.siblings(model) if model else {"mmproj": "", "mtp": ""}
        r["mmproj"] = str(mmproj) if mmproj is not None else sib["mmproj"]
        r["mtp"] = str(mtp) if mtp is not None else sib["mtp"]
        r["use_vision"] = bool(r["mmproj"])
    if region is not None:
        cfg.setdefault("security", {})["declared_region"] = region.strip().upper()
    if tune:
        hw = HW.cached()
        size = HW.model_size_gb(r["model"]) if r.get("model") and Path(r["model"]).exists() else HW.MODEL_GB
        rec = HW.recommend(hw, max(size, 1.0))
        for k, v in rec["runtime"].items():
            r[k] = v
        # 舊版把提示快取寫在 extra_args 裏：改用 runtime.cache_ram 後去掉，避免重複
        ea = list(r.get("extra_args") or [])
        for flag in ("--cache-ram", "-cram"):
            while flag in ea:
                i = ea.index(flag)
                del ea[i:i + 2]
        r["extra_args"] = ea
        cfg["budget"]["l1_tokens"] = rec["budget"]["l1_tokens"]
        from .runtime import find_server
        srv = find_server(cfg)
        r["device"] = HW.pick_device(HW.list_devices(srv), rec["gpu"]) if srv else ""
        cfg.setdefault("setup", {})["hardware"] = HW.describe(hw)
    cfg.setdefault("setup", {})["done_at"] = time.strftime("%Y-%m-%d %H:%M")
    C.save(cfg)
    return cfg


# ---------------------------------------------------------------- 下載 llama.cpp
JOB = {"running": False, "pct": 0, "msg": "", "error": "", "result": ""}


def _get(url, timeout=30, tries=4):
    """連線失敗（逾時、TLS 握手失敗、斷線）自動重試；HTTP 錯誤（404 等）直接拋出。"""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/vnd.github+json"})
    for i in range(tries):
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, OSError):
            if i == tries - 1:
                raise
            time.sleep(2 * (i + 1))


def _download_retry(url, dest, digest, progress, label, tries=3):
    """下載中途斷線就從頭再來（檔案小，不做續傳）；校驗失敗不重試。"""
    for i in range(tries):
        try:
            return _download(url, dest, digest, progress, label)
        except (urllib.error.URLError, OSError, ConnectionError) as e:
            if isinstance(e, urllib.error.HTTPError) or i == tries - 1:
                raise
            progress(0, f"{label}：網路中斷，第 {i + 1} 次重試…")
            time.sleep(3 * (i + 1))


def _download(url, dest, digest, progress, label):
    h = hashlib.sha256()
    with _get(url, timeout=60) as resp, open(dest, "wb") as f:
        total = int(resp.headers.get("Content-Length") or 0)
        done, last = 0, 0
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            h.update(chunk)
            done += len(chunk)
            if total and time.time() - last > 0.5:
                last = time.time()
                progress(int(done * 100 / total), f"下載 {label}：{done / 2 ** 20:.0f} / {total / 2 ** 20:.0f} MB")
    want = (digest or "").split(":", 1)[-1].lower()
    if want and h.hexdigest() != want:
        Path(dest).unlink(missing_ok=True)
        raise RuntimeError(f"{label} 的 SHA256 對不上（下載損壞或被竄改），已刪除")
    return bool(want)


def _extract(zpath, dest):
    dest = Path(dest).resolve()
    with zipfile.ZipFile(zpath) as z:
        for m in z.infolist():
            target = (dest / m.filename).resolve()
            if dest != target and dest not in target.parents:
                raise RuntimeError(f"壓縮檔裏有不安全的路徑：{m.filename}")
        z.extractall(dest)


def fetch_llama(backend="auto", mirror="", progress=None):
    """下載最新的 llama.cpp 官方 Windows 構建到 runtime/llama.cpp/<版本>-<後端>/，返回 llama-server.exe 路徑。
    backend=auto 時按硬體推薦的順序試（例如 NVIDIA：cuda → vulkan → cpu），Release 裏沒有的就換下一個。"""
    progress = progress or (lambda pct, msg: print(f"[{pct:3d}%] {msg}", flush=True))
    hw = HW.cached()
    gpu = HW.main_gpu(hw)
    order = HW.backend_order(hw, gpu) if backend == "auto" else [backend]
    progress(0, "查詢 llama.cpp 最新版本…")
    with _get(RELEASE_API) as resp:
        rels = json.loads(resp.read().decode("utf-8"))
    tag, b, picked = None, None, []
    # 從最新的構建往前找：最新那個的 Windows 檔案可能還在上傳
    for rel in rels:
        if rel.get("draft") or not re.match(r"^b\d+$", rel.get("tag_name", "")):
            continue
        for b in order:
            picked = HW.pick_assets(rel.get("assets") or [], b, hw.get("arch", "x64"), (gpu or {}).get("cuda_driver") if b == "cuda" else None)
            if picked:
                tag = rel["tag_name"]
                break
        if picked:
            break
    if not picked:
        raise RuntimeError(f"最近的 llama.cpp Release 裏沒有適合這台電腦的構建（試過：{', '.join(order)}）")
    dest = LLAMA_DIR / f"{tag}-{b}"
    exe = dest / "llama-server.exe"
    if exe.exists():
        progress(100, f"已經有 {tag}（{HW.BACKENDS[b]}）")
        return str(exe), b, tag
    tmp = LLAMA_DIR / "_download"
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        for a in picked:
            url = a["browser_download_url"]
            if mirror:
                url = mirror.rstrip("/") + "/" + url
            z = tmp / a["name"]
            verified = _download_retry(url, z, a.get("digest"), progress, a["name"])
            if not verified:
                progress(0, f"注意：GitHub 沒有提供 {a['name']} 的 SHA256，無法校驗")
            progress(100, f"解壓 {a['name']}…")
            _extract(z, dest)
        found = next(iter(dest.rglob("llama-server.exe")), None)
        if not found:
            raise RuntimeError("壓縮檔裏沒有 llama-server.exe")
        if found.parent != dest:  # 有些構建多包一層資料夾
            for f in found.parent.iterdir():
                shutil.move(str(f), str(dest / f.name))
        return str(exe), b, tag
    except BaseException:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- 溫度感測元件（LibreHardwareMonitor）
# HorizonSensors.exe 是用 LibreHardwareMonitorLib 0.9.6（.NET Framework 構建）編譯的，所以固定這個版本。
# MPL-2.0 授權；從官方 GitHub Release 下載到使用者電腦，按 GitHub 提供的 SHA256 校驗，不隨 Horizon 分發。
LHM_TAG = "v0.9.6"
LHM_ASSET = "LibreHardwareMonitor.zip"
LHM_DEST = C.ROOT / "runtime" / "LibreHardwareMonitor-0.9.6"
LHM_REPO = "https://github.com/LibreHardwareMonitor/LibreHardwareMonitor"
PAWNIO_PAGE = "https://github.com/namazso/PawnIO.Setup/releases"  # CPU / 記憶體溫度需要的簽名驅動（使用者自己安裝）
LHM_JOB = {"running": False, "msg": "", "error": "", "result": ""}


def fetch_lhm(mirror="", progress=None):
    """下載 LibreHardwareMonitor 到 runtime/LibreHardwareMonitor-0.9.6，返回目錄。已經有了就直接返回。"""
    from .thermal import find_lhm
    progress = progress or (lambda pct, msg: print(f"[{pct:3d}%] {msg}", flush=True))
    have = find_lhm()
    if have:
        progress(100, f"已經有 LibreHardwareMonitor：{have}")
        return str(have)
    progress(0, "查詢 LibreHardwareMonitor " + LHM_TAG + "…")
    with _get(f"https://api.github.com/repos/LibreHardwareMonitor/LibreHardwareMonitor/releases/tags/{LHM_TAG}") as resp:
        rel = json.loads(resp.read().decode("utf-8"))
    a = next((x for x in rel.get("assets") or [] if x["name"] == LHM_ASSET), None)
    if not a:
        raise RuntimeError(f"{LHM_TAG} 裏找不到 {LHM_ASSET}")
    tmp = C.ROOT / "runtime" / "_download"
    tmp.mkdir(parents=True, exist_ok=True)
    z = tmp / LHM_ASSET
    url = (mirror.rstrip("/") + "/" if mirror else "") + a["browser_download_url"]
    try:
        if not _download_retry(url, z, a.get("digest"), progress, LHM_ASSET):
            raise RuntimeError("GitHub 沒有提供校驗值，為安全起見不安裝")
        _extract(z, LHM_DEST)
        lib = next(iter(LHM_DEST.rglob("LibreHardwareMonitorLib.dll")), None)
        if not lib:
            raise RuntimeError("壓縮檔裏沒有 LibreHardwareMonitorLib.dll")
        if lib.parent != LHM_DEST:
            for f in lib.parent.iterdir():
                shutil.move(str(f), str(LHM_DEST / f.name))
        (LHM_DEST / "SOURCE.txt").write_text(
            f"LibreHardwareMonitor {LHM_TAG}（{LHM_ASSET}）\n授權：Mozilla Public License 2.0\n"
            f"原始碼：{LHM_REPO}\n下載自：{a['browser_download_url']}\nSHA256：{a.get('digest', '')}\n", encoding="utf-8")
        progress(100, f"已安裝 LibreHardwareMonitor {LHM_TAG}（SHA256 已校驗）")
        return str(LHM_DEST)
    except BaseException:
        shutil.rmtree(LHM_DEST, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def start_lhm_job(cfg, on_done=None):
    if LHM_JOB["running"]:
        return dict(LHM_JOB)
    LHM_JOB.update(running=True, msg="準備下載…", error="", result="")

    def run():
        try:
            LHM_JOB["result"] = fetch_lhm((cfg.get("setup") or {}).get("github_mirror", ""),
                                          lambda pct, msg: LHM_JOB.update(msg=msg))
            if on_done:
                on_done()
        except Exception as e:  # noqa: BLE001
            LHM_JOB["error"] = f"{type(e).__name__}: {e}"
        finally:
            LHM_JOB["running"] = False

    threading.Thread(target=run, daemon=True).start()
    return dict(LHM_JOB)


def start_fetch_job(cfg, backend="auto"):
    """介面用：在背景下載，進度寫進 JOB，下載完自動填進設定。"""
    if JOB["running"]:
        return dict(JOB)
    JOB.update(running=True, pct=0, msg="準備下載…", error="", result="")

    def prog(pct, msg):
        JOB.update(pct=pct, msg=msg)

    def run():
        try:
            exe, b, tag = fetch_llama(backend, (cfg.get("setup") or {}).get("github_mirror", ""), prog)
            cfg["runtime"]["llama_server"] = exe
            C.save(cfg)
            JOB.update(result=exe, msg=f"已安裝 llama.cpp {tag}（{HW.BACKENDS[b]}）", pct=100)
        except Exception as e:  # noqa: BLE001
            JOB.update(error=f"{type(e).__name__}: {e}")
        finally:
            JOB["running"] = False

    threading.Thread(target=run, daemon=True).start()
    return dict(JOB)


# ---------------------------------------------------------------- 檔案對話框
PICK_FILE = r"""
import sys, tkinter as tk
from tkinter import filedialog
root = tk.Tk(); root.withdraw(); root.attributes('-topmost', True)
kind = sys.argv[1]
types = [('llama-server', 'llama-server.exe')] if kind == 'server' else [('GGUF', '*.gguf')]
p = filedialog.askopenfilename(title=sys.argv[2], filetypes=types + [('*', '*.*')], initialdir=sys.argv[3] if len(sys.argv) > 3 else None)
root.destroy()
sys.stdout.buffer.write((p or '').encode('utf-8'))
"""


def pick_file(kind, initial=None):
    import subprocess
    title = "選擇 llama-server.exe" if kind == "server" else "選擇 Qwen4-35B-A3B 的 GGUF 模型（分卷選第一個 00001）"
    args = [sys.executable, "-I", "-c", PICK_FILE, kind, title] + ([initial] if initial else [])
    r = subprocess.run(args, capture_output=True, timeout=900)
    p = r.stdout.decode("utf-8", "replace").strip()
    return str(Path(p)) if p else None


# ---------------------------------------------------------------- 命令列
def main(argv):
    ap = argparse.ArgumentParser(prog="python -m harness setup", description="Horizon Agents 首次設定")
    ap.add_argument("--region", help="所在國家 / 地區代碼，例如 TW、JP、US")
    ap.add_argument("--llama", default="auto", choices=["auto", "skip"] + list(HW.BACKENDS),
                    help="下載哪個 llama.cpp 構建（auto = 按顯卡選；skip = 不下載）")
    ap.add_argument("--mirror", default="", help="GitHub 下載鏡像前綴（可選；檔案仍按 GitHub 的 SHA256 校驗）")
    ap.add_argument("--model", help="Qwen4-35B-A3B GGUF 路徑；不填就自動在常見位置找")
    ap.add_argument("--no-tune", action="store_true", help="不按硬體改上下文、線程等參數")
    ap.add_argument("--lang", choices=["zh-Hant", "zh-Hans", "en"], help="介面的預設語言（介面裏選過語言就以那個為準）")
    ap.add_argument("--sensors", default="auto", choices=["auto", "skip"],
                    help="下載溫度感測元件 LibreHardwareMonitor（MPL-2.0，約 7MB；讀 CPU / AMD、Intel 顯卡 / SSD 溫度）")
    ap.add_argument("--download-model", action="store_true",
                    help=f"本機沒有模型時，從 {M.DEFAULT_REPO} 下載推薦的版本（約 32GB，可續傳）")
    ap.add_argument("--quant", help="下載哪個量化版本（預設按硬體推薦，通常是 Q4_K）")
    ap.add_argument("--source", choices=list(M.SOURCES), help="下載來源（預設：中國大陸用 modelscope，其他用 huggingface）")
    a = ap.parse_args(argv)

    cfg = C.load()
    hw = HW.cached(refresh=True)
    rec = HW.recommend(hw)
    print("硬體：", HW.describe(hw))
    print("推薦後端：", " → ".join(HW.BACKENDS[b] for b in rec["backends"]))
    for w in rec["warnings"]:
        print("⚠", w)
    if a.lang:
        cfg["ui"]["lang"] = a.lang
    if a.mirror:
        cfg.setdefault("setup", {})["github_mirror"] = a.mirror
    server = None
    if a.llama != "skip":
        try:
            server, b, tag = fetch_llama(a.llama, a.mirror)
            print(f"llama.cpp {tag}（{HW.BACKENDS[b]}）：{server}")
        except Exception as e:  # noqa: BLE001
            print(f"⚠ 下載 llama.cpp 失敗：{e}\n  之後可以在介面的設定頁重試，或手動選擇已有的 llama-server.exe。")
    if a.sensors != "skip":
        try:
            fetch_lhm(a.mirror)
            print("CPU / 記憶體溫度還需要 PawnIO 驅動（簽名驅動，需要你自己安裝）：", PAWNIO_PAGE)
        except Exception as e:  # noqa: BLE001
            print(f"⚠ 下載溫度感測元件失敗：{e}\n  之後可以在介面右欄的「硬體溫度」點擊重試。")
    model = a.model
    if not model:
        print("在本機找 Qwen4-35B-A3B（讀檔頭辨認）…")
        found = M.find_local()
        if len(found) == 1:
            model = found[0]["path"]
            print("找到模型：", model)
        elif found:
            model = found[0]["path"]
            print("找到多個，先用第一個（可以在介面的設定頁換）：", *[f["path"] for f in found], sep="\n  ")
        elif a.download_model:
            try:
                model = M.cli_download(a.region, a.quant, a.source)
                print("下載完成：", model)
            except Exception as e:  # noqa: BLE001
                print(f"⚠ 下載模型失敗：{e}\n  再執行一次會從斷點繼續，也可以在介面的設定頁下載。")
        else:
            src = M.default_source(a.region)
            print(f"沒有找到 Qwen4-35B-A3B 的 GGUF。推薦下載 {M.DEFAULT_REPO} 的 Q4_K（約 31GB）+ mmproj（0.6GB）：")
            print("   加上 --download-model 讓 Horizon 下載，或在介面的設定頁下載；手動下載頁：", MODEL_PAGES[src])
    if model and _target(model) is False:
        print("⚠ 這個檔名看起來不是 Qwen4-35B-A3B。Horizon Agents 只針對這個模型適配，其他模型可能無法正常工作。")
    apply(cfg, llama_server=server, model=model, region=a.region, tune=not a.no_tune)
    left = problems(cfg)
    print("設定已寫入：", C.CONFIG_PATH)
    print("還需要：" + "、".join(left) if left else "完成，可以啟動了。")
    return 0
