"""Qwen4-35B-A3B 模型檔：在本機找、讀檔頭辨認、從 Hugging Face / ModelScope 下載（斷點續傳 + SHA256 校驗）。

預設下載來源是 llama.cpp 官方組織的 ggml-org/Qwen4-35B-A3B-GGUF：Horizon 開發和實測用的就是它的 Q4_K
（三個分卷 + mmproj，SHA256 已比對）。Hugging Face 和 ModelScope 上都有同一個倉庫，中國大陸預設用 ModelScope。
其他倉庫也可以選，但不在官方 / 知名量化者名單裏的會提示「可能是改過的版本」。

命令列：python -m harness setup --download-model [--quant Q4_K] [--source modelscope]
"""
import ctypes
import hashlib
import http.client
import json
import os
import re
import shutil
import string
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import gguf
from . import hardware as HW

DEFAULT_REPO = "ggml-org/Qwen4-35B-A3B-GGUF"
# 官方和知名量化者：搜尋結果裏標「推薦」；其他（例如去審查、蒸餾、合併的改版）會提示
TRUSTED_OWNERS = ("ggml-org", "Qwen", "unsloth", "bartowski", "lmstudio-community")
# 量化偏好：Horizon 的預算、上下文、速度都是按 Q4_K(_M) 實測的
QUANT_PREFERENCE = ["Q4_K_M", "Q4_K", "UD-Q4_K_XL", "Q4_K_S", "Q4_K_L", "IQ4_NL", "IQ4_XS", "Q4_0", "Q4_1",
                    "UD-Q3_K_XL", "Q3_K_L", "Q3_K_M", "IQ3_M", "Q3_K_S", "UD-IQ3_S", "IQ3_XS", "UD-IQ3_XXS", "IQ3_XXS",
                    "UD-Q2_K_XL", "Q2_K_L", "Q2_K", "IQ2_M", "UD-IQ2_M", "IQ2_S", "IQ2_XS",
                    "Q5_K_M", "Q5_K_S", "Q6_K", "Q8_0"]
UA = "Horizon-Agents-setup"
SOURCES = {
    "huggingface": {"label": "Hugging Face", "page": "https://huggingface.co/{repo}"},
    "modelscope": {"label": "ModelScope（魔搭）", "page": "https://modelscope.cn/models/{repo}"},
}


def default_source(region):
    return "modelscope" if (region or "").upper() == "CN" else "huggingface"


def _get_json(url, data=None, method=None, timeout=30):
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"User-Agent": UA, "Content-Type": "application/json", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


# ---------------------------------------------------------------- 本機
SKIP_DIRS = {"windows", "program files", "program files (x86)", "programdata", "$recycle.bin", "system volume information",
             "recovery", "perflogs", "msocache", "$windows.~bt", "$windows.~ws", "$winreagent", "config.msi", "intel", "amd",
             "nvidia", "node_modules", ".git", "__pycache__", "appdata", "site-packages", ".venv", "venv"}
_scan_cache = {}


def _fixed_drives():
    if sys.platform != "win32":
        return [Path("/")]
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    out = []
    for i, letter in enumerate(string.ascii_uppercase):
        if mask >> i & 1:
            root = f"{letter}:\\"
            if ctypes.windll.kernel32.GetDriveTypeW(root) == 3:  # DRIVE_FIXED：不掃網路磁碟、USB 隨身碟、光碟
                out.append(Path(root))
    return out


def _scan_roots():
    from .config import ROOT
    home = Path.home()
    deep = [ROOT / "models", ROOT.parent, home / "Downloads", home / "models", home / "Documents",
            home / ".lmstudio" / "models", home / ".cache" / "lm-studio" / "models",
            home / ".cache" / "huggingface" / "hub", home / ".cache" / "modelscope" / "hub", home / "Desktop"]
    return [(d, 5) for d in deep] + [(d, 3) for d in _fixed_drives()]


def _walk(base, depth, deadline, out):
    base_depth = len(base.parts)
    try:
        for cur, dirs, files in os.walk(base, onerror=lambda e: None):
            if time.time() > deadline:
                return
            d = len(Path(cur).parts) - base_depth
            dirs[:] = [x for x in dirs if x.lower() not in SKIP_DIRS and not x.startswith(("$", "."))
                       or x in (".lmstudio", ".cache", "hub", ".ollama")] if d < depth else []
            for f in files:
                if f.lower().endswith(".gguf"):
                    out.add(str(Path(cur) / f))
    except OSError:
        pass


