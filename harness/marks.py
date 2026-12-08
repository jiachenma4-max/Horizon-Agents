"""標記（Set-of-Mark）+ 點擊核對 + 重複失敗閘門：computer / browser 兩個工具共用。

借鏡 SO-101 的大小腦：物體位置由代碼定位，大模型不估座標。這裏「代碼定位」的來源有兩種：
- 元素：網頁的按鈕 / 連結 / 輸入框，桌面程式的子控件（Win32 / WinForms）；
- 變化區域：和上一張截圖比對，畫面變了的地方（例如選中棋子後出現的可走位置圓點、彈出的選單）。
每個標記有編號，畫在截圖上；模型回答「點 #7」，座標由代碼換算。編號在一次會話裏一直往上數，
舊截圖的編號會過期（只能基於最新畫面行動），避免拿舊編號點到別的東西。

點擊後比對前後畫面：完全沒變就明說「沒有效果」；同一個點擊在「沒有效果」之後原樣再送一次直接拒絕
（SO-101 的失敗分析閘門：同類失敗必須換策略）。
"""
import struct
import zlib

LOW_W = 256          # 比對用的低解析度截圖寬度
DIFF_THRESHOLD = 40  # 單個通道差多少算「變了」


def png_rgb(data):
    """最小的 PNG 解碼（8 位元 RGB / RGBA，非交錯），只用在小圖上。返回 (w, h, 每像素位元組數, bytes)。"""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("不是 PNG")
    pos, idat, w, h = 8, bytearray(), 0, 0
    ctype = 2
    while pos < len(data):
        n, typ = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        if typ == b"IHDR":
            w, h, depth, ctype, _c, _f, inter = struct.unpack(">IIBBBBB", body)
            if depth != 8 or ctype not in (2, 6) or inter:
                raise ValueError("不支援的 PNG 格式")
        elif typ == b"IDAT":
            idat += body
        elif typ == b"IEND":
            break
        pos += 12 + n
    bpp = 3 if ctype == 2 else 4
    raw = zlib.decompress(bytes(idat))
    stride = w * bpp
    out = bytearray(h * stride)
    prev = bytearray(stride)
    p = 0
    for y in range(h):
        f = raw[p]
        line = bytearray(raw[p + 1:p + 1 + stride])
        p += 1 + stride
        if f == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif f == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif f == 3:
            for i in range(stride):
                line[i] = (line[i] + ((line[i - bpp] if i >= bpp else 0) + prev[i]) // 2) & 0xFF
        elif f == 4:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                b, c = prev[i], (prev[i - bpp] if i >= bpp else 0)
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 0xFF
        out[y * stride:(y + 1) * stride] = line
        prev = line
    return w, h, bpp, bytes(out)


def change_regions(a, b, w, h, bpp, threshold=DIFF_THRESHOLD, min_px=2, max_regions=24):
    """兩張同尺寸低解析度圖的變化區域：[(x0, y0, x1, y1, 變化像素數)]（低解析度像素座標，含端點）。
    相鄰 2 像素以內的變化點算同一塊（一個圓點、一個高亮框各成一塊）。"""
    n = w * h
    changed = bytearray(n)
    for i in range(n):
        k = i * bpp
        if (abs(a[k] - b[k]) > threshold or abs(a[k + 1] - b[k + 1]) > threshold
                or abs(a[k + 2] - b[k + 2]) > threshold):
            changed[i] = 1
    seen = bytearray(n)
    out = []
    for i in range(n):
        if not changed[i] or seen[i]:
            continue
        stack, seen[i] = [i], 1
        x0 = x1 = i % w
        y0 = y1 = i // w
        cnt = 0
        while stack:
            j = stack.pop()
            cnt += 1
            x, y = j % w, j // w
            x0, x1, y0, y1 = min(x0, x), max(x1, x), min(y0, y), max(y1, y)
            for dy in (-2, -1, 0, 1, 2):
                yy = y + dy
                if yy < 0 or yy >= h:
                    continue
                for dx in (-2, -1, 0, 1, 2):
                    xx = x + dx
                    if 0 <= xx < w:
                        q = yy * w + xx
                        if changed[q] and not seen[q]:
                            seen[q] = 1
                            stack.append(q)
        if cnt >= min_px:
            out.append((x0, y0, x1, y1, cnt))
    out = _merge_runs(out)
    out.sort(key=lambda r: -r[4])
    return out[:max_regions]


def _merge_runs(regions, gap=4):
    """同一行、左右間隔 gap 像素以內、高度相近的碎塊併成一塊：一行文字的字和字之間有空隙，不併的話
    單個字會被當成圓點。可走位置的圓點彼此隔得遠（象棋約 12 像素），不會被併掉。"""
    rs = list(regions)
    merged = True
    while merged:
        merged = False
        for i in range(len(rs)):
            for j in range(i + 1, len(rs)):
                a, b = rs[i], rs[j]
                ha, hb = a[3] - a[1] + 1, b[3] - b[1] + 1
                overlap = min(a[3], b[3]) - max(a[1], b[1]) + 1
                hgap = max(a[0], b[0]) - min(a[2], b[2]) - 1
                if overlap >= 0.5 * min(ha, hb) and max(ha, hb) <= 1.6 * min(ha, hb) and hgap <= gap:
                    rs[i] = (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]), a[4] + b[4])
                    del rs[j]
                    merged = True
                    break
            if merged:
                break
    return rs


