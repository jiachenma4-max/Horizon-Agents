"""參謀引擎：給每個候選走法算一個「往後看 N 步」的局面分，標在走法清單上給 Qwen 參考。

- 搜索：negamax + alpha-beta，吃子優先排序，葉子上把吃子走完（靜態搜索，避免停在「剛被吃、還沒吃回」）；評估：子力 + 過河兵 + 傌炮居中（和測試台引擎同一套，獨立實現，
  不讀測試台的程式碼）。分數單位是「分」，一個兵 = 100，正數對紅方有利。
- depth = 紅方走完以後再往後看幾個半回合：depth 2 = 對手回應 + 你再走一步；depth 3 再多看對手一步。
- 只是參謀：它只看子力和簡單位置，不懂長遠計劃；拿主意的仍然是 Qwen（結合 ⚔ / 🎣 / 經驗）。
"""
from .rules import apply, legal_moves, pseudo_moves

VAL = {"K": 10000, "R": 900, "C": 450, "N": 400, "B": 200, "A": 200, "P": 100}
MATE = 50000
QDEPTH = 4          # 葉子上最多再連續吃幾手


def evaluate(b, sd):
    """sd 方視角的靜態分。"""
    v = 0
    for r in range(10):
        row = b[r]
        for c in range(9):
            p = row[c]
            if not p:
                continue
            t = p.upper()
            red = p.isupper()
            x = VAL[t]
            if t == "P" and (r <= 4 if red else r >= 5):
                x += 100 - abs(4 - c) * 10
            elif t in ("N", "C"):
                x += (4 - abs(4 - c)) * 5
            v += x if red else -x
    return v if sd == "r" else -v


def _order(b, ms):
    return sorted(ms, key=lambda m: VAL[b[m[2]][m[3]].upper()] if b[m[2]][m[3]] else 0, reverse=True)


def quiesce(b, sd, alpha, beta, qdepth=QDEPTH):
    """葉子上只把吃子走完（站着不動也算一個選擇），免得「對手剛吃完、你還沒吃回」就停下來評分。"""
    stand = evaluate(b, sd)
    if stand >= beta or qdepth == 0:
        return max(alpha, stand) if stand < beta else stand
    alpha = max(alpha, stand)
    other = "b" if sd == "r" else "r"
    caps = [m for m in pseudo_moves(b, sd) if b[m[2]][m[3]]]     # 不查合法性（快）；能吃到將帥就是贏
    for m in _order(b, caps):
        if b[m[2]][m[3]].upper() == "K":
            return MATE
        v = -quiesce(apply(b, m), other, -beta, -alpha, qdepth - 1)
        if v > alpha:
            alpha = v
            if alpha >= beta:
                break
    return alpha


def negamax(b, sd, depth, alpha, beta):
    if depth == 0:
        return quiesce(b, sd, alpha, beta)
    ms = legal_moves(b, sd)
    if not ms:
        return -MATE - depth            # 沒有合法走法 = 輸（越早被將死分越低）
    other = "b" if sd == "r" else "r"
    for m in _order(b, ms):
        v = -negamax(apply(b, m), other, depth - 1, -beta, -alpha)
        if v > alpha:
            alpha = v
            if alpha >= beta:
                break
    return alpha


def score_move(args):
    """（可在子進程裏跑）紅方走 m 以後，往後看 depth 個半回合的分數（紅方視角）。"""
    b, m, depth = args
    after = apply(b, m)
    return m, -negamax(after, "b", depth, -10 ** 9, 10 ** 9)


def move_scores(b, moves=None, depth=2, pool=None):
    """{走法: 分數}；有進程池就並行（每個候選走法各算各的，分數是精確值，不是 alpha-beta 的界）。"""
    ms = list(moves or legal_moves(b, "r"))
    items = [(b, m, depth) for m in ms]
    res = pool.map(score_move, items, chunksize=1) if pool else map(score_move, items)
    return dict(res)


def note(v, best):
    if v >= MATE - 100:
        return "引擎：能將死"
    if v <= -MATE + 100:
        return "引擎：會被將死"
    s = f"引擎 {v / 100:+.1f}"
    return s + "（引擎最佳）" if v >= best else s