def _ollama_blobs():
    """Ollama 把模型存成沒有副檔名的 blob；只看 1GB 以上的檔案，用檔頭判斷。"""
    d = Path(os.environ.get("OLLAMA_MODELS") or Path.home() / ".ollama" / "models") / "blobs"
    try:
        return [str(p) for p in d.iterdir() if p.is_file() and p.stat().st_size > 2 ** 30]
    except OSError:
        return []


def classify_file(path):
    """讀檔頭判斷一個 GGUF 是什麼：main（主模型）/ mmproj / mtp / other / None（不是 GGUF）。"""
    ok, info = gguf.identify(path)
    if ok is None:
        return None, info
    name = Path(path).name.lower()
    if gguf.is_projector(info) or name.startswith("mmproj"):
        return ("mmproj" if ok or "qwen4" in name else "other"), info
    if not ok and not HW.QWEN4_RE.search(name):
        return "other", info
    if name.startswith("mtp") or "x1.1b" in (info.get("size_label") or "").lower():
        return "mtp", info
    return "main", info


def siblings(model):
    """主模型同一資料夾裏的 mmproj 和 MTP：先看檔名，再用檔頭確認。"""
    d = Path(model).parent
    out = {"mmproj": "", "mtp": ""}
    try:
        files = sorted(d.glob("*.gguf"))
    except OSError:
        return out
    for f in files:
        if f == Path(model) or re.search(r"-0000[2-9]-of-", f.name):
            continue
        kind, _ = classify_file(f)
        if kind is None:  # 檔頭讀不了：退回看檔名
            kind = next((k for k in ("mmproj", "mtp") if f.name.lower().startswith(k)), None)
        if kind in ("mmproj", "mtp") and not out[kind]:
            out[kind] = str(f)
    return out


def find_local(extra_dirs=(), refresh=False, budget_s=12):
    """在常見位置和各個固定磁碟（往下 3 層）找 Qwen4-35B-A3B，用檔頭辨認，改過檔名也找得到。結果會快取。"""
    key = tuple(extra_dirs)
    if not refresh and key in _scan_cache:
        return _scan_cache[key]
    deadline = time.time() + budget_s
    paths = set()
    for d in [Path(x) for x in extra_dirs if x]:
        _walk(d, 3, deadline, paths)
    for d, depth in _scan_roots():
        if d.is_dir():
            _walk(d, depth, deadline, paths)
    paths.update(_ollama_blobs())
    found, seen = [], set()
    for p in sorted(paths):
        if re.search(r"-0000[2-9]-of-\d{5}\.gguf$", p, re.I):
            continue  # 分卷只看第一卷
        real = os.path.realpath(p).lower()
        if real in seen:
            continue
        seen.add(real)
        kind, info = classify_file(p)
        if kind != "main":
            continue
        size = HW.model_size_gb(p)
        if size < 6:
            continue  # MTP 草稿模型、殘缺檔
        found.append({"path": p, "gb": round(size, 1), "name": info.get("name") or Path(p).stem,
                      "by_header": True, **siblings(p)})
    found.sort(key=lambda x: (not re.search(r"q4_k", x["path"], re.I), x["path"]))
    _scan_cache[key] = found
    return found


# ---------------------------------------------------------------- 遠端倉庫
def search(source, query="Qwen4-35B-A3B GGUF", limit=15):
    """搜尋倉庫：[{repo, downloads, trusted}]。官方倉庫永遠排第一。"""
    out = []
    if source == "huggingface":
        q = urllib.parse.quote(query.replace(" GGUF", ""))
        for m in _get_json(f"https://huggingface.co/api/models?search={q}&filter=gguf&sort=downloads&direction=-1&limit={limit}"):
            out.append({"repo": m["id"], "downloads": m.get("downloads") or 0})
    else:
        body = json.dumps({"PageSize": limit, "PageNumber": 1, "SortBy": "Default", "Target": "", "SingleCriterion": [], "Name": query}).encode()
        d = _get_json("https://modelscope.cn/api/v1/dolphin/models", body, "PUT")
        for m in ((d.get("Data") or {}).get("Model") or {}).get("Models") or []:
            if m.get("Path") and m.get("Name"):
                out.append({"repo": f"{m['Path']}/{m['Name']}", "downloads": m.get("Downloads") or 0})
    out = [x for x in out if re.search(r"qwen[-_ ]?4[-_ ]?35b[-_ ]?a3b", x["repo"], re.I) and "gguf" in x["repo"].lower()]
    for x in out:
        x["trusted"] = x["repo"].split("/")[0] in TRUSTED_OWNERS and not re.search(r"uncensor|abliterat|heretic|distill|merge|old$", x["repo"], re.I)
    if not any(x["repo"] == DEFAULT_REPO for x in out):
        out.insert(0, {"repo": DEFAULT_REPO, "downloads": None, "trusted": True})
    out.sort(key=lambda x: (x["repo"] != DEFAULT_REPO, not x["trusted"], -(x["downloads"] or 0)))
    return out


