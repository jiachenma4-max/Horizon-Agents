"""L3：常駐記憶體的象棋經驗索引（RAG），對應 Horizon 的四層記憶：

    L1 上下文        模型這一步看到的：文字棋盤 + 帶提示的走法清單（提示就是從 L3 檢索出來的）
    L2 本局記憶      正在下的這一局（coach.Recorder）：走過的步、每步得失、本局丟過的子。結果未定，還不算經驗；
                     一局結束、逐步打完分後才「畢業」進 L3
    L3 記憶體索引    本檔：從 L4 載入的精煉經驗和對手畫像，毫秒級檢索；按記憶體上限（預設 64 MB，可設 10–100 MB）裁剪
    L4 SSD 原始資料  data/xiangqi_memory.db：每一局、每一步、對手怎麼回應、得失、教訓、對手的每個反應；
                     模型要細節時用 xiangqi 工具的 history / experience（function calling）去讀，不常駐記憶體

三種檢索：
- exact：局面完全相同 → 每一步的累計結果（開局庫、熟練走法、勝著）。
- similar：局面不同但「局部很像」→ 同類走法的結果。特徵是走的那顆子起點、終點周圍 5×5 的子、終點被哪些黑子攻擊、
  有哪些紅子保護、終點相對黑將的位置、是否將軍，壓成一個位元集合，用 Jaccard 相似度比。中後盤局面幾乎不重複，靠這個才用得上。
- 對手畫像：每個對手面對白給的子、誘餌、將殺威脅時的反應比例。

新經驗在寫入 L4 的同時增量加進 L3；程序重啟時從 L4 重建（特徵存在 L4 裏；特徵版本不同就從局面重算）。
"""
import sys
import threading

from .rules import apply, code, in_check, king, pseudo_moves

FEATURE_VERSION = 2
PIECES = "KABNRCPkabnrcp"
PIDX = {p: i for i, p in enumerate(PIECES)}
TYPES = "KABNRCP"


def features(b, m):
    """局部特徵（位元集合，Python int）和分桶鍵（同兵種、同是否吃子才互相比較）。"""
    r1, c1, r2, c2 = m
    p = b[r1][c1]
    cap = b[r2][c2]
    nb = apply(b, m)
    bits = 0
    for region, (rr, cc) in enumerate(((r1, c1), (r2, c2))):
        board = b if region == 0 else nb
        for dr in range(-2, 3):
            for dc in range(-2, 3):
                r, c = rr + dr, cc + dc
                if 0 <= r < 10 and 0 <= c < 9 and board[r][c] and (dr or dc):
                    bits |= 1 << (region * 25 * 14 + ((dr + 2) * 5 + (dc + 2)) * 14 + PIDX[board[r][c]])
    base = 2 * 25 * 14
    # 終點被哪些黑子攻擊、有哪些紅子保護（把終點當成黑子，看紅方能不能吃回來）
    for om in pseudo_moves(nb, "b"):
        if (om[2], om[3]) == (r2, c2):
            bits |= 1 << (base + TYPES.index(nb[om[0]][om[1]].upper()))
    probe = [row[:] for row in nb]
    probe[r2][c2] = "p"
    for rm in pseudo_moves(probe, "r"):
        if (rm[2], rm[3]) == (r2, c2):
            bits |= 1 << (base + 7 + TYPES.index(probe[rm[0]][rm[1]]))
    d = 0 if r2 < r1 else 1 if r2 > r1 else 2          # 方向：進 / 退 / 平
    bits |= 1 << (base + 14 + d)
    k = king(nb, "b")                                   # 終點相對黑將的位置（攻殺的形狀）
    if k:
        dr, dc = max(-4, min(4, r2 - k[0])), max(-4, min(4, c2 - k[1]))
        bits |= 1 << (base + 17 + (dr + 4) * 9 + (dc + 4))
    if in_check(nb, "b"):
        bits |= 1 << (base + 17 + 81)
    bucket = p.upper() + (cap.upper() if cap else "-")
    return bits, bucket


def jaccard(a, b):
    u = (a | b).bit_count()
    return (a & b).bit_count() / u if u else 0.0


