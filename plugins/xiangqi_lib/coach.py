"""經驗積纍（仿 SO-101 的大小腦長期記憶），外加奇兵戰術和對手建模：

- Outcome Verifier：代碼客觀判斷，不信模型自己說。
  即時：每一步記「走之前 → 對手回應 → 紅方能立刻吃回的話算上」的子力得失（swing）；
  逐步：一局結束後，每一步按「之後 3 個紅方回合的子力走勢 + 這段時間內有沒有決出勝負」打分（q，0–1），
        比整局輸贏分攤到每一步準得多；
  奇兵：贏棋前最後 3 步標「勝著」，先丟子、6 步內贏棋的標「棄子攻殺」，都給高分。
- 清單上的證據：
  BASELINE（代碼現算）：吃子、將軍、⚠ 會被白吃、⚠⚠ 走完會被一步將死、化解威脅、
                         ⚔ 連將殺（將軍後不管怎麼應下一步都能將死）、🎣 誘餌（送子，但對方吃了就能將死它）；
  GOOD / BAD（從 L3 檢索）：★ / ✗ 完全相同的局面、≈★ / ≈✗ 相似局面、⚔ 勝著、🎣 棄子攻殺的記錄。
- 對手建模：每一局都統計對手的習慣（白給的子吃不吃、吃了誘餌會不會被將死、有將殺威脅時防不防），
  按對手分開存，給模型看「對手畫像」，誘餌提示旁邊附上這個對手過去吃誘餌的比例。
- 技能固化：同一局面同一步，≥3 局、平均分 ≥0.7、從沒丟過子 → 熟練走法，代碼直接走、不叫醒模型。

記憶分層（和 Horizon 的 L1–L4 對應，詳見 l3index.py）：L1 走法清單 ← L3 記憶體索引檢索；L2 本局（Recorder）；
L4 SSD 上的經驗庫 SQLite（data/xiangqi_memory.db），模型經工具按需讀。
這些記錄將來也可以直接當後訓練數據（好走法 → SFT，同局面一好一壞 → DPO）。
"""
import json
import sqlite3
import threading
import time

from . import l3index as L3
from . import search as SE
from .rules import NAME, apply, code, in_check, legal_moves, pseudo_moves, zh

VALUE = {"K": 0, "R": 9, "C": 4.5, "N": 4, "B": 2, "A": 2, "P": 1}
BLUNDER = -3          # 一步走完、對手回應後淨丟 3 分以上（約一個傌 / 炮）算丟子
SKILL_MIN_GAMES, SKILL_MIN_SCORE = 3, 0.7
WINDOW = 3            # 逐步打分：看之後幾個紅方回合
TERMINAL = 20         # 窗口內贏 / 輸的加減分（超過任何子力）
OPP_KINDS = {"capture": "白給的子", "poison": "吃完會被將死的誘餌", "mate_threat": "我方的一步將殺威脅"}


def value(p, r):
    if not p:
        return 0
    v = VALUE[p.upper()]
    if p == "P" and r <= 4 or p == "p" and r >= 5:
        v = 2     # 過河兵
    return v


def material(b):
    """紅方子力 − 黑方子力。"""
    return sum((value(p, r) if p.isupper() else -value(p, r)) for r, row in enumerate(b) for p in row if p)


def key(b):
    return "".join("".join(p or "." for p in row) for row in b)


def board_from_key(k):
    return [[("" if ch == "." else ch) for ch in k[r * 9:(r + 1) * 9]] for r in range(10)]


def move_from_code(s):
    f = "abcdefghi"
    return 9 - int(s[1]), f.index(s[0]), 9 - int(s[3]), f.index(s[2])


