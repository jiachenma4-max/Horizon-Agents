"""象棋規則：走法生成、將軍（含將帥對臉）、中文記譜。獨立實現，不讀任何目標程式的狀態。"""

# ======================= 規則 =======================
# b[r][c]：r=0 是上方（黑方）底線，r=9 是下方（紅方）底線；大寫紅、小寫黑；"" 空
# K 帥 A 仕 B 相 N 傌 R 俥 C 炮 P 兵
NAME = {"K": "帥", "A": "仕", "B": "相", "N": "傌", "R": "俥", "C": "炮", "P": "兵",
        "k": "將", "a": "士", "b": "象", "n": "馬", "r": "車", "c": "砲", "p": "卒"}
LIMIT = {"K": 1, "A": 2, "B": 2, "N": 2, "R": 2, "C": 2, "P": 5}
OPENING = ["rnbakabnr", ".........", ".c.....c.", "p.p.p.p.p", ".........",
           ".........", "P.P.P.P.P", ".C.....C.", ".........", "RNBAKABNR"]
CN, AR = "一二三四五六七八九", "123456789"


def side(p):
    return None if not p else ("r" if p.isupper() else "b")


def _in_palace(r, c, sd):
    return 3 <= c <= 5 and (7 <= r <= 9 if sd == "r" else 0 <= r <= 2)


def pseudo_moves(b, sd):
    """不考慮自己被將軍的走法：[(r1, c1, r2, c2)]。"""
    out = []
    for r in range(10):
        for c in range(9):
            p = b[r][c]
            if side(p) != sd:
                continue
            t = p.upper()

            def to(rr, cc):
                if 0 <= rr < 10 and 0 <= cc < 9 and side(b[rr][cc]) != sd:
                    out.append((r, c, rr, cc))

            if t == "K":
                for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    if _in_palace(r + dr, c + dc, sd):
                        to(r + dr, c + dc)
            elif t == "A":
                for dr, dc in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
                    if _in_palace(r + dr, c + dc, sd):
                        to(r + dr, c + dc)
            elif t == "B":   # 相：田字，塞象眼不能走，不能過河
                for dr, dc in ((2, 2), (2, -2), (-2, 2), (-2, -2)):
                    rr, cc = r + dr, c + dc
                    if 0 <= rr < 10 and 0 <= cc < 9 and not b[r + dr // 2][c + dc // 2] and (rr >= 5 if sd == "r" else rr <= 4):
                        to(rr, cc)
            elif t == "N":   # 馬：日字，蹩馬腿不能走
                for dr, dc in ((2, 1), (2, -1), (-2, 1), (-2, -1), (1, 2), (-1, 2), (1, -2), (-1, -2)):
                    lr, lc = (r + dr // 2, c) if abs(dr) == 2 else (r, c + dc // 2)
                    if 0 <= lr < 10 and 0 <= lc < 9 and not b[lr][lc]:
                        to(r + dr, c + dc)
            elif t == "R":
                for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    rr, cc = r + dr, c + dc
                    while 0 <= rr < 10 and 0 <= cc < 9:
                        to(rr, cc)
                        if b[rr][cc]:
                            break
                        rr, cc = rr + dr, cc + dc
            elif t == "C":   # 炮：不吃子時直走，吃子要隔一個炮架
                for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    rr, cc, jumped = r + dr, c + dc, False
                    while 0 <= rr < 10 and 0 <= cc < 9:
                        if not jumped:
                            if b[rr][cc]:
                                jumped = True
                            else:
                                out.append((r, c, rr, cc))
                        elif b[rr][cc]:
                            if side(b[rr][cc]) != sd:
                                out.append((r, c, rr, cc))
                            break
                        rr, cc = rr + dr, cc + dc
            elif t == "P":   # 兵：過河前只能前進，過河後可以左右
                fwd = -1 if sd == "r" else 1
                to(r + fwd, c)
                if (r <= 4) if sd == "r" else (r >= 5):
                    to(r, c - 1)
                    to(r, c + 1)
    return out


def apply(b, m):
    r1, c1, r2, c2 = m
    nb = [list(row) for row in b]
    nb[r2][c2], nb[r1][c1] = nb[r1][c1], ""
    return nb


def king(b, sd):
    k = "K" if sd == "r" else "k"
    return next(((r, c) for r in range(10) for c in range(9) if b[r][c] == k), None)


def in_check(b, sd):
    """sd 的將帥是否被攻擊（包括將帥對臉）。"""
    k = king(b, sd)
    if not k:
        return True
    other = "b" if sd == "r" else "r"
    ok = king(b, other)
    if ok and ok[1] == k[1] and not any(b[r][k[1]] for r in range(min(k[0], ok[0]) + 1, max(k[0], ok[0]))):
        return True
    return any((m[2], m[3]) == k for m in pseudo_moves(b, other))


def legal_moves(b, sd):
    return [m for m in pseudo_moves(b, sd) if not in_check(apply(b, m), sd)]


def zh(b, m):
    """中文記譜：紅方路數用漢字、從紅方右邊數；黑方用數字、從黑方右邊數。同一路兩顆同兵種用前 / 後。"""
    r1, c1, r2, c2 = m
    p = b[r1][c1]
    red, t = p.isupper(), p.upper()

    def file_no(c):
        return CN[8 - c] if red else AR[c]

    same = sorted((r for r in range(10) if b[r][c1] == p), reverse=not red)
    head = NAME[p] + file_no(c1)
    if len(same) > 1:
        words = ["前", "後"] if len(same) == 2 else ["前", "中", "後"] if len(same) == 3 else list("一二三四五")
        head = words[same.index(r1)] + NAME[p]
    fwd = (r1 - r2) if red else (r2 - r1)
    if fwd == 0:
        return head + "平" + file_no(c2)
    n = abs(fwd)
    return head + ("進" if fwd > 0 else "退") + (file_no(c2) if t in "NBA" else (CN[n - 1] if red else AR[n - 1]))


def code(m):
    """座標記法：列 a–i（左到右），行 0–9（紅方底線是 0），例如 h2e2。"""
    return "abcdefghi"[m[1]] + str(9 - m[0]) + "abcdefghi"[m[3]] + str(9 - m[2])


def board_text(b):
    rows = ["　　ａｂｃｄｅｆｇｈｉ"]
    for r in range(10):
        rows.append(f"{9 - r:>2}　" + "".join(NAME[p] if p else "．" for p in b[r]))
    return "\n".join(rows)


def opening_board():
    return [["" if ch == "." else ch for ch in row] for row in OPENING]
