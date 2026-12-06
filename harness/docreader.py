"""文件讀取：把 PDF / Word / Excel / PowerPoint / 純文字轉成帶結構的 Markdown 文字。

- .pdf                 pymupdf（每頁一段；沒有文字層的頁面會標記為掃描件）
- .docx                python-docx（標題 → #，清單 → -，表格 → Markdown 表格，按原文順序）
- .xlsx .xlsm          openpyxl（每個工作表一段，公式取 Excel 保存時的計算值）
- .pptx                python-pptx（每張投影片一段：標題、文字框、表格、備註）
- .doc .rtf .odt / .xls .ods / .ppt .odp
                       用本機 Office（COM）轉成新格式後再讀，結果快取在 data/doc-cache/
- .txt .md .csv 等     自動判斷編碼（UTF-8 / UTF-16 / GB18030 / Big5）

抽取結果按「單元」（頁 / 工作表 / 投影片 / 整篇）快取，doc_read 再按 pages 或行號分段給模型。
"""
import datetime
import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

from .config import DATA

CACHE = DATA / "doc-cache"
EXTRACT_VERSION = 2  # 改了抽取邏輯就加一，舊快取自動失效

PDF_EXT = {".pdf"}
WORD_EXT = {".docx", ".docm"}
WORD_LEGACY = {".doc", ".rtf", ".odt", ".wps"}
EXCEL_EXT = {".xlsx", ".xlsm"}
EXCEL_LEGACY = {".xls", ".ods", ".et"}
PPT_EXT = {".pptx", ".pptm"}
PPT_LEGACY = {".ppt", ".odp", ".pps", ".ppsx", ".dps"}
DOC_EXT = PDF_EXT | WORD_EXT | WORD_LEGACY | EXCEL_EXT | EXCEL_LEGACY | PPT_EXT | PPT_LEGACY

MAX_SHEET_ROWS = 3000
MAX_SHEET_COLS = 60
MAX_CELL_CHARS = 300


class DocError(Exception):
    pass


