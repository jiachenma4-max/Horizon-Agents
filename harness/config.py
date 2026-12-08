"""讀取 / 保存 config.json，提供預設值。"""
import copy
import json
import os
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("HORIZON_DATA") or ROOT / "data")
UI_DIR = ROOT / "ui"
CONFIG_PATH = Path(os.environ.get("HORIZON_CONFIG") or ROOT / "config.json")

# 安裝程式下載的可攜式 Node.js（runtime/node）：加進本進程的 PATH，本機執行的 node / npx 和 Codex CLI 都找得到，不用改系統設定
_NODE = ROOT / "runtime" / "node"
if (_NODE / "node.exe").exists() and str(_NODE).lower() not in os.environ.get("PATH", "").lower():
    os.environ["PATH"] = str(_NODE) + os.pathsep + os.environ.get("PATH", "")

def _find_python312():
    """找 Python 3.12（uv 安裝的優先），給本機執行建立專用虛擬環境用；找不到就用目前的直譯器。"""
    import glob
    import sys
    cands = sorted(glob.glob(os.path.join(os.environ.get("APPDATA", ""), "uv", "python", "cpython-3.12*", "python.exe")), reverse=True)
    cands += [r"C:\Python312\python.exe", os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Python", "Python312", "python.exe")]
    for c in cands:
        if os.path.isfile(c):
            return c
    base = getattr(sys, "_base_executable", None) or sys.executable  # 在虛擬環境裏時用它的基礎直譯器
    return base.replace("pythonw.exe", "python.exe")


DEFAULTS = {
    "runtime": {
        "llama_server": "",
        "model": "",
        "mtp": "",
        "mmproj": "",
        "host": "127.0.0.1",
        "port": 8080,
        "ctx_size": 65536,  # 首次設定會按顯存重新推算
        "cache_type_k": "q8_0",
        "cache_type_v": "q8_0",
        "batch_size": 2048,
        "ubatch_size": 2048,
        "use_mtp": False,
        "spec_draft_n_max": 2,
        "threads": 0,  # 0 = 按 CPU 自動推算（混合架構：P 核 + E 核 / 4；其他：物理核心數，最多 16）
        "device": "",  # 多張顯卡時指定 llama-server 用哪個裝置（例如 CUDA0、Vulkan1）；空 = 自動
        "cache_ram": 0,  # 提示快取上限（MiB）；0 = 按上下文自動推算
        "use_vision": True,
        "vision_mode": "on_demand",
        "vision_idle_minutes": 10,
        "image_min_tokens": 1024,
        "image_max_tokens": 1024,
        "extra_args": [],
    },
    # lang：介面的預設語言 zh-Hant / zh-Hans / en（安裝程式按 Windows 語言寫入）；空 = 按瀏覽器語言判斷。介面裏選過就以那個為準
    "ui": {"host": "127.0.0.1", "port": 8765, "open_browser": True, "lang": ""},
    "budget": {
        "l1_tokens": 65536,
        "reserve_output": 16384,
        "pinned_max": 4000,
        "summary_max": 6000,
        "recall_max": 3000,
        "tool_result_max": 6000,
        "compact_trigger": 0.85,
        "keep_recent_turns": 3,
        "keep_images_turns": 2,
    },
    "generation": {
        "reasoning_effort": "high",
        "temperature": 1.0,
        "top_p": 0.95,
        "top_k": 20,
        "max_steps": 150,
        "think_cap_tokens": 10000,  # 單步思考超過這麼多 tokens 還沒產出就中止重做；0 = 不限制
        "preserve_thinking": True,  # 保留歷史思考（模型預設），新一輪開頭不用重算上一輪
        # 按思考強度單獨設定思考上限 / 輸出預留；沒列出的強度用上面的 think_cap_tokens 和 budget.reserve_output
        "effort_profiles": {"xhigh": {"think_cap_tokens": 30000, "reserve_output": 32768}},
    },
    # 額外允許存取的磁碟根目錄；會話的工作資料夾和 Qwen 的工作區總是允許，不用寫在這裏
    "workspace": {"roots": [], "allow_write": True},
    # 本機執行：mode = allowlist（放行清單內直接跑，其餘確認）/ confirm_all / auto；python = 建立 data/pyenv 用的直譯器
    "exec": {"enabled": True, "mode": "allowlist", "python": _find_python312(), "timeout": 120, "max_timeout": 1800},
    # 上網：search_backend = auto（按 search_order 用第一個有金鑰 / 可用的：DeepSeek → 百度 → Brave → Codex）/ deepseek / baidu / brave / codex / off
    "web": {"enabled": True, "search_backend": "auto"},
    "cloud": {"confirm_each_call": True, "effort": "high", "max_output_tokens": 16000, "max_chars": 24000, "prefer": ["anthropic", "openai", "codex"], "limits": {"per_minute": 6, "per_day": 100}, "providers": {"anthropic": {"enabled": False, "model": "claude-opus-5-5"}, "openai": {"enabled": False, "model": ""}, "codex": {"enabled": True, "model": "", "timeout": 300}}}, "security": {"declared_region": "", "check_egress_region": True, "egress_must_match": True, "preflight_minutes": 10, "private_paths": [], "unsupported_regions": {}}, "thermal": {"enabled": True, "limits": {"cpu": 90, "gpu": 85, "ram": 75, "ssd": 70}, "hwinfo_csv": ""},
    # 桌面操作（computer use）：enabled 打開後 Qwen 多一個 computer 工具，能對使用者選定的視窗截圖、點擊、打字。
    # coords = norm1000（0–1000 相對座標，Qwen 系列視覺模型的定位方式，實測誤差 0–3 像素）/ pixel（截圖像素座標，實測偏差大）；keep_screens = 上下文裏保留最近幾張截圖
    # ocr_summary = 舊截圖移出上下文時換成畫面文字的摘要（Windows 內建 OCR，表格排成 Markdown）；ocr_lang 留空 = 依次試繁中、簡中、英文
    "computer": {"enabled": False, "coords": "norm1000", "keep_screens": 3, "max_side": 1600, "allow_win_key": False, "think_cap_tokens": 3000,
                 "ocr_summary": True, "ocr_lang": None, "deny_exe": [], "deny_titles": []},
    # 自己的瀏覽器（browser 工具）：獨立的 Edge 視窗和設定檔（data/own-browser），不動使用者的滑鼠鍵盤；headless = 不顯示視窗
    "browser": {"enabled": False, "headless": False, "width": 1280, "height": 900},
    "embedding": {"enabled": False, "python": "", "model_dir": "", "device": "cpu", "dimensions": 256},
    # 首次設定：github_mirror = 下載 llama.cpp 用的鏡像前綴（可選，檔案仍按 GitHub 的 SHA256 校驗）
    "setup": {"github_mirror": ""},
}

_lock = threading.Lock()


def _merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load():
    data = {}
    if CONFIG_PATH.exists():
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    return _merge(DEFAULTS, data)


def save(cfg):
    with _lock:
        tmp = CONFIG_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(CONFIG_PATH)