# ======================= 戰術（代碼算，BASELINE） =======================
def hanging(nb):
    """黑方在 nb 上最值錢的一次「白吃」：(淨得分, 被吃的紅子, 黑方那一步)。淨得分扣掉紅方能回吃的部分。"""
    threat, what, best = 0, None, None
    for om in pseudo_moves(nb, "b"):
        cap = nb[om[2]][om[3]]
        if not cap or cap == "K":
            continue
        nb2 = apply(nb, om)
        if in_check(nb2, "b"):
            continue     # 這一吃會讓黑方自己被將，不合法
        recap = any((rm[2], rm[3]) == (om[2], om[3]) for rm in pseudo_moves(nb2, "r"))
        net = value(cap, om[2]) - (value(nb[om[0]][om[1]], om[2]) if recap else 0)
        if net > threat:
            threat, what, best = net, cap, om
    return threat, what, best


def mate_in_one(nb):
    """黑方在 nb 上有沒有一步讓紅方無棋可走（將死或困斃）的走法。
    先只試會將軍的走法；紅方本來就只剩很少走法（≤8）時才連不將軍的走法也試。"""
    quiet = len(legal_moves(nb, "r")) <= 8
    for om in pseudo_moves(nb, "b"):
        nb2 = apply(nb, om)
        if in_check(nb2, "b") or (not in_check(nb2, "r") and not quiet):
            continue
        if not legal_moves(nb2, "r"):
            return True
    return False


def red_mate_in_one(b):
    """紅方在 b 上一步讓黑方無棋可走（將死，或困斃：沒被將軍但也沒有合法走法，象棋規則一樣判負）的走法；沒有返回 None。
    先只試會將軍的走法；黑方本來就只剩很少走法（≤8）時才連不將軍的走法也試（困斃只會出現在這種局面）。"""
    quiet = len(legal_moves(b, "b")) <= 8
    for m in pseudo_moves(b, "r"):
        nb = apply(b, m)
        if in_check(nb, "r"):
            continue
        if not in_check(nb, "b") and not quiet:
            continue
        if not legal_moves(nb, "b"):
            return m
    return None


def forced_mates(b):
    """紅方的連將殺：將軍之後，黑方不管怎麼應，紅方下一步都能將死。返回這樣的第一步的集合。"""
    out = set()
    for m in pseudo_moves(b, "r"):
        nb = apply(b, m)
        if in_check(nb, "r") or not in_check(nb, "b"):
            continue
        replies = legal_moves(nb, "b")
        if replies and all(red_mate_in_one(apply(nb, r)) for r in replies):
            out.add(m)
    return out


def poisoned(nb, om):
    """黑方在 nb 上走 om（吃子）以後，紅方能不能一步將死或連將殺。"""
    nb2 = apply(nb, om)
    return bool(red_mate_in_one(nb2) or forced_mates(nb2))


def safety(b, m):
    """紅方走 m 的即時後果（代碼算，不是模型猜）。"""
    gain = value(b[m[2]][m[3]], m[2])
    nb = apply(b, m)
    check = in_check(nb, "b")
    mate = check and not legal_moves(nb, "b")
    threat, what, om = (0, None, None) if mate else hanging(nb)
    return {"gain": gain, "threat": threat, "threat_piece": what, "check": check, "mate": mate,
            "mated_next": False if mate else mate_in_one(nb),
            "bait": bool(threat > 0 and om and poisoned(nb, om))}


def safety_note(s, base=0, bait_rate=None, forced=False):
    """base：現在（還沒走）已經被白吃的威脅。只標出比現在更糟（⚠）或化解了威脅的走法，免得每一步都標同一個警告。
    bait_rate：這個對手過去吃誘餌的 (次數, 機會數)。"""
    parts = []
    if s.get("mated_next"):
        parts.append("⚠⚠ 走完對手一步就能將死你")
    if s["mate"]:
        parts.append("直接將死")
    elif forced:
        parts.append("⚔ 連將殺：將軍後不管對方怎麼應，下一步都能將死")
    elif s["check"]:
        parts.append("將軍")
    if s["gain"]:
        parts.append(f"吃子 +{s['gain']:g}")
    if s["threat"] > base and s.get("bait") and not s.get("mated_next"):
        r = f"（這個對手過去 {bait_rate[1]} 次機會吃了 {bait_rate[0]} 次）" if bait_rate and bait_rate[1] else ""
        parts.append(f"🎣 誘餌：送{NAME[s['threat_piece']]}（−{s['threat']:g}），對方吃了你就能將死它{r}")
    elif s["threat"] > base:
        parts.append(f"⚠ 走完可能被白吃{NAME[s['threat_piece']]} −{s['threat']:g}")
    elif base > 0 and s["threat"] < base:
        parts.append("化解威脅" if s["threat"] == 0 else f"威脅減到 −{s['threat']:g}")
    if s["gain"] and s["threat"] > 0:
        parts.append(f"淨 {s['gain'] - s['threat']:+g}")
    return " · ".join(parts)