class ExperienceIndex:
    REC = 200   # 每條記錄在記憶體裏約佔多少位元組（list + 大整數 + 字串引用），用來按上限裁剪

    def __init__(self, budget_mb=64):
        self.budget = int(budget_mb * 1024 * 1024)
        self.lock = threading.Lock()
        # key -> {move: [n, scored, q_sum, blunders, swing_sum, lesson, mating, sacrifice]}
        self.exact = {}
        self.buckets = {}        # bucket -> [記錄]；記錄 = [game_id, feat, swing, q 或 None, lesson, tag]
        self.by_game = {}        # game_id -> {ply: (key, move, 記錄)}，對局結束時補上逐步分數
        self.opp = {}            # opponent -> {kind: [機會數, 發生數]}
        self.n = 0
        self.dropped = 0

    # ---------- 載入、寫入 ----------
    def load(self, memory, blunder):
        from .coach import board_from_key, move_from_code   # 避免循環引用
        rows = memory._x("SELECT s.game_id, s.ply, s.key, s.move, s.swing, s.lesson, s.feat, s.bucket, s.fv, s.q, s.tag, "
                         "g.ended FROM steps s JOIN games g ON g.id=s.game_id ORDER BY s.id").fetchall()
        for gid, ply, key, mv, swing, lesson, feat, bucket, fv, q, tag, ended in rows:
            if fv != FEATURE_VERSION:
                f, bucket = features(board_from_key(key), move_from_code(mv))
            else:
                f = int(feat, 16) if feat else None
            self._add(gid, ply, key, mv, swing, lesson, f, bucket, blunder)
            if ended and q is not None:
                self._score(gid, ply, q, tag)
        for opponent, kind, n, hits in memory._x("SELECT opponent, kind, COUNT(*), SUM(hit) FROM opp_events "
                                                 "GROUP BY opponent, kind").fetchall():
            self.opp.setdefault(opponent, {})[kind] = [n, hits or 0]
        self._trim()
        return len(rows)

    def add(self, game_id, ply, key, move, swing, lesson, feat, bucket, blunder):
        with self.lock:
            self._add(game_id, ply, key, move, swing, lesson, feat, bucket, blunder)
            self._trim()

    def _add(self, gid, ply, key, mv, swing, lesson, feat, bucket, blunder):
        st = self.exact.setdefault(key, {}).setdefault(mv, [0, 0, 0.0, 0, 0.0, "", 0, 0])
        st[0] += 1
        st[4] += swing or 0
        if swing is not None and swing <= blunder:
            st[3] += 1
            st[5] = lesson or st[5]
        rec = None
        if feat is not None:
            rec = [gid, feat, swing or 0, None, lesson or "", None]
            self.buckets.setdefault(bucket, []).append(rec)
            self.n += 1
        self.by_game.setdefault(gid, {})[ply] = (key, mv, rec)

    def _score(self, gid, ply, q, tag):
        key, mv, rec = self.by_game.get(gid, {}).pop(ply, (None, None, None))
        st = self.exact.get(key, {}).get(mv)
        if st:
            st[1] += 1
            st[2] += q
            st[6] += tag == "mating"
            st[7] += tag == "sacrifice"
        if rec is not None:
            rec[3], rec[5] = q, tag

    def finish(self, game_id, scores):
        """對局結束：scores = {ply: (trend, q, tag)}，這一局每一步補上逐步分數。"""
        with self.lock:
            for ply, (_trend, q, tag) in scores.items():
                self._score(game_id, ply, q, tag)
            self.by_game.pop(game_id, None)

    def opp_add(self, opponent, kind, hit):
        with self.lock:
            s = self.opp.setdefault(opponent, {}).setdefault(kind, [0, 0])
            s[0] += 1
            s[1] += int(bool(hit))

    def _trim(self):
        """超過記憶體上限：先丟最舊的 similar 記錄（exact 累計表很小，保留）。"""
        while self.n * self.REC > self.budget:
            biggest = max(self.buckets.values(), key=len)
            biggest.pop(0)
            self.n -= 1
            self.dropped += 1

    # ---------- 檢索 ----------
    def exact_stats(self, key):
        out = {}
        for mv, (n, scored, qsum, bl, swsum, lesson, mating, sac) in self.exact.get(key, {}).items():
            out[mv] = {"n": n, "scored": scored, "score": (qsum / scored) if scored else None, "blunders": bl,
                       "swing": swsum / n if n else 0, "lesson": lesson, "mating": mating, "sacrifice": sac}
        return out

    def similar(self, feat, bucket, blunder, k=12, min_sim=0.55):
        """相似走法的結果：{n, blunders, scored, score, mating, sim, lesson}；不夠相似返回 None。"""
        recs = self.buckets.get(bucket)
        if not recs:
            return None
        scored = []
        for rec in recs:
            s = jaccard(feat, rec[1])
            if s >= min_sim:
                scored.append((s, rec))
        if len(scored) < 3:
            return None
        scored.sort(key=lambda x: -x[0])
        top = [r for _, r in scored[:k]]
        sc = [r[3] for r in top if r[3] is not None]
        bl = [r for r in top if r[2] <= blunder]
        return {"n": len(top), "blunders": len(bl), "scored": len(sc), "score": sum(sc) / len(sc) if sc else None,
                "mating": sum(1 for r in top if r[5] in ("mating", "sacrifice")),
                "sim": sum(s for s, _ in scored[:k]) / len(top), "lesson": bl[0][4] if bl else ""}

    def opp_rate(self, opponent, kind):
        """(發生數, 機會數)。"""
        n, hits = self.opp.get(opponent, {}).get(kind, [0, 0])
        return hits, n

    def opp_profile(self, opponent):
        """給模型看的對手畫像（機會少於 3 次的項目不寫，免得以偏概全）。"""
        o = self.opp.get(opponent)
        if not o:
            return ""
        parts = []
        n, k = o.get("capture", [0, 0])
        if n >= 3:
            parts.append(f"有白給的子時 {n} 次裏吃了 {k} 次")
        n, k = o.get("poison", [0, 0])
        if n >= 3:
            parts.append(f"吃完會被將死的誘餌 {n} 次裏吃了 {k} 次")
        n, k = o.get("mate_threat", [0, 0])
        if n >= 3:
            parts.append(f"你有一步將殺威脅時 {n} 次裏漏防 {k} 次")
        return f"對手畫像（L3，{opponent}）：" + "；".join(parts) + "。\n" if parts else ""

    def usage(self):
        """(估計佔用位元組, 記錄數, 局面數, 已裁掉的記錄數)。"""
        approx = self.n * self.REC + sum(sys.getsizeof(v) + 140 * len(v) for v in self.exact.values())
        return approx, self.n, len(self.exact), self.dropped
