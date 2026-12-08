"""從截圖認棋盤：開局時校準（棋盤原點、格距、每種棋子的字形樣本），之後每個交叉點看底色、陣營顏色和字形。
純標準庫，不用 numpy。"""
from .rules import LIMIT, NAME, OPENING, side


# ======================= 看棋盤 =======================
def _face(r, g, bl):
    return r >= 245 and g >= 236 and bl >= 208          # 棋子底色（米白）


def _red_ink(r, g, bl):
    return r > 150 and g < 110 and bl < 110 and not (bl > 130)


def _black_ink(r, g, bl):
    return r < 100 and g < 100 and bl < 100


class Image:
    def __init__(self, w, h, data):
        self.w, self.h, self.d = w, h, data

    def px(self, x, y):
        i = (y * self.w + x) * 4
        d = self.d
        return d[i + 2], d[i + 1], d[i]                 # BGRA → RGB


def find_discs(img):
    """找出所有棋子圓盤的中心（棋子底色的連通塊，按中心距離合併）。返回 [(x, y, 半徑)]。"""
    w, h, d = img.w, img.h, img.d
    mask = bytearray(w * h)
    for y in range(h):
        row = y * w
        for x in range(w):
            i = (row + x) * 4
            if d[i + 2] >= 245 and d[i + 1] >= 236 and d[i] >= 208:
                mask[row + x] = 1
    blobs = []
    for i in range(w * h):
        if not mask[i]:
            continue
        mask[i] = 0
        stack, xs, ys = [i], [], []
        while stack:
            j = stack.pop()
            x, y = j % w, j // w
            xs.append(x)
            ys.append(y)
            for q in (j - 1, j + 1, j - w, j + w):
                if 0 <= q < w * h and mask[q] and abs(q % w - x) <= 1:
                    mask[q] = 0
                    stack.append(q)
        if len(xs) >= 40:
            blobs.append((min(xs), min(ys), max(xs), max(ys), len(xs)))
    # 一顆棋子的外圈和內圈之間、內圈裏面是兩塊底色，中心幾乎重合：合併
    discs = []
    for x0, y0, x1, y1, n in sorted(blobs, key=lambda b: -(b[2] - b[0])):
        cx, cy, rad = (x0 + x1) / 2, (y0 + y1) / 2, max(x1 - x0, y1 - y0) / 2
        if not 0.75 <= (x1 - x0 + 1) / (y1 - y0 + 1) <= 1.33 or rad < 8:
            continue
        if any(abs(cx - d_[0]) < d_[2] * 0.6 and abs(cy - d_[1]) < d_[2] * 0.6 for d_ in discs):
            continue
        discs.append((cx, cy, rad))
    return discs


def _cluster(vals, tol):
    vals = sorted(vals)
    groups = [[vals[0]]]
    for v in vals[1:]:
        if v - groups[-1][-1] <= tol:
            groups[-1].append(v)
        else:
            groups.append([v])
    return [sum(g) / len(g) for g in groups]


def calibrate_geometry(img):
    """開局局面：32 顆子的中心 → 棋盤原點和格距。"""
    discs = find_discs(img)
    if len(discs) < 32:
        raise ValueError(f"只找到 {len(discs)} 顆棋子，校準要在開局局面（32 顆子都在）時做")
    rad = sorted(d[2] for d in discs)[len(discs) // 2]
    discs = [d for d in discs if 0.7 * rad <= d[2] <= 1.3 * rad]
    ys = _cluster([d[1] for d in discs], rad * 0.5)
    xs = _cluster([d[0] for d in discs], rad * 0.5)
    if len(ys) != 6 or len(xs) != 9:
        raise ValueError(f"棋子排成 {len(ys)} 行 {len(xs)} 列，不像開局局面（應該是 6 行 9 列）")
    x0, y0 = xs[0], ys[0]
    sx, sy = (xs[-1] - xs[0]) / 8, (ys[-1] - ys[0]) / 9
    rows_expected = [0, 2, 3, 6, 7, 9]
    for yy, r in zip(ys, rows_expected):
        if abs(yy - (y0 + r * sy)) > 0.2 * sy:
            raise ValueError("棋子行的位置對不上開局局面")
    return {"x0": x0, "y0": y0, "sx": sx, "sy": sy, "rad": rad}


def _square_stats(img, geo, r, c):
    cx, cy = geo["x0"] + c * geo["sx"], geo["y0"] + r * geo["sy"]
    s = min(geo["sx"], geo["sy"])
    face = n_in = red = black = 0
    feat = [0] * 64
    cnt = [0] * 64
    gr = 0.30 * s       # 字形範圍
    pr = 0.40 * s       # 陣營判斷範圍（含內圈的顏色）
    step = max(1, int(s / 40))
    ir = int(pr)
    for dy in range(-ir, ir + 1, step):
        y = int(cy + dy)
        if not 0 <= y < img.h:
            continue
        for dx in range(-ir, ir + 1, step):
            x = int(cx + dx)
            if not 0 <= x < img.w or dx * dx + dy * dy > pr * pr:
                continue
            R, G, B = img.px(x, y)
            ri, bi = _red_ink(R, G, B), _black_ink(R, G, B)
            red += ri
            black += bi
            if abs(dx) < gr and abs(dy) < gr:
                n_in += 1
                face += _face(R, G, B)
                k = int((dy + gr) / (2 * gr) * 8) * 8 + int((dx + gr) / (2 * gr) * 8)
                cnt[k] += 1
                feat[k] += ri or bi
    feat = [f / n if n else 0 for f, n in zip(feat, cnt)]
    return {"face": face / max(1, n_in), "red": red, "black": black, "feat": feat}


def read_board(img, calib):
    """返回 (棋盤, 問題列表)。"""
    geo, tpl = calib["geo"], calib["templates"]
    b = [[""] * 9 for _ in range(10)]
    for r in range(10):
        for c in range(9):
            st = _square_stats(img, geo, r, c)
            if st["face"] < 0.25:
                continue
            sd = "r" if st["red"] >= st["black"] else "b"
            best, bd = None, 1e9
            for p, f in tpl.items():
                if side(p) != sd:
                    continue
                dist = sum(abs(a - b_) for a, b_ in zip(st["feat"], f))
                if dist < bd:
                    best, bd = p, dist
            b[r][c] = best
    problems = []
    for sd in "rb":
        for t, lim in LIMIT.items():
            p = t if sd == "r" else t.lower()
            n = sum(row.count(p) for row in b)
            if (t == "K" and n != 1) or n > lim:
                problems.append(f"認出 {n} 個「{NAME[p]}」")
    return b, problems


def make_calibration(img):
    geo = calibrate_geometry(img)
    templates = {}
    for r, row in enumerate(OPENING):
        for c, p in enumerate(row):
            if p != "." and p not in templates:
                templates[p] = _square_stats(img, geo, r, c)["feat"]
    calib = {"geo": geo, "templates": templates, "size": [img.w, img.h]}
    b, problems = read_board(img, calib)
    if problems or ["".join(p or "." for p in row) for row in b] != OPENING:
        raise ValueError("校準後重新認子和開局局面對不上：" + ("、".join(problems) or "有棋子認錯"))
    return calib
