"""全盤評估模型：從積纍的對局裏學「整個局面最後贏的機率」，補上經驗庫只看局部、只看短期的不足。

經驗庫（coach / l3index）記住的是：完全相同的局面、走的那顆子周圍 5×5、之後 3 回合的走勢——都是局部、短期的。
這裏學的是全盤：每個位置上有什麼子、雙方子力、機動性、將帥周圍的攻防、過河的子有多少、哪些子正對着對方的將……
這些量一起決定勝負的方式由數據決定，不靠人寫規則（早期象棋、國際象棋程式學評估函數就是這個思路）。

- 模型：邏輯迴歸（純標準庫，稀疏特徵，L2 正則），幾百個權重，存成 JSON 幾十 KB：
  檔案在 SSD（L4，data/xiangqi_eval.json），用的時候整個載入記憶體（L3）。
- 訓練數據：L4 經驗庫裏每一局、紅方每一步「走完以後」的局面。
  標籤優先用本地引擎往深算 4 層的分數（每一步各自的分，噪聲小）；也可以用這一局的結果
  （贏 1、輸 0、沒下完按子力折算——同一局的好棋壞棋拿同一個分，230 局時還學不出子力以外的東西）。
  離結束越近的局面權重越高。
- 驗證：按局切分（20% 的局不參加訓練），一律對真實對局結果算準確率和對數損失，並和「只看子力」的基準模型比較，
  證明學到的不只是子力；比不過就不啟用。
"""
import json
import math
import random
import time

from .rules import apply, in_check, king, legal_moves, pseudo_moves

TYPES = "KABNRCP"
VALUE = {"K": 0, "R": 9, "C": 4.5, "N": 4, "B": 2, "A": 2, "P": 1}


def _sq(r, c, red):
    """按陣營換成「自己的視角」並左右對摺：同一兵種在對稱位置共用權重（數據不多時避免過擬合）。"""
    rr = r if red else 9 - r          # 0 = 對方底線那一側
    return rr * 5 + min(c, 8 - c)


def features(b):
    """局面（輪到黑方走，即紅方剛走完）→ 稀疏特徵 {名稱: 值}。值都縮放到 0–1 左右。"""
    f = {"bias": 1.0}
    mat = {"r": 0.0, "b": 0.0}
    crossed = {"r": 0, "b": 0}
    for r in range(10):
        for c in range(9):
            p = b[r][c]
            if not p:
                continue
            red = p.isupper()
            sd = "r" if red else "b"
            t = p.upper()
            f[f"ps_{'R' if red else 'B'}{t}{_sq(r, c, red)}"] = 1.0       # 兵種 × 位置
            mat[sd] += VALUE[t]
            if (red and r <= 4) or (not red and r >= 5):
                crossed[sd] += t in "RNCP"
    f["mat_diff"] = (mat["r"] - mat["b"]) / 20
    for t in TYPES[1:]:                                                    # 各兵種數量差
        n = sum(row.count(t) for row in b) - sum(row.count(t.lower()) for row in b)
        if n:
            f[f"cnt_{t}"] = n / 2
    f["crossed_r"], f["crossed_b"] = crossed["r"] / 5, crossed["b"] / 5
    pr, pb = pseudo_moves(b, "r"), pseudo_moves(b, "b")
    f["mob_r"], f["mob_b"] = len(pr) / 50, len(pb) / 50
    # 將帥周圍：九宮裏被對方攻擊的格子數、自己的士象數
    for sd, moves, own in (("r", pb, "AB"), ("b", pr, "ab")):
        k = king(b, sd)
        if not k:
            continue
        zone = {(k[0] + dr, k[1] + dc) for dr in (-1, 0, 1) for dc in (-1, 0, 1)}
        att = sum(1 for m in moves if (m[2], m[3]) in zone)
        f[f"katt_{sd}"] = att / 10
        f[f"kdef_{sd}"] = sum(row.count(x) for row in b for x in own) / 4
        f[f"kfile_{sd}"] = sum(1 for r in range(10) if b[r][k[1]] and b[r][k[1]].upper() in "RC"
                               and (b[r][k[1]].isupper() != (sd == "r"))) / 2   # 對方俥炮正對着將帥所在的線
    # 能吃的子（雙方各自下一步能吃到的最大價值）
    f["cap_b"] = max((VALUE[b[m[2]][m[3]].upper()] for m in pb if b[m[2]][m[3]]), default=0) / 9
    f["cap_r"] = max((VALUE[b[m[2]][m[3]].upper()] for m in pr if b[m[2]][m[3]]), default=0) / 9
    if in_check(b, "b"):
        f["check_b"] = 1.0
    if in_check(b, "r"):
        f["check_r"] = 1.0
    return f


LABEL_SCALE = 600          # 搜索分 → 勝率：差一個車（900 分）≈ 82%


def sigmoid(x):
    return 1 / (1 + math.exp(-max(-30, min(30, x))))