def list_files(source, repo):
    """倉庫裏的 GGUF：[{path, size, sha256}]。"""
    if not re.match(r"^[\w.\-]+/[\w.\-]+$", repo or "") or any(p.startswith(".") for p in repo.split("/")):
        raise ValueError(f"倉庫名稱格式不對：{repo}（應該像 ggml-org/Qwen4-35B-A3B-GGUF）")
    files = []
    if source == "huggingface":
        for x in _get_json(f"https://huggingface.co/api/models/{repo}/tree/main?recursive=true"):
            if x.get("type") == "file" and x["path"].endswith(".gguf"):
                files.append({"path": x["path"], "size": (x.get("lfs") or {}).get("size") or x.get("size") or 0,
                              "sha256": (x.get("lfs") or {}).get("oid") or ""})
    else:
        d = _get_json(f"https://modelscope.cn/api/v1/models/{repo}/repo/files?Revision=master&Recursive=true")
        for x in (d.get("Data") or {}).get("Files") or []:
            if x.get("Type", "blob") != "tree" and x.get("Path", "").endswith(".gguf"):
                files.append({"path": x["Path"], "size": x.get("Size") or 0, "sha256": (x.get("Sha256") or "").lower()})
    return files


def file_url(source, repo, path):
    q = urllib.parse.quote(path)
    if source == "huggingface":
        return f"https://huggingface.co/{repo}/resolve/main/{q}"
    return f"https://modelscope.cn/models/{repo}/resolve/master/{q}"


def _quant_of(path):
    name = Path(path).name
    m = re.match(r"(?i)^.*?35b[-_.]a3b[-_.](.+?)(?:-\d{5}-of-\d{5})?\.gguf$", name)
    return m.group(1) if m else None


def plan(files, hw=None, quant=None, want_mmproj=True, want_mtp=False):
    """整理成可選的量化版本，挑出推薦的那個，算出要下載哪些檔案、總大小，以及這台電腦放不放得下。"""
    hw = hw or HW.cached()
    groups = {}
    mmprojs, mtps = [], []
    for f in files:
        base = Path(f["path"]).name.lower()
        if base.startswith("mmproj"):
            mmprojs.append(f)
        elif base.startswith("mtp"):
            mtps.append(f)
        else:
            q = _quant_of(f["path"])
            if q and not re.search(r"imatrix", q, re.I):  # imatrix 是量化用的校準資料，不是模型
                groups.setdefault(q, []).append(f)
    # 同一組檔案的別名（例如 ggml-org 的 Q4_K 和 Q4_K_M 完全一樣）合併成一項
    quants, seen = [], {}
    for q, fs in sorted(groups.items()):
        fs.sort(key=lambda x: x["path"])
        sig = tuple(x["sha256"] or x["path"] for x in fs)
        if sig in seen and all(x["sha256"] for x in fs):
            seen[sig]["aliases"].append(q)
            continue
        item = {"quant": q, "aliases": [], "files": fs, "gb": round(sum(x["size"] for x in fs) / 2 ** 30, 1)}
        if item["gb"] < 5:
            continue  # 殘缺或不是主模型的檔案
        seen[sig] = item
        quants.append(item)

    def rank(item):
        names = [item["quant"]] + item["aliases"]
        r = min((QUANT_PREFERENCE.index(n) for n in names if n in QUANT_PREFERENCE), default=999)
        return r

    quants.sort(key=lambda x: (rank(x), x["gb"]))
    ram = float(hw.get("ram_gb") or 0)
    g = HW.main_gpu(hw)
    vram = float(g.get("vram_gb") or 0) if g and not g.get("integrated") else 0.0
    usable = ram + vram - HW.OS_RESERVE_GB
    for item in quants:
        item["fits"] = usable <= 0 or item["gb"] <= usable
        item["tuned"] = bool({"Q4_K", "Q4_K_M"} & set([item["quant"]] + item["aliases"]))
    warnings = []
    # 放得下的裏面挑偏好最高的（不在偏好表裏的排最後，但總比放不下好）；都放不下就給最推薦的那個並警告
    rec = next((x for x in quants if x["fits"]), None) or (quants[0] if quants else None)
    if rec and not rec["tuned"]:
        warnings.append(f"推薦的 {rec['quant']} 不是 Horizon 實測用的 Q4_K / Q4_K_M：上下文和速度參數可能要自己再調。")
    if quants and not any(x["fits"] for x in quants):
        warnings.append(f"顯存 + 記憶體約 {ram + vram:.0f}GB，這個倉庫裏沒有放得下的版本，會一直從硬碟換頁讀取，非常慢。")
    chosen = next((x for x in quants if quant in [x["quant"]] + x["aliases"]), None) or rec
    if chosen and not chosen["fits"] and usable > 0:
        warnings.append(f"{chosen['quant']} 約 {chosen['gb']}GB，超過這台電腦可用的顯存 + 記憶體（約 {usable:.0f}GB），會非常慢。")
    pick = lambda xs, pref: next((x for p in pref for x in xs if p in Path(x["path"]).name.upper()), xs[0] if xs else None)  # noqa: E731
    mm = pick(mmprojs, ["Q8_0", "F16", "BF16", "F32"]) if want_mmproj else None
    mt = pick(mtps, ["Q4_0", "Q8_0", "BF16"]) if want_mtp else None
    todo = (chosen["files"] if chosen else []) + [x for x in (mm, mt) if x]
    return {
        "quants": [{k: v for k, v in x.items() if k != "files"} | {"files": [f["path"] for f in x["files"]]} for x in quants],
        "recommended": rec["quant"] if rec else None, "quant": chosen["quant"] if chosen else None,
        "has_mmproj": bool(mmprojs), "has_mtp": bool(mtps),
        "files": todo, "total_gb": round(sum(x["size"] for x in todo) / 2 ** 30, 1), "warnings": warnings,
    }