# ---------------- 編碼 ----------------
def decode_bytes(raw):
    """判斷文字檔編碼。返回 (text, encoding)。"""
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace"), "utf-8-sig"
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace"), "utf-16"
    for enc in ("utf-8", "gb18030", "big5"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8（有無法解碼的字元）"


def read_text_file(p):
    text, enc = decode_bytes(Path(p).read_bytes())
    return text.replace("\r\n", "\n").replace("\r", "\n"), enc


# ---------------- 快取 ----------------
def _key(p):
    st = p.stat()
    return hashlib.sha1(f"{EXTRACT_VERSION}|{p}|{st.st_size}|{st.st_mtime_ns}".encode("utf-8")).hexdigest()[:20]


def _cache_get(key):
    f = CACHE / f"{key}.json"
    if f.exists():
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    return None


def _cache_put(key, doc):
    CACHE.mkdir(parents=True, exist_ok=True)
    (CACHE / f"{key}.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


# ---------------- Office COM 轉換（舊格式 → 新格式 / PDF） ----------------
_PS_WORD = r"""
$ErrorActionPreference = 'Stop'
$app = New-Object -ComObject Word.Application
$app.Visible = $false; $app.DisplayAlerts = 0
try {
  # 傳一個假密碼：有密碼保護的檔案會直接報錯，而不是彈出輸入框卡住
  $d = $app.Documents.Open($env:HA_SRC, $false, $true, $false, 'x', 'x')
  if ($env:HA_FMT -eq 'pdf') { $d.ExportAsFixedFormat($env:HA_DST, 17) } else { $d.SaveAs2($env:HA_DST, 16) }
  $d.Close($false)
} finally { $app.Quit() }
"""
_PS_EXCEL = r"""
$ErrorActionPreference = 'Stop'
$app = New-Object -ComObject Excel.Application
$app.Visible = $false; $app.DisplayAlerts = $false; $app.AskToUpdateLinks = $false
try {
  $w = $app.Workbooks.Open($env:HA_SRC, 0, $true, 5, 'x')
  if ($env:HA_FMT -eq 'pdf') { $w.ExportAsFixedFormat(0, $env:HA_DST) } else { $w.SaveAs($env:HA_DST, 51) }
  $w.Close($false)
} finally { $app.Quit() }
"""
_PS_PPT = r"""
$ErrorActionPreference = 'Stop'
$app = New-Object -ComObject PowerPoint.Application
try {
  $p = $app.Presentations.Open($env:HA_SRC + '::x', -1, 0, 0)
  if ($env:HA_FMT -eq 'pdf') { $p.SaveAs($env:HA_DST, 32) } else { $p.SaveAs($env:HA_DST, 24) }
  $p.Close()
} finally { $app.Quit() }
"""


def _office_kind(ext):
    if ext in WORD_EXT | WORD_LEGACY:
        return "Word", _PS_WORD
    if ext in EXCEL_EXT | EXCEL_LEGACY:
        return "Excel", _PS_EXCEL
    if ext in PPT_EXT | PPT_LEGACY:
        return "PowerPoint", _PS_PPT
    raise DocError(f"不支援轉換的格式：{ext}")


def office_convert(p, fmt):
    """用本機 Office 把 p 轉成 fmt（'docx' / 'xlsx' / 'pptx' / 'pdf'），返回轉換後的路徑（有快取）。"""
    p = Path(p)
    ext = p.suffix.lower()
    app, script = _office_kind(ext)
    CACHE.mkdir(parents=True, exist_ok=True)
    dst = CACHE / f"{_key(p)}.{fmt}"
    if dst.exists() and dst.stat().st_size > 0:
        return dst
    env = {**os.environ, "HA_SRC": str(p), "HA_DST": str(dst), "HA_FMT": fmt}
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                            "-Command", script], env=env, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=180, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise DocError(f"用 {app} 轉換 {p.name} 超時（180 秒）。檔案可能有密碼保護或彈出了對話框。")
    except FileNotFoundError:
        raise DocError("找不到 powershell.exe，無法調用 Office 轉換舊格式檔案")
    if not dst.exists() or dst.stat().st_size == 0:
        err = (r.stderr or r.stdout or "").strip().splitlines()
        hint = next((l for l in err if l.strip() and not l.startswith(("At line", "+", "所在位置"))), "") if err else ""
        if any(x in (r.stderr or "") for x in ("80040154", "REGDB_E_CLASSNOTREG")):
            raise DocError(f"本機沒有安裝 Microsoft {app}，無法讀取 {ext} 舊格式。請另存為新格式（如 .docx/.xlsx/.pptx）或 PDF 再讀。")
        raise DocError(f"用 {app} 轉換 {p.name} 失敗（可能有密碼保護或檔案損壞）：{hint[:300]}")
    return dst


# ---------------- 各格式抽取 ----------------
def _clean_cell(v):
    if v is None:
        return ""
    if isinstance(v, float):
        v = int(v) if v.is_integer() and abs(v) < 1e15 else round(v, 10)
    elif isinstance(v, datetime.datetime):
        v = v.strftime("%Y-%m-%d %H:%M") if (v.hour or v.minute) else v.strftime("%Y-%m-%d")
    elif isinstance(v, (datetime.date, datetime.time)):
        v = v.isoformat()
    s = str(v).replace("\r", "").replace("\n", "<br>").replace("|", "\\|").strip()
    return s[:MAX_CELL_CHARS] + "…" if len(s) > MAX_CELL_CHARS else s


def _md_table(rows):
    rows = [r for r in rows if any(c for c in r)]
    if not rows:
        return ""
    w = max(len(r) for r in rows)
    rows = [list(r) + [""] * (w - len(r)) for r in rows]
    out = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * w]
    out += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(out)