def region_shape(x0, y0, x1, y1, cnt, w, h):
    """變化區域的形狀：dot 小而方、填得滿（可走位置的圓點、小圖示）；text 扁長條（狀態文字、棋譜、列表新增一行）；
    area 其他（高亮框、彈窗、大片重繪）。座標是低解析度像素（含端點）。"""
    bw, bh = (x1 - x0 + 1) / w * 1000, (y1 - y0 + 1) / h * 1000
    fill = cnt / max(1, (x1 - x0 + 1) * (y1 - y0 + 1))
    if max(bw, bh) <= 45 and 0.5 <= bw / max(bh, 1e-6) <= 2 and fill >= 0.45:
        return "dot"
    if bw >= 2.5 * bh:
        return "text"
    return "area"


SHAPE_NAME = {"dot": "圓點", "text": "文字", "area": "區域"}


class Board:
    """一個會話在一個操作面（某個桌面視窗 / 自己的瀏覽器分頁）上的觀測狀態。"""

    def __init__(self):
        self.next_id = 1
        self.marks = {}        # 目前有效的標記：id -> {"id", "kind", "label", "x", "y", "box"}（0–1000 座標）
        self.low = None        # 上一次觀測的低解析度圖 (w, h, bpp, bytes)
        self.last_click = None  # 上一次點擊位置（0–1000），畫在下一張截圖上
        self.last_image = None
        self.prev_click = None  # 上一張截圖對應的那次點擊位置（兩步點擊時排除選中框）
        self.last_sig = None    # 最新一次觀測時的畫面指紋（wait 從這裏開始比，不會漏掉觀測之後的變化）  # 最新一張帶標記的截圖（按描述點擊時給定位模組看）
        self.fail_sig = None   # 上一個「沒有效果」的操作簽名
        self.changed = None    # 上一次觀測和再上一次比，畫面有沒有變

    def reset(self):
        self.__init__()

    def observe(self, elements, low):
        """elements：[{"label", "kind", "box": (x0, y0, x1, y1)}]（0–1000）；low：低解析度圖。返回新的標記列表。"""
        regions = []
        if self.low and low and self.low[:3] == low[:3]:
            w, h, bpp = low[:3]
            regions = change_regions(self.low[3], low[3], w, h, bpp)
            self.changed = bool(regions)
        else:
            self.changed = None
        if self.changed:
            self.fail_sig = None   # 畫面有變化：閘門解除（例如等對手走完以後可以再點同一個地方）
        self.low = low
        marks = []
        for e in elements:
            x0, y0, x1, y1 = e["box"]
            marks.append({"id": self.next_id, "kind": e.get("kind", "元素"), "label": e.get("label", ""),
                          "x": round((x0 + x1) / 2, 1), "y": round((y0 + y1) / 2, 1), "box": (x0, y0, x1, y1)})
            self.next_id += 1
        if regions:
            w, h = low[0], low[1]
            for x0, y0, x1, y1, cnt in regions:
                box = (x0 / w * 1000, y0 / h * 1000, (x1 + 1) / w * 1000, (y1 + 1) / h * 1000)
                # 和某個元素幾乎重疊的變化（按鈕自己變色）不重複編號
                if any(abs(m["x"] - (box[0] + box[2]) / 2) < 8 and abs(m["y"] - (box[1] + box[3]) / 2) < 8 for m in marks):
                    continue
                marks.append({"id": self.next_id, "kind": "變化", "label": "", "x": round((box[0] + box[2]) / 2, 1),
                              "y": round((box[1] + box[3]) / 2, 1), "box": box,
                              "shape": region_shape(x0, y0, x1, y1, cnt, w, h)})
                self.next_id += 1
        self.marks = {m["id"]: m for m in marks}
        return marks

    def mark(self, mid):
        try:
            mid = int(mid)
        except (TypeError, ValueError):
            raise ValueError(f"標記編號要是整數：{mid}")
        m = self.marks.get(mid)
        if not m:
            lo = min(self.marks) if self.marks else None
            raise ValueError(f"標記 #{mid} 不在最新截圖上（已過期或不存在）"
                             + (f"；目前的標記是 #{lo}–#{max(self.marks)}" if lo else "；先截圖看最新畫面"))
        return m

    @staticmethod
    def signature(action, pts=(), extra=""):
        return (action, tuple((round(x / 15), round(y / 15)) for x, y in pts), extra)

    def gate(self, sig):
        if self.fail_sig and sig == self.fail_sig:
            raise ValueError("上一次完全相同的操作沒有讓畫面發生任何變化，不准原樣重試（同類失敗必須換策略）。"
                             "換一個標記 / 位置，或者先想清楚為什麼沒效果（程式還在忙就用 wait 等畫面變化）")

    def after_action(self, sig):
        """操作後的觀測已經做完（observe 之後調用）：沒變化就記下簽名，供閘門使用。"""
        self.fail_sig = sig if self.changed is False else None

    def describe(self, marks, limit=60):
        lines = []
        for m in marks[:limit]:
            lab = f"「{m['label'][:30]}」" if m["label"] else ""
            kind = m["kind"] + (f"·{SHAPE_NAME[m['shape']]}" if m.get("shape") else "")
            lines.append(f"#{m['id']} {kind}{lab} @({m['x']:.0f},{m['y']:.0f})")
        more = f"\n……還有 {len(marks) - limit} 個" if len(marks) > limit else ""
        return "\n".join(lines) + more

    def change_note(self):
        if self.changed is None:
            return ""
        news = [m for m in self.marks.values() if m["kind"] == "變化"]
        if not self.changed:
            return "⚠ 和上一張截圖比，畫面完全沒有變化：這次操作沒有效果（沒點中 / 程式沒反應 / 還在忙）。"
        dots = [m for m in news if m.get("shape") == "dot"]
        return (f"畫面有 {len(news)} 處變化" + (f"（變化標記 {'、'.join('#' + str(m['id']) for m in news[:12])}）" if news else "")
                + (f"，其中圓點 {'、'.join('#' + str(m['id']) for m in dots[:20])}" if dots else "") + "。")

    def drop_candidates(self, exclude_near=None):
        """兩步點擊的第二下候選：新出現的變化裏，有圓點就只要圓點（可走位置），否則排除文字變化（狀態列、棋譜）。"""
        cands = [m for m in self.marks.values() if m["kind"] == "變化"
                 and not (exclude_near and abs(m["x"] - exclude_near[0]) < 15 and abs(m["y"] - exclude_near[1]) < 15)]
        dots = [m for m in cands if m.get("shape") == "dot"]
        if dots:
            return dots
        return [m for m in cands if m.get("shape") != "text"] or cands