def default_dest(repo=DEFAULT_REPO):
    from .config import ROOT
    return str(ROOT / "models" / repo.split("/")[-1])


# ---------------------------------------------------------------- 下載
JOB = {"running": False, "cancel": False, "phase": "", "file": "", "done": 0, "total": 0, "speed": 0, "eta": None,
       "error": "", "result": "", "dest": "", "log": []}


class Cancelled(Exception):
    pass


def _hash_existing(path, h, job, label):
    done = 0
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            if job.get("cancel"):
                raise Cancelled()
            h.update(chunk)
            done += len(chunk)
            job.update(phase="verify", file=f"{label}（校驗已下載的 {done / 2 ** 30:.1f} GB）")
    return done


def _fetch(url, dest, size, sha, job, base_done, tries=8):
    """下載一個檔案到 dest.part，支援續傳；完成後校驗 SHA256 再改名。"""
    part = dest.with_name(dest.name + ".part")
    label = dest.name
    h = hashlib.sha256()
    if dest.exists() and dest.stat().st_size == size:
        _hash_existing(dest, h, job, label)
        if not sha or h.hexdigest() == sha:
            return
        dest.unlink()  # 已有的檔案不對，重新下載
        h = hashlib.sha256()
    have = part.stat().st_size if part.exists() else 0
    if have > size:
        part.unlink()
        have = 0
    if have:
        _hash_existing(part, h, job, label)
    attempt = 0
    win = []  # (時間, 已完成位元組)：算最近 8 秒的速度
    while have < size:
        headers = {"User-Agent": UA}
        if have:
            headers["Range"] = f"bytes={have}-"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as r:
                if have and r.status != 206:  # 伺服器不支援續傳：從頭來
                    have, h = 0, hashlib.sha256()
                with open(part, "ab" if have else "wb") as f:
                    while True:
                        if job.get("cancel"):
                            raise Cancelled()
                        chunk = r.read(1 << 18)  # 256KB：慢速連線下進度和暫停也夠靈敏
                        if not chunk:
                            break
                        f.write(chunk)
                        h.update(chunk)
                        have += len(chunk)
                        now = time.time()
                        win.append((now, base_done + have))
                        while len(win) > 2 and now - win[0][0] > 20:  # 最近 20 秒的平均速度
                            win.pop(0)
                        speed = (win[-1][1] - win[0][1]) / max(0.5, win[-1][0] - win[0][0]) if len(win) > 1 else 0
                        done = base_done + have
                        job.update(phase="download", file=label, done=done, speed=speed,
                                   eta=(job["total"] - done) / speed if speed > 0 else None)
            attempt = 0 if have < size else attempt
            if have < size:
                raise ConnectionError("連線提前結束")
        except Cancelled:
            raise
        except (urllib.error.URLError, OSError, http.client.HTTPException, ConnectionError, TimeoutError) as e:
            if isinstance(e, urllib.error.HTTPError) and e.code in (401, 403, 404):
                raise RuntimeError(f"{label}：伺服器拒絕（HTTP {e.code}）") from None
            attempt += 1
            if attempt > tries:
                raise RuntimeError(f"{label} 下載失敗（重試 {tries} 次）：{e}") from None
            job.update(phase="retry", file=f"{label}（網路中斷，{min(60, 2 ** attempt)} 秒後第 {attempt} 次重試）")
            for _ in range(min(60, 2 ** attempt)):
                if job.get("cancel"):
                    raise Cancelled()
                time.sleep(1)
    if sha and h.hexdigest() != sha:
        part.unlink(missing_ok=True)
        raise RuntimeError(f"{label} 的 SHA256 對不上（下載損壞或被竄改），已刪除，請重新下載")
    part.replace(dest)