def exchange_swing(before, after_mine, om, after_reply):
    """紅方一步的客觀得失：走之前 → 對手回應 → 紅方能立刻吃回的話算上吃回。
    只看對手回應那一刻會把「炮打馬、俥吃回砲」這種兌子誤判成丟馬。"""
    swing = material(after_reply) - material(before)
    if om and after_mine[om[2]][om[3]]:          # 對手這步吃了子：看紅方能不能在同一格吃回
        sq = (om[2], om[3])
        if any((m[2], m[3]) == sq for m in legal_moves(after_reply, "r")):
            swing += value(after_reply[sq[0]][sq[1]], sq[0])
    return swing


def game_score(result, final_material):
    if result == "win":
        return 1.0
    if result == "loss":
        return 0.0
    return 0.5 + max(-0.4, min(0.4, final_material / 20))


def step_quality(trend):
    return 0.5 + max(-0.5, min(0.5, trend / 20))


# ======================= L4：SSD 上的原始經驗 =======================
class Memory:
    """L4：SSD 上的原始經驗（SQLite）。每一局、每一步、對手的每個反應都在這裏，L3 從這裏重建；模型要細節時經工具讀。"""

    def __init__(self, path):
        self.path = str(path)
        self.lock = threading.Lock()
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS games(
                id INTEGER PRIMARY KEY, model TEXT, mode TEXT, opponent TEXT, started REAL, ended REAL,
                result TEXT, score REAL, plies INTEGER, final_material REAL, moves TEXT, condition TEXT);
            CREATE TABLE IF NOT EXISTS steps(
                id INTEGER PRIMARY KEY, game_id INTEGER, ply INTEGER, key TEXT, move TEXT, zh TEXT, source TEXT,
                options INTEGER, swing REAL, reply TEXT, lesson TEXT, think_s REAL, created REAL,
                feat TEXT, bucket TEXT, fv INTEGER, trend REAL, q REAL, tag TEXT);
            CREATE TABLE IF NOT EXISTS opp_events(
                id INTEGER PRIMARY KEY, game_id INTEGER, ply INTEGER, opponent TEXT, kind TEXT, hit INTEGER, created REAL);
            CREATE INDEX IF NOT EXISTS steps_key ON steps(key);
            CREATE INDEX IF NOT EXISTS steps_game ON steps(game_id);
        """)
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(steps)")}
        for c, t in (("feat", "TEXT"), ("bucket", "TEXT"), ("fv", "INTEGER"), ("trend", "REAL"), ("q", "REAL"), ("tag", "TEXT")):
            if c not in cols:          # 舊版經驗庫補欄位
                self.db.execute(f"ALTER TABLE steps ADD COLUMN {c} {t}")
        self.db.commit()

    def _x(self, sql, args=()):
        with self.lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur

    def _many(self, sql, rows):
        with self.lock:
            self.db.executemany(sql, rows)
            self.db.commit()

    def start_game(self, model, mode, opponent, condition=""):
        return self._x("INSERT INTO games(model, mode, opponent, started, condition) VALUES(?,?,?,?,?)",
                       (model, mode, opponent, time.time(), condition)).lastrowid

    def add_step(self, game_id, ply, b, m, source, options, swing, reply_zh, lesson, think_s, feat, bucket):
        self._x("INSERT INTO steps(game_id, ply, key, move, zh, source, options, swing, reply, lesson, think_s, created,"
                " feat, bucket, fv) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (game_id, ply, key(b), code(m), zh(b, m), source, options, swing, reply_zh, lesson, think_s, time.time(),
                 format(feat, "x") if feat is not None else None, bucket, L3.FEATURE_VERSION))

    def add_event(self, game_id, ply, opponent, kind, hit):
        self._x("INSERT INTO opp_events(game_id, ply, opponent, kind, hit, created) VALUES(?,?,?,?,?,?)",
                (game_id, ply, opponent, kind, int(bool(hit)), time.time()))

    def end_game(self, game_id, result, final_b, moves, step_scores):
        """step_scores：{ply: (trend, q, tag)}。"""
        fm = material(final_b)
        self._many("UPDATE steps SET trend=?, q=?, tag=? WHERE game_id=? AND ply=?",
                   [(t, q, tag, game_id, ply) for ply, (t, q, tag) in step_scores.items()])
        n = self._x("SELECT COUNT(*) FROM steps WHERE game_id=?", (game_id,)).fetchone()[0]
        score = game_score(result, fm)
        self._x("UPDATE games SET ended=?, result=?, score=?, plies=?, final_material=?, moves=? WHERE id=?",
                (time.time(), result, score, n, fm, json.dumps(moves, ensure_ascii=False), game_id))
        return score

    def summary(self, last=None):
        rows = self._x("SELECT id, model, mode, condition, result, score, plies FROM games WHERE ended IS NOT NULL ORDER BY id").fetchall()
        return rows[-last:] if last else rows

    # ---------- 給模型按需讀的原始資料（function calling） ----------
    def games_text(self, limit=10):
        rows = self._x("SELECT id, model, mode, condition, result, score, plies, started FROM games "
                       "WHERE ended IS NOT NULL ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        if not rows:
            return "L4 經驗庫裏還沒有下完的對局。"
        return "最近的對局（L4）：\n" + "\n".join(
            f"#{r[0]} {time.strftime('%m-%d %H:%M', time.localtime(r[7]))} {r[2]}{('/' + r[3]) if r[3] else ''} "
            f"{ {'win': '贏', 'loss': '輸', 'draw': '和', 'unfinished': '未完'}.get(r[4], r[4])} 結果 {r[5]:.2f} · {r[6]} 步"
            for r in rows)

    def game_text(self, game_id):
        g = self._x("SELECT id, result, score, final_material, mode FROM games WHERE id=?", (game_id,)).fetchone()
        if not g:
            return f"L4 裏沒有對局 #{game_id}。"
        steps = self._x("SELECT ply, zh, reply, swing, lesson, source, q, tag FROM steps WHERE game_id=? ORDER BY ply",
                        (game_id,)).fetchall()
        lines = [f"對局 #{g[0]}（{g[4]}）：結果 {g[1]}（{g[2]:.2f}），最終子力 {g[3]:+g}"]
        tags = {"mating": "⚔ 勝著", "sacrifice": "🎣 棄子攻殺"}
        for ply, z, rep, sw, lesson, src, q, tag in steps:
            lines.append(f"{ply + 1:>3}. {z}（{src}）→ 對手 {rep or '—'}　得失 {sw:+g}" + (f"　分 {q:.2f}" if q is not None else "")
                         + (f"　{tags.get(tag, tag)}" if tag else "") + (f"　✗ {lesson}" if lesson else ""))
        return "\n".join(lines)

    def move_cases(self, b, move_code, limit=8):
        return self._x("SELECT s.game_id, s.reply, s.swing, s.lesson, g.result, s.q, s.tag FROM steps s JOIN games g "
                       "ON g.id=s.game_id WHERE s.key=? AND s.move=? ORDER BY s.id DESC LIMIT ?",
                       (key(b), move_code, limit)).fetchall()


# ======================= 從 L3 檢索的經驗 =======================
def is_skill(st):
    return bool(st and st["scored"] >= SKILL_MIN_GAMES and (st["score"] or 0) >= SKILL_MIN_SCORE
                and st["blunders"] == 0 and st["swing"] >= 0)


def experience_note(st):
    if not st:
        return ""
    if st["blunders"]:
        return f"✗ 經驗：走過 {st['n']} 次，{st['blunders']} 次走完就丟子" + (f"（{st['lesson']}）" if st["lesson"] else "")
    parts = []
    if st.get("mating"):
        parts.append(f"⚔ 勝著：過去走這步後 3 步內將死對手 {st['mating']} 次")
    if st.get("sacrifice"):
        parts.append(f"🎣 棄子攻殺：過去這樣送子後幾步內贏了 {st['sacrifice']} 次")
    if is_skill(st):
        parts.append(f"★★ 熟練：走過 {st['scored']} 次，平均分 {st['score']:.2f}，從沒丟過子")
    elif st["scored"] and (st["score"] or 0) >= 0.6:
        parts.append(f"★ 經驗：走過 {st['n']} 次，平均分 {st['score']:.2f}")
    elif st["scored"] and (st["score"] or 0) < 0.4:
        parts.append(f"經驗：走過 {st['n']} 次，平均分 {st['score']:.2f}（偏差）")
    else:
        parts.append(f"經驗：走過 {st['n']} 次" + (f"，平均分 {st['score']:.2f}" if st["scored"] else ""))
    return " · ".join(parts)


def similar_note(s):
    """從相似局面檢索到的經驗（L3 similar）。只在丟子多、出過勝著、或結果明顯好時才標，免得清單太吵。"""
    if not s:
        return ""
    if s["blunders"] * 2 >= s["n"]:
        return f"≈✗ 相似情況 {s['n']} 次裏 {s['blunders']} 次走完就丟子" + (f"（例：{s['lesson']}）" if s["lesson"] else "")
    if s.get("mating"):
        return f"≈⚔ 相似情況裏這類走法 {s['mating']} 次走成了勝著"
    if s["scored"] >= 3 and s["score"] is not None and s["score"] >= 0.7 and not s["blunders"]:
        return f"≈★ 相似情況 {s['n']} 次，平均分 {s['score']:.2f}，沒丟過子"
    return ""


class Coach:
    """給一個局面（紅方走）產生帶證據的走法清單：BASELINE 由代碼現算，GOOD / BAD 和對手畫像從 L3 檢索。"""

    def __init__(self, index=None, use_safety=True, use_experience=True, use_similar=True, opponent="engine-d2",
                 evalm=None, engine=None):
        self.index = index if use_experience else None
        self.use_safety, self.use_similar, self.opponent = use_safety, use_similar, opponent
        self.evalm = evalm      # 全盤評估模型（evalmodel.EvalModel，通過驗收才會傳進來）
        self.engine = engine    # 參謀引擎：callable(b, moves) → {走法: 分}（search.move_scores 包一層）；None = 不用

    def current_threat(self, b):
        """現在（紅方還沒走）已經掛着的子：(淨得分, 棋子)。"""
        return hanging(b)[:2] if self.use_safety else (0, None)

    def options(self, b):
        ms = legal_moves(b, "r")
        st = self.index.exact_stats(key(b)) if self.index else {}
        base = self.current_threat(b)[0]
        forced = forced_mates(b) if self.use_safety else set()
        bait_rate = self.index.opp_rate(self.opponent, "poison") if self.index else None
        vals = self.evalm.move_values(b, ms) if self.evalm else {}
        eng = self.engine(b, ms) if self.engine else {}
        best = max(eng.values()) if eng else None
        out = []
        for m in ms:
            note = [f"全局 {vals[m] * 100:.0f}%"] if m in vals else []
            if m in eng:
                note.append(SE.note(eng[m], best))
            if self.use_safety:
                n = safety_note(safety(b, m), base, bait_rate, m in forced)
                if n:
                    note.append(n)
            e = st.get(code(m))
            if e:
                note.append(experience_note(e))
            elif self.index and self.use_similar:
                f, bucket = L3.features(b, m)
                sn = similar_note(self.index.similar(f, bucket, BLUNDER))
                if sn:
                    note.append(sn)
            out.append({"move": m, "zh": zh(b, m), "code": code(m), "note": "　" + " · ".join(note) if note else "",
                        "skill": bool(e) and is_skill(e), "tried": bool(e)})
        return out

    def skill_move(self, b):
        """熟練走法（有多個取平均分最好的）；沒有返回 None。"""
        if not self.index:
            return None
        st = self.index.exact_stats(key(b))
        best = None
        for m in legal_moves(b, "r"):
            s = st.get(code(m))
            if is_skill(s) and (best is None or s["score"] > best[1]):
                best = (m, s["score"])
        return best[0] if best else None

    def header(self, b):
        out = ""
        if self.engine:
            out += ("「引擎 +x」是本地參謀引擎往後算幾步（對手回應、你再走……）以後的局面分，一個兵 = 1，正數對你有利；"
                    "分數最高的標了「引擎最佳」。它只看子力和簡單位置、看不遠，⚔ 勝著和經驗提示照樣要參考。\n")
        if self.evalm:
            out += ("「全局 xx%」是全盤評估模型（從過去所有對局學出來，看整個棋盤）估計這步走完後你最後贏的機率；"
                    "它看的是長遠的全盤形勢，⚔ / ⚠ 這類提示看的是眼前一兩步，兩者一起參考。\n")
        if self.index:
            out += self.index.opp_profile(self.opponent)
        t, p = self.current_threat(b)
        if t > 0:
            out += f"⚠ 你的{NAME[p]}現在正被威脅（不處理會白丟 {t:g}）：沒標「化解威脅」的走法都保不住它。\n"
        return out

    @staticmethod
    def listing(opts):
        return "\n".join(f"{i}. {o['zh']}（{o['code']}）{o['note']}" for i, o in enumerate(opts, 1))


# ======================= L2：本局 =======================
class Recorder:
    """L2：正在下的這一局。每一步在對手回應後寫入 L4 並加進 L3；對手的反應記成對手畫像的事件；
    棋局結束時給每一步逐步打分（之後 3 回合的走勢 + 勝著 / 棄子攻殺標記），這一局從 L2「畢業」成 L3 裏的經驗。"""

    def __init__(self, memory, index, model, mode, opponent="engine-d2", condition=""):
        self.mem, self.index = memory, index
        self.model, self.mode, self.opponent, self.condition = model, mode, opponent, condition
        self.game_id = None
        self.ply = 0
        self.moves = []
        self.lost = []          # 本局丟過的子（L2 小結用）
        self.track = []         # [(ply, 走之前的子力, swing)]，結束時逐步打分
        self.pending = None     # (b, m, source, options, think_s, feat, bucket)

    def ensure(self):
        if self.mem and self.game_id is None:
            self.game_id = self.mem.start_game(self.model, self.mode, self.opponent, self.condition)

    def my_move(self, b, m, source, options, think_s=0.0):
        self.ensure()
        f, bucket = L3.features(b, m) if self.mem else (None, None)
        self.pending = (b, m, source, options, think_s, f, bucket)
        self.moves.append(zh(b, m))

    def _write(self, b, m, source, options, think_s, f, bucket, swing, reply_zh, lesson):
        if self.mem:
            self.mem.add_step(self.game_id, self.ply, b, m, source, options, swing, reply_zh, lesson, think_s, f, bucket)
        if self.index is not None and self.game_id is not None:
            self.index.add(self.game_id, self.ply, key(b), code(m), swing, lesson, f, bucket, BLUNDER)
        self.track.append((self.ply, material(b), swing))
        self.ply += 1

    def _observe_opponent(self, after_mine, om, after_reply):
        """對手建模：黑方面對白給的子、誘餌、將殺威脅時怎麼做。"""
        if not (self.mem or self.index is not None):
            return
        events = []
        t, _what, best = hanging(after_mine)
        if t > 0 and best:
            took = bool(om) and (om[2], om[3]) == (best[2], best[3])
            events.append(("capture", took))
            if poisoned(after_mine, best):
                events.append(("poison", took))
        if red_mate_in_one(after_mine):          # 紅方已經威脅一步將殺：黑方防住了沒有
            events.append(("mate_threat", red_mate_in_one(after_reply) is not None))
        for kind, hit in events:
            if self.mem and self.game_id is not None:
                self.mem.add_event(self.game_id, self.ply, self.opponent, kind, hit)
            if self.index is not None:
                self.index.opp_add(self.opponent, kind, hit)

    def opponent_moved(self, after_mine, om, after_reply):
        """對手回應了（om 可能是 None：沒認出是哪一步）。"""
        if not self.pending:
            return
        b, m, source, options, think_s, f, bucket = self.pending
        self.pending = None
        self._observe_opponent(after_mine, om, after_reply)
        swing = exchange_swing(b, after_mine, om, after_reply)
        reply_zh = zh(after_mine, om) if om else ""
        if om:
            self.moves.append(reply_zh)
        lesson = ""
        if swing <= BLUNDER and om:
            cap = after_mine[om[2]][om[3]]
            lesson = f"對手{reply_zh}" + (f"吃了你的{NAME[cap]}" if cap else "") + f"，淨丟 {-swing:g}"
            self.lost.append(f"第 {self.ply + 1} 步{zh(b, m)}後{lesson}")
        self._write(b, m, source, options, think_s, f, bucket, swing, reply_zh, lesson)

    def summary(self, b):
        """L2 小結：本局到目前為止。"""
        if not self.moves:
            return ""
        s = f"本局（L2）：紅方已走 {len(self.moves) // 2 + len(self.moves) % 2} 步，子力 {material(b):+g}"
        if self.lost:
            s += "；丟子：" + "；".join(self.lost[-3:])
        return s + "\n"

    def step_scores(self, result, final_b):
        """逐步打分：{ply: (trend, q, tag)}。"""
        n = len(self.track)
        mats = [t[1] for t in self.track] + [material(final_b)]
        out = {}
        for i, (ply, mat, swing) in enumerate(self.track):
            j = min(i + WINDOW, n)
            trend = mats[j] - mat
            left = n - i                     # 這一步到棋局結束還有幾步（含這一步）
            tag = None
            if result in ("win", "loss") and left <= WINDOW:
                trend += TERMINAL if result == "win" else -TERMINAL
            if result == "win" and left <= 3:
                tag = "mating"
            elif result == "win" and left <= 6 and swing <= -2:
                tag = "sacrifice"
            q = step_quality(trend)
            if tag:
                q = max(q, 0.95)
            out[ply] = (trend, q, tag)
        return out

    def finish(self, result, final_b):
        """result：win / loss / draw / unfinished。"""
        if self.pending:   # 最後一步沒有對手回應（直接將死對方）
            b, m, source, options, think_s, f, bucket = self.pending
            self.pending = None
            self._write(b, m, source, options, think_s, f, bucket, material(final_b) - material(b), "", "")
        if self.game_id is not None:
            scores = self.step_scores(result, final_b)
            if self.mem:
                self.mem.end_game(self.game_id, result, final_b, self.moves, scores)
            if self.index is not None:
                self.index.finish(self.game_id, scores)
        self.game_id = None


_EVALS = {}


def load_eval(path, require_useful=True):
    """全盤評估模型：檔案在 SSD（L4），載入記憶體（L3）。沒通過驗收（不比只看子力好）就不用，免得誤導模型。
    檔案更新了（重新訓練過）會自動重新載入。"""
    import os
    from .evalmodel import EvalModel
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return None
    cached = _EVALS.get(str(path))
    if cached and cached[0] == mtime:
        m = cached[1]
    else:
        m = EvalModel.load(path)
        _EVALS[str(path)] = (mtime, m)
    if m is None or (require_useful and not m.meta.get("useful")):
        return None
    return m


_INDEXES = {}


def load_index(memory, budget_mb=64):
    """每個經驗庫一個常駐記憶體的 L3 索引（第一次用時從 L4 重建）。"""
    idx = _INDEXES.get(memory.path)
    if idx is None:
        idx = L3.ExperienceIndex(budget_mb)
        idx.load(memory, BLUNDER)
        _INDEXES[memory.path] = idx
    return idx