def extract_pdf(p):
    try:
        import pymupdf
    except ImportError:
        import fitz as pymupdf  # 舊版名稱
    units, scanned = [], []
    try:
        doc = pymupdf.open(str(p))
    except Exception as e:  # noqa: BLE001
        raise DocError(f"無法打開 PDF：{e}")
    with doc:
        if doc.needs_pass:
            raise DocError("PDF 有密碼保護，無法讀取")
        meta = {k: v for k, v in (doc.metadata or {}).items() if v and k in ("title", "author", "subject")}
        for i, page in enumerate(doc, 1):
            text = page.get_text("text", sort=True).strip()
            if len(text) < 20 and page.get_images():
                scanned.append(i)
                text = (text + "\n" if text else "") + f"[此頁沒有文字層（可能是掃描件或圖片），可用 as_images=true, pages=\"{i}\" 轉成圖片查看]"
            units.append({"label": f"第 {i} 頁", "text": text or "（空白頁）"})
    return {"kind": "PDF", "unit_name": "頁", "units": units, "meta": meta, "scanned": scanned}


def _docx_blocks(doc):
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    body = doc.element.body
    for child in body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            yield Paragraph(child, doc)
        elif tag == "tbl":
            yield Table(child, doc)


def extract_docx(p):
    import docx
    from docx.table import Table
    try:
        doc = docx.Document(str(p))
    except Exception as e:  # noqa: BLE001
        raise DocError(f"無法打開 Word 檔：{e}")
    lines = []
    for b in _docx_blocks(doc):
        if isinstance(b, Table):
            rows = []
            for r in b.rows:
                cells, prev = [], None
                for c in r.cells:  # 合併儲存格會重複出現，去掉相鄰重複
                    if prev is not None and c._tc is prev:
                        continue
                    prev = c._tc
                    cells.append(_clean_cell(c.text))
                rows.append(cells)
            t = _md_table(rows)
            if t:
                lines += ["", t, ""]
            continue
        text = b.text.strip()
        if not text:
            if lines and lines[-1] != "":
                lines.append("")
            continue
        style = (b.style.name if b.style is not None else "") or ""
        sl = style.lower()
        if sl.startswith("heading") or style.startswith("標題") or style.startswith("标题"):
            digits = "".join(ch for ch in style if ch.isdigit())
            lvl = min(int(digits or 1), 6)
            lines += ["", "#" * lvl + " " + text, ""]
        elif sl == "title" or style in ("標題", "标题"):
            lines += ["", "# " + text, ""]
        elif "list" in sl or "清單" in style or "列表" in style or b._p.pPr is not None and b._p.pPr.numPr is not None:
            lines.append("- " + text)
        else:
            lines.append(text)
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    cp = doc.core_properties
    meta = {k: v for k, v in (("title", cp.title), ("author", cp.author)) if v}
    return {"kind": "Word", "unit_name": "段", "units": [{"label": "全文", "text": text or "（文件沒有文字內容）"}], "meta": meta}


def extract_xlsx(p):
    import openpyxl
    try:
        wb = openpyxl.load_workbook(str(p), read_only=True, data_only=True)
    except Exception as e:  # noqa: BLE001
        raise DocError(f"無法打開 Excel 檔：{e}")
    # 不是 Excel 保存的檔案（程式生成的）公式沒有快取值：同時讀一份公式版，沒有值時顯示公式
    try:
        wbf = openpyxl.load_workbook(str(p), read_only=True, data_only=False)
    except Exception:  # noqa: BLE001
        wbf = None
    units = []
    try:
        for si, ws in enumerate(wb.worksheets):
            rows, more_rows, more_cols, maxc = [], False, False, 0
            frows = wbf.worksheets[si].iter_rows(values_only=True) if wbf else iter(())
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                if i >= MAX_SHEET_ROWS:
                    more_rows = True
                    break
                frow = next(frows, None) or ()
                row = [v if v is not None or j >= len(frow) or not (isinstance(frow[j], str) and frow[j].startswith("="))
                       else f"（公式 {frow[j]}，未計算）" for j, v in enumerate(row)]
                cells = [_clean_cell(v) for v in row]
                while cells and not cells[-1]:
                    cells.pop()
                if len(cells) > MAX_SHEET_COLS:
                    cells, more_cols = cells[:MAX_SHEET_COLS], True
                maxc = max(maxc, len(cells))
                rows.append(cells)
            while rows and not rows[-1]:
                rows.pop()
            hidden = getattr(ws, "sheet_state", "visible") != "visible"
            label = f"工作表「{ws.title}」" + ("（隱藏）" if hidden else "")
            if not rows:
                units.append({"label": label, "text": "（空工作表）", "name": ws.title})
                continue
            # 加上列號欄，方便模型引用儲存格位置（如 B7）
            from openpyxl.utils import get_column_letter
            header = ["列"] + [get_column_letter(c + 1) for c in range(maxc)]
            body = [[str(i + 1)] + r for i, r in enumerate(rows)]
            note = f"{len(rows)} 列 × {maxc} 欄"
            if more_rows:
                note += f"，只讀取了前 {MAX_SHEET_ROWS} 列"
            if more_cols:
                note += f"，只讀取了前 {MAX_SHEET_COLS} 欄"
            units.append({"label": label, "text": f"（{note}）\n\n" + _md_table([header] + body), "name": ws.title})
    finally:
        wb.close()
        if wbf:
            wbf.close()
    return {"kind": "Excel", "unit_name": "工作表", "units": units, "meta": {}}