def download(source, repo, files, dest, job=None, on_done=None):
    """依序下載 files（plan()["files"]）到 dest。返回主模型第一卷的路徑。"""
    job = job if job is not None else JOB
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    total = sum(f["size"] for f in files)
    have = sum((dest / Path(f["path"]).name).stat().st_size for f in files if (dest / Path(f["path"]).name).exists())
    have += sum((dest / (Path(f["path"]).name + ".part")).stat().st_size for f in files if (dest / (Path(f["path"]).name + ".part")).exists())
    free = shutil.disk_usage(dest).free
    if total - have + 2 ** 30 > free:
        raise RuntimeError(f"磁碟空間不夠：還要下載 {(total - have) / 2 ** 30:.1f} GB，{dest.anchor} 只剩 {free / 2 ** 30:.1f} GB")
    job.update(total=total, done=0, dest=str(dest), phase="download", file="連線中…")
    base = 0
    for f in files:
        _fetch(file_url(source, repo, f["path"]), dest / Path(f["path"]).name, f["size"], f["sha256"], job, base)
        base += f["size"]
        job.update(done=base)
    main = next((dest / Path(f["path"]).name for f in files
                 if not Path(f["path"]).name.lower().startswith(("mmproj", "mtp")) and not re.search(r"-0000[2-9]-of-", f["path"])), None)
    _scan_cache.clear()
    return str(main) if main else ""


def start_job(source, repo, quant, want_mmproj, want_mtp, dest, on_done=None):
    if JOB["running"]:
        return public_job()
    JOB.update(running=True, cancel=False, phase="prepare", file="讀取檔案清單…", done=0, total=0, speed=0, eta=None,
               error="", result="", dest=dest)

    def run():
        try:
            p = plan(list_files(source, repo), quant=quant, want_mmproj=want_mmproj, want_mtp=want_mtp)
            if not p["files"]:
                raise RuntimeError("這個倉庫裏沒有可下載的模型檔")
            path = download(source, repo, p["files"], dest)
            JOB.update(result=path, phase="done", file="下載完成，SHA256 全部校驗通過")
            if on_done:
                on_done(path)
        except Cancelled:
            JOB.update(phase="cancelled", file="已暫停，下次會從斷點繼續")
        except Exception as e:  # noqa: BLE001
            JOB.update(phase="error", error=f"{e}")
        finally:
            JOB["running"] = False

    threading.Thread(target=run, daemon=True).start()
    return public_job()


def cancel_job():
    JOB["cancel"] = True
    return public_job()


def public_job():
    return {k: v for k, v in JOB.items() if k != "log"}


def cli_download(region, quant=None, source=None, dest=None, want_mtp=False):
    """命令列：下載推薦版本，印進度。"""
    source = source or default_source(region)
    p = plan(list_files(source, DEFAULT_REPO), quant=quant, want_mtp=want_mtp)
    for w in p["warnings"]:
        print("⚠", w)
    dest = dest or default_dest()
    print(f"從 {SOURCES[source]['label']} 下載 {DEFAULT_REPO} 的 {p['quant']}，共 {p['total_gb']} GB → {dest}")
    job = {"cancel": False, "total": 0}
    stop = threading.Event()

    def show():
        while not stop.wait(2):
            if job.get("total"):
                eta = job.get("eta")
                print(f"[{int(job.get('done', 0) * 100 / job['total']):3d}%] {job.get('file', '')} · "
                      f"{job.get('speed', 0) / 2 ** 20:.0f} MB/s" + (f" · 剩約 {eta / 60:.0f} 分鐘" if eta else ""), flush=True)
    threading.Thread(target=show, daemon=True).start()
    try:
        return download(source, DEFAULT_REPO, p["files"], dest, job)
    finally:
        stop.set()
