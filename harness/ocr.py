"""截圖的文字摘要：舊截圖移出上下文時，留下一段「當時畫面上寫了什麼」的文字，而不只是一句佔位。

文字由 Windows 內建的文字識別（ocr_server.ps1，常駐一個 PowerShell 進程）讀出，再按位置排版：
- 同一行的文字按左右順序排；
- 連續 3 行以上、欄數相同的就是表格，輸出 Markdown 表格（模型讀 Markdown 表格最準）；
- 其他照行輸出，同一行的不同欄位用「 │ 」隔開。

識別在背景線程裏做（每張約 0.2 秒），結果寫成截圖旁邊的 .txt；截圖被移出上下文時才讀。
摘要一旦寫好就不再變，舊截圖換成摘要後的那段前綴保持穩定，KV 快取可以複用。
"""
import json
import subprocess
import threading
from pathlib import Path

HERE = Path(__file__).parent
LANGS = ("zh-Hant-TW", "zh-Hans-CN", "en-US")
MAX_CHARS = 800


class OCR:
    def __init__(self, lang=None):
        self.lang = lang
        self.proc = None
        self.lock = threading.Lock()
        self.dead = False   # 起不來（沒有 PowerShell / 沒有語言包）：不再嘗試

    def _start(self):
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(HERE / "ocr_server.ps1")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", creationflags=flags)
        if '"ready"' not in (self.proc.stdout.readline() or ""):
            self.close()
            raise RuntimeError("OCR 服務沒有啟動")

    def _ask(self, path, lang):
        self.proc.stdin.write(json.dumps({"path": str(path), "lang": lang}, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            self.close()
            raise RuntimeError("OCR 服務意外結束")
        return json.loads(line)

    def words(self, path):
        """[{"t", "x", "y", "w", "h", "line"}]（像素座標）。失敗返回 None。"""
        if self.dead:
            return None
        with self.lock:
            try:
                if self.proc is None or self.proc.poll() is not None:
                    self._start()
                for lang in ([self.lang] if self.lang else []) + [x for x in LANGS if x != self.lang]:
                    r = self._ask(path, lang)
                    if r.get("ok"):
                        self.lang = lang
                        return r.get("words") or []
                    if "語言包" not in str(r.get("error", "")):
                        return None   # 圖片本身有問題：這張跳過
                self.dead = True      # 一個語言包都沒有
            except (OSError, RuntimeError, ValueError):
                self.dead = True
        return None

    def close(self):
        p, self.proc = self.proc, None
        if p:
            try:
                p.stdin.close()
                p.wait(timeout=2)
            except Exception:  # noqa: BLE001
                p.kill()


def _join(tokens):
    """Windows OCR 把中日韓文字逐字拆開（「輪 到 紅 方」），拉丁文字按詞拆。中文之間不加空格。"""
    out = ""
    for t in tokens:
        if out and not (_cjk(out[-1]) or _cjk(t[0])):
            out += " "
        out += t
    return out


def _cjk(ch):
    o = ord(ch)
    return 0x2E80 <= o <= 0x9FFF or 0xF900 <= o <= 0xFAFF or 0xFF00 <= o <= 0xFFEF or 0x3000 <= o <= 0x303F


def layout(words, max_chars=MAX_CHARS):
    """OCR 結果 → 排好版的文字（表格用 Markdown）。"""
    if not words:
        return ""
    # 1) OCR 的行 → 段：一段 = 一行裏連在一起的字。同一 OCR 行裏字距超過 2.5 個字高就切成兩段（兩個欄位）
    segs = []
    by_line = {}
    for w in words:
        by_line.setdefault(w.get("li", w["line"]), []).append(w)
    for ws in by_line.values():
        ws.sort(key=lambda w: w["x"])
        cur = [ws[0]]
        for w in ws[1:]:
            prev = cur[-1]
            if w["x"] - (prev["x"] + prev["w"]) > 2.5 * max(prev["h"], w["h"]):
                segs.append(cur)
                cur = [w]
            else:
                cur.append(w)
        segs.append(cur)
    segs = [{"text": _fix(_join([w["t"] for w in s])), "x": s[0]["x"], "x1": max(w["x"] + w["w"] for w in s),
             "y": min(w["y"] for w in s), "h": max(w["h"] for w in s)} for s in segs]
    # 2) 段 → 行：縱向中心相差不到半個字高的算同一行
    segs.sort(key=lambda s: s["y"] + s["h"] / 2)
    rows = []
    for s in segs:
        c = s["y"] + s["h"] / 2
        if rows and abs(c - rows[-1]["c"]) <= 0.5 * max(s["h"], rows[-1]["h"]):
            rows[-1]["segs"].append(s)
        else:
            rows.append({"c": c, "h": s["h"], "segs": [s]})
    for r in rows:
        r["segs"].sort(key=lambda s: s["x"])
    # 3) 連續 3 行以上、每行 ≥2 段、各段能按左右位置對齊成同一組欄的是表格（OCR 漏讀的格子留空）
    out, i = [], 0
    while i < len(rows):
        j = i
        while j + 1 < len(rows) and len(rows[j + 1]["segs"]) >= 2:
            j += 1
        cols = _columns(rows[i:j + 1]) if len(rows[i]["segs"]) >= 2 and j - i + 1 >= 3 else None
        if cols:
            grid = []
            for r in rows[i:j + 1]:
                cells = [""] * len(cols)
                for s in r["segs"]:
                    cells[next(k for k, (a, b) in enumerate(cols) if s["x"] < b and s["x1"] > a)] = s["text"].replace("|", "/")
                grid.append(cells)
            out.append("| " + " | ".join(grid[0]) + " |")
            out.append("|" + "---|" * len(cols))
            out += ["| " + " | ".join(c) + " |" for c in grid[1:]]
            i = j + 1
        else:
            out.append(" │ ".join(s["text"] for s in rows[i]["segs"]))
            i += 1
    text = "\n".join(out)
    return text if len(text) <= max_chars else text[:max_chars] + "……"


def _columns(rows):
    """把幾行的段按橫向範圍併成欄：[(x0, x1)]。同一行有兩段落在同一欄（對不齊）就不是表格，返回 None。"""
    spans = sorted((s["x"], s["x1"]) for r in rows for s in r["segs"])
    cols = []
    for a, b in spans:
        if cols and a < cols[-1][1]:
            cols[-1] = (cols[-1][0], max(cols[-1][1], b))
        else:
            cols.append((a, b))
    if len(cols) < 2:
        return None
    for r in rows:
        hit = [next(k for k, (a, b) in enumerate(cols) if s["x"] < b and s["x1"] > a) for s in r["segs"]]
        if len(hit) != len(set(hit)):
            return None
    return cols


def _fix(text):
    """OCR 常見誤讀：數量前的 x 被讀成注音「ㄨ」。"""
    import re
    return re.sub(r"ㄨ(?=\s*\d)", "x", text)


_engine = None
_engine_lock = threading.Lock()


def engine(lang=None):
    global _engine
    with _engine_lock:
        if _engine is None:
            _engine = OCR(lang)
        return _engine


def summary_path(image_path):
    return Path(image_path).with_suffix(".txt")


def raw_path(image_path):
    p = Path(image_path)
    return p.with_name(p.stem + ".raw.png")


def summarize_async(image_path, raw_bytes, lang=None):
    """背景識別不帶標記的截圖（raw_bytes，PNG），摘要寫到 image_path 旁邊的 .txt。
    帶標記的那張不能拿來識別：編號、框線會混進文字裏。"""
    raw_png = raw_path(image_path)
    raw_png.write_bytes(raw_bytes)

    def work():
        try:
            words = engine(lang).words(raw_png)
            text = layout(words) if words is not None else None
            if text is not None:
                tmp = summary_path(image_path).with_suffix(".tmp")
                tmp.write_text(text, encoding="utf-8")
                tmp.replace(summary_path(image_path))
        finally:
            try:
                Path(raw_png).unlink()
            except OSError:
                pass
    threading.Thread(target=work, daemon=True).start()


def read_summary(image_path, wait=3.0):
    """讀摘要；識別還沒做完就最多等 wait 秒，免得摘要之後才出現、打爛 KV 快取。沒有摘要返回 None。"""
    import time
    p, raw_png = summary_path(image_path), raw_path(image_path)
    end = time.time() + wait
    while not p.exists() and raw_png.exists() and time.time() < end:
        time.sleep(0.05)
    try:
        return p.read_text(encoding="utf-8")
    except OSError:
        return None