def extract_csv(p):
    import csv
    import io
    text, enc = read_text_file(p)
    delim = "\t" if p.suffix.lower() == ".tsv" else ","
    try:
        delim = csv.Sniffer().sniff(text[:4000], delimiters=",\t;|").delimiter
    except csv.Error:
        pass
    rows = []
    for i, r in enumerate(csv.reader(io.StringIO(text), delimiter=delim)):
        if i >= MAX_SHEET_ROWS:
            break
        rows.append([_clean_cell(c) for c in r[:MAX_SHEET_COLS]])
    return {"kind": "CSV", "unit_name": "表", "units": [{"label": "表格", "text": _md_table(rows) or "（空檔案）"}],
            "meta": {"encoding": enc}}


def _shape_texts(shape):
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    out = []
    if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
        for s in shape.shapes:
            out += _shape_texts(s)
        return out
    if getattr(shape, "has_table", False) and shape.has_table:
        rows = [[_clean_cell(c.text) for c in r.cells] for r in shape.table.rows]
        t = _md_table(rows)
        if t:
            out.append(t)
        return out
    if getattr(shape, "has_chart", False) and shape.has_chart:
        ch = shape.chart
        title = ch.chart_title.text_frame.text if ch.has_title and ch.chart_title.has_text_frame else ""
        series = []
        try:
            cats = [str(c) for c in ch.plots[0].categories]
            for s in ch.plots[0].series:
                series.append(f"{s.name}: " + ", ".join(f"{c}={v}" for c, v in zip(cats, s.values)))
        except Exception:  # noqa: BLE001
            pass
        out.append(f"[圖表{('：' + title) if title else ''}]" + ("\n" + "\n".join(series) if series else ""))
        return out
    if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
        out.append("[圖片]")
        return out
    if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
        paras = []
        for para in shape.text_frame.paragraphs:
            t = para.text.replace(chr(11), chr(10)).strip()
            if t:
                paras.append(("  " * para.level + "- " if para.level else "") + t)
        if paras:
            out.append("\n".join(paras))
    return out


def extract_pptx(p):
    from pptx import Presentation
    try:
        prs = Presentation(str(p))
    except Exception as e:  # noqa: BLE001
        raise DocError(f"無法打開 PowerPoint 檔：{e}")
    units = []
    for i, slide in enumerate(prs.slides, 1):
        title_shape = slide.shapes.title
        title = title_shape.text.strip() if title_shape is not None and title_shape.has_text_frame else ""
        parts = []
        for sh in slide.shapes:
            if title_shape is not None and sh.shape_id == title_shape.shape_id:
                continue
            parts += _shape_texts(sh)
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip() if slide.notes_slide.notes_text_frame else ""
            if notes:
                parts.append("備註：" + notes)
        label = f"第 {i} 張投影片" + (f"：{title}" if title else "")
        units.append({"label": label, "text": "\n\n".join(parts) or "（沒有文字）"})
    return {"kind": "PowerPoint", "unit_name": "張", "units": units, "meta": {}}