class EvalModel:
    def __init__(self, weights=None, meta=None):
        self.w = weights or {}
        self.meta = meta or {}

    def predict(self, f):
        return sigmoid(sum(self.w.get(k, 0.0) * v for k, v in f.items()))

    def value(self, b_after):
        """紅方走完以後（輪黑方）的局面，紅方贏的機率。"""
        return self.predict(features(b_after))

    def move_values(self, b, moves=None):
        """紅方每一步走完以後的勝率估計 {move: p}。"""
        return {m: self.value(apply(b, m)) for m in (moves or legal_moves(b, "r"))}

    # ---------- 訓練 ----------
    @staticmethod
    def dataset(memories, material_only=False, labels=None, scale=LABEL_SCALE):
        """從一個或多個 L4 經驗庫取樣本：[(game_id, 特徵, 對局結果, 權重, 搜索分)]。
        labels：{"局面鍵|走法": 紅方視角的引擎搜索分}，換成勝率 sigmoid(分/scale)；沒有就是 None。"""
        from .coach import board_from_key, move_from_code
        out = []
        for mem in memories:
            games = {gid: (score, plies) for gid, score, plies in mem._x(
                "SELECT id, score, plies FROM games WHERE ended IS NOT NULL").fetchall()}
            for gid, ply, k, mv in mem._x("SELECT game_id, ply, key, move FROM steps ORDER BY id").fetchall():
                if gid not in games:
                    continue
                score, plies = games[gid]
                after = apply(board_from_key(k), move_from_code(mv))
                f = features(after)
                if material_only:
                    f = {"bias": 1.0, "mat_diff": f["mat_diff"]}
                left = max(1, (plies or 1) - ply)
                weight = 0.3 + 0.7 / math.sqrt(left)          # 離結束越近，越能說明局面好壞
                v = labels.get(f"{k}|{mv}") if labels else None
                q = None if v is None else sigmoid(max(-3000, min(3000, v)) / scale)
                out.append((f"{mem.path}#{gid}", f, score, weight, q))
        return out

    @classmethod
    def fit_best(cls, samples, seeds=(0, 1, 2), grid=((1e-4, 1e-3), (1e-4, 1e-2), (1e-3, 3e-2), (3e-3, 1e-1)),
                 target="result"):
        """選正則強度（l2, 兵種×位置特徵的 l2），再和「只看子力」的基準模型比：
        在沒參加訓練的對局上，對數損失要比基準低才算有用（驗收閘門，學壞了不拿去誤導模型）。
        用同一組隨機切分（seed）比較，再用全部數據訓練最終模型。
        target="search"：用引擎搜索分當訓練目標（每一步都有自己的分，噪聲小），驗收仍然看真實對局結果。"""
        mat = [(s[0], {"bias": 1.0, "mat_diff": s[1]["mat_diff"]}, s[2], s[3]) for s in samples]
        base = [cls.train(mat, seed=s).meta["val_logloss"] for s in seeds]
        base_ll = sum(base) / len(base)
        best = None
        for l2, l2_ps in grid:
            ll = sum(cls.train(samples, l2=l2, l2_ps=l2_ps, seed=s, target=target).meta["val_logloss"]
                     for s in seeds) / len(seeds)
            if best is None or ll < best[0]:
                best = (ll, l2, l2_ps)
        ll, l2, l2_ps = best
        model = cls.train(samples, l2=l2, l2_ps=l2_ps, holdout=0.0, target=target)
        model.meta.update({"l2": l2, "l2_ps": l2_ps, "target": target, "cv_logloss": round(ll, 4), "baseline_logloss": round(base_ll, 4),
                           "useful": ll < base_ll - 0.005})
        return model

    @classmethod
    def train(cls, samples, epochs=12, lr=0.05, l2=1e-4, l2_ps=None, holdout=0.2, seed=0, target="result"):
        games = sorted({s[0] for s in samples})
        rnd = random.Random(seed)
        rnd.shuffle(games)
        n_val = int(len(games) * holdout)
        val_games = set(games[:n_val])
        tr = [s for s in samples if s[0] not in val_games]
        va = [s for s in samples if s[0] in val_games]
        w = {}
        l2_ps = l2 if l2_ps is None else l2_ps
        t0 = time.time()
        for ep in range(epochs):
            rnd.shuffle(tr)
            step = lr / (1 + ep * 0.3)
            for s in tr:
                f, wt = s[1], s[3]
                y = s[4] if target == "search" and len(s) > 4 and s[4] is not None else s[2]
                p = sigmoid(sum(w.get(k, 0.0) * v for k, v in f.items()))
                g = (p - y) * wt
                for k, v in f.items():
                    reg = l2_ps if k.startswith("ps_") else l2
                    w[k] = w.get(k, 0.0) - step * (g * v + reg * w.get(k, 0.0))
        model = cls(w)
        meta = {"trained": time.strftime("%Y-%m-%d %H:%M:%S"), "samples": len(tr), "val_samples": len(va),
                "games": len(games) - n_val, "val_games": n_val, "secs": round(time.time() - t0, 1),
                "weights": len(w)}
        meta.update(model.evaluate(va, "val"))
        meta.update(model.evaluate(tr, "train"))
        model.meta = meta
        return model

    def evaluate(self, samples, prefix):
        if not samples:
            return {}
        ll = acc = n = 0.0
        for s in samples:                      # 一律對真實對局結果評分
            f, y = s[1], s[2]
            p = min(1 - 1e-6, max(1e-6, self.predict(f)))
            ll += -(y * math.log(p) + (1 - y) * math.log(1 - p))
            acc += (p >= 0.5) == (y >= 0.5)
            n += 1
        return {f"{prefix}_logloss": round(ll / n, 4), f"{prefix}_acc": round(acc / n, 3)}

    # ---------- 存取（L4 檔案 → L3 記憶體） ----------
    def save(self, path):
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"meta": self.meta, "weights": self.w}, fh, ensure_ascii=False)

    @classmethod
    def load(cls, path):
        try:
            with open(path, encoding="utf-8") as fh:
                d = json.load(fh)
            return cls(d.get("weights"), d.get("meta"))
        except (OSError, ValueError):
            return None

    def top_weights(self, n=12):
        ws = sorted(((k, v) for k, v in self.w.items() if k != "bias"), key=lambda x: -abs(x[1]))
        return ws[:n]