def extract_text(p):
    text, enc = read_text_file(p)
    return {"kind": "文字", "unit_name": "段", "units": [{"label": "全文", "text": text}], "meta": {"encoding": enc}}


def extract(p):
    """返回 {kind, unit_name, units:[{label,text}], meta, converted_from?}。有快取。"""
    p = Path(p)
    ext = p.suffix.lower()
    key = _key(p)
    cached = _cache_get(key)
    if cached:
        return cached
    converted = None
    if ext in WORD_LEGACY:
        converted, ext = office_convert(p, "docx"), ".docx"
    elif ext in EXCEL_LEGACY:
        converted, ext = office_convert(p, "xlsx"), ".xlsx"
    elif ext in PPT_LEGACY:
        converted, ext = office_convert(p, "pptx"), ".pptx"
    src = converted or p
    if ext in PDF_EXT:
        doc = extract_pdf(src)
    elif ext in WORD_EXT:
        doc = extract_docx(src)
    elif ext in EXCEL_EXT:
        doc = extract_xlsx(src)
    elif ext in PPT_EXT:
        doc = extract_pptx(src)
    elif ext in (".csv", ".tsv"):
        doc = extract_csv(src)
    else:
        doc = extract_text(src)
    if converted:
        doc["converted_from"] = p.suffix.lower()
    doc["at"] = time.time()
    _cache_put(key, doc)
    return doc


# ---------------- 頁面轉圖片（給視覺模組看掃描件 / 圖表） ----------------
def render_pages(p, pages, out_dir, dpi=130):
    """把指定頁（從 1 開始）渲染成 PNG。非 PDF 先用 Office 轉 PDF。返回 [(頁碼, 檔案路徑)]。"""
    try:
        import pymupdf
    except ImportError:
        import fitz as pymupdf
    p = Path(p)
    pdf = p if p.suffix.lower() == ".pdf" else office_convert(p, "pdf")
    out_dir.mkdir(parents=True, exist_ok=True)
    res = []
    with pymupdf.open(str(pdf)) as doc:
        for n in pages:
            if not (1 <= n <= doc.page_count):
                continue
            pix = doc[n - 1].get_pixmap(dpi=dpi)
            # 太大的頁面縮小，避免圖片 token 爆掉
            if max(pix.width, pix.height) > 1800:
                pix = doc[n - 1].get_pixmap(dpi=int(dpi * 1800 / max(pix.width, pix.height)))
            f = out_dir / f"{hashlib.sha1(f'{pdf}|{n}|{time.time()}'.encode()).hexdigest()[:10]}.png"
            pix.save(str(f))
            res.append((n, f))
    return res


def parse_pages(spec, units):
    """'3' / '2-5' / '1,4,7-9' / 工作表名稱 → 單元索引列表（從 0 開始）。"""
    spec = str(spec).strip()
    if not spec:
        return list(range(len(units)))
    names = [u.get("name") for u in units]
    if spec in names:
        return [names.index(spec)]
    idx = []
    for part in spec.replace("，", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if part in names:
            idx.append(names.index(part))
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            try:
                a, b = int(a or 1), int(b or len(units))
            except ValueError:
                raise DocError(f"pages 格式不對：{spec}（例：\"3\"、\"2-5\"、\"1,4,7-9\"，Excel 也可以寫工作表名稱）")
            idx += list(range(a - 1, min(b, len(units))))
        else:
            try:
                idx.append(int(part) - 1)
            except ValueError:
                raise DocError(f"找不到「{part}」。可用的工作表：{', '.join(n for n in names if n) or '（無）'}")
    bad = [i + 1 for i in idx if not (0 <= i < len(units))]
    if bad:
        raise DocError(f"超出範圍：{bad}（共 {len(units)} 個單元）")
    return list(dict.fromkeys(idx))
