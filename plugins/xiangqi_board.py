"""象棋適配層：看懂棋盤、列出合法走法（附帶經驗）、代替模型點擊，並把每一局記進經驗庫。

模型不用從圖片判斷局面，也不用自己點棋子：
- look：截圖 → 代碼認出每個交叉點上的棋子 → 文字棋盤 + 編號的合法走法清單；
- move：模型從清單裏選一步（編號、中文記譜或座標），代碼換算成兩下點擊，點完核對局面，
        再等對手走完，返回對手的走法和新的清單；
- random：代碼隨機挑一步合法走法；
- stats：經驗庫概況。

清單上的每一步附帶三路證據（見 xiangqi_lib/coach.py，仿 SO-101 的 GOOD / BASELINE / BAD 檢索）：
代碼算的安全提示（吃子、會不會被白吃、將軍），參謀引擎往後看幾步的局面分（xiangqi_lib/search.py），
以及這個局面過去走這一步的結果。
熟練走法（過去 ≥3 局、平均結果好、從沒丟過子）由代碼直接走，不叫醒模型，遇到不熟的局面才交還。

規則、認棋盤、經驗積纍在 plugins/xiangqi_lib/（子資料夾不會被當成外掛載入），無界面訓練見 testapps/xiangqi_train.py。
"""
import importlib
import json
import random
import sys
import time
from pathlib import Path

_DIR = str(Path(__file__).parent)
if _DIR not in sys.path:
    sys.path.insert(0, _DIR)
import xiangqi_lib.rules as R  # noqa: E402
import xiangqi_lib.vision as V  # noqa: E402
import xiangqi_lib.l3index as L3I  # noqa: E402
import xiangqi_lib.search as SE  # noqa: E402
import xiangqi_lib.coach as CO  # noqa: E402

for _m in (R, V, L3I, SE, CO):      # 外掛檔改動時會重新載入這個檔；連帶重新載入共用模組（L3 索引會從 L4 重建）
    importlib.reload(_m)

MAX_AUTO = 10    # 熟練走法一次最多連走幾步，然後交還模型看一眼
LEGEND = ("（標記：⚔ 連將殺 / 勝著；🎣 誘餌 / 棄子攻殺（看對手畫像決定冒不冒險）；⚠⚠ 走完對手一步就能將死你；"
          "⚠ 走完可能被白吃；★ 過去結果好；★★ 熟練，可以放心走；✗ 過去走完就丟過子；≈ 相似局面的經驗）")


def model_name(cfg):
    p = (cfg or {}).get("runtime", {}).get("model") or "unknown"
    name = Path(p).name
    for suf in (".gguf",):
        name = name.replace(suf, "")
    return name.split("-0000")[0]


class Game:
    def __init__(self):
        self.calib = None
        self.mem = None
        self.rec = None
        self.last = None
        self.ended = None     # 這次調用裏有一局結束了：{"result", "moves"}（用來在一局下完後清理上下文）

    def end(self, rec, result, board):
        rec.finish(result, board)
        self.ended = {"result": result, "moves": list(rec.moves)}

    # ---------- 經驗：L2 本局（Recorder）、L3 記憶體索引、L4 SSD 經驗庫 ----------
    def memory(self, ctx):
        """L4：SSD 上的原始經驗。"""
        if self.mem is None:
            self.mem = CO.Memory(Path(ctx["data_dir"]) / "xiangqi_memory.db")
        return self.mem

    def index(self, ctx):
        """L3：常駐記憶體的經驗索引（第一次用時從 L4 重建）。"""
        xc = (ctx.get("cfg") or {}).get("xiangqi", {})
        return CO.load_index(self.memory(ctx), float(xc.get("l3_mb", 64)))

    def coach(self, ctx):
        xc = (ctx.get("cfg") or {}).get("xiangqi", {})
        evalm = CO.load_eval(Path(ctx["data_dir"]) / "xiangqi_eval.json") if xc.get("global_eval", True) else None
        depth = int(xc.get("engine_depth", 2))      # 參謀引擎往後看幾步；0 = 不用（界面裏單核算，2 步約 0.6 秒）
        engine = (lambda b, ms: SE.move_scores(b, ms, depth)) if depth > 0 else None
        return CO.Coach(self.index(ctx), use_safety=xc.get("safety", True), use_experience=xc.get("experience", True),
                        use_similar=xc.get("similar", True), opponent=self.opponent(ctx), evalm=evalm, engine=engine)

    @staticmethod
    def opponent(ctx):
        """對手畫像按對手分開記。測試台的電腦預設往後算 2 步，和無界面訓練的對手（engine-d2）是同一個，
        所以訓練時畫出的畫像界面對局也能用；換了別的對手就在 config.json 的 xiangqi.opponent 改名。"""
        return (ctx.get("cfg") or {}).get("xiangqi", {}).get("opponent", "engine-d2")

    def recorder(self, ctx, b):
        """L2。看到開局局面就是新的一局：上一局還沒結束的話按「沒下完」收尾（照樣畢業進 L3）。"""
        if self.rec is None or (b == R.opening_board() and self.rec.ply > 0):
            if self.rec is not None and self.rec.game_id is not None:
                self.end(self.rec, "unfinished", self.last or b)
            self.rec = CO.Recorder(self.memory(ctx), self.index(ctx), model_name(ctx.get("cfg")), "gui", self.opponent(ctx))
        return self.rec

    # ---------- 畫面 ----------
    def path(self, ctx):
        return Path(ctx["data_dir"]) / "xiangqi_calib.json"

    def grab(self, ctx):
        tools = ctx["tools"]
        t = tools.computer().current(ctx["session"]["id"])
        from harness import desktop as D
        _l, _t, cw, ch = D.client_rect(t["hwnd"])
        (w, h, _bpp, data), _dark = D.capture_window(t["hwnd"], cw, ch, raw=True)
        return V.Image(w, h, data)

    def ensure_target(self, ctx, title):
        tools = ctx["tools"]
        comp = tools.computer()
        sid = ctx["session"]["id"]
        t = comp.targets.get(sid)
        if t and title in t["info"]["title"]:
            return
        out = tools.t_computer(ctx["session"], "target", title=title)
        text = out[0] if isinstance(out, tuple) else out
        if sid not in comp.targets or title not in comp.targets[sid]["info"]["title"]:
            raise RuntimeError(f"沒能選定「{title}」視窗：{text[:200]}")

    def load_calib(self, ctx, img):
        if self.calib is None and self.path(ctx).exists():
            self.calib = json.loads(self.path(ctx).read_text(encoding="utf-8"))
        if self.calib and self.calib["size"] != [img.w, img.h]:
            self.calib = None   # 視窗大小變了
        if self.calib is None:
            try:
                self.calib = V.make_calibration(img)
            except ValueError as e:
                raise RuntimeError(f"還沒有校準過，而校準要在開局局面做（{e}）。不要改用 computer 工具自己點棋盤：請使用者在"
                                   "象棋視窗按「新局」回到開局，然後再 action=look。校準一次就會記住，之後任何局面都能讀")
            self.path(ctx).write_text(json.dumps(self.calib), encoding="utf-8")
            return "（第一次使用：已在開局局面完成校準。）\n"
        return ""

    def read(self, ctx):
        img = self.grab(ctx)
        note = self.load_calib(ctx, img)
        b, problems = V.read_board(img, self.calib)
        if problems:
            raise RuntimeError("認子結果不合理（" + "、".join(problems) + "）。如果視窗被遮擋或正在選子，"
                               "稍後再看；一直這樣就用 action=calibrate 在開局局面重新校準")
        return b, note

    def read_stable(self, ctx, tries=6):
        prev = None
        for _ in range(tries):
            b, note = self.read(ctx)
            if b == prev:
                return b, note
            prev = b
            time.sleep(0.15)
        return prev, note

    def click(self, ctx, m, mouse):
        tools = ctx["tools"]
        comp = tools.computer()
        t = comp.current(ctx["session"]["id"])
        from harness import desktop as D
        _l, _t, cw, ch = D.client_rect(t["hwnd"])
        geo = self.calib["geo"]

        def norm(r, c):
            x, y = geo["x0"] + c * geo["sx"], geo["y0"] + r * geo["sy"]
            if comp.coords_mode() == "norm1000":
                return [round(x / cw * 1000, 1), round(y / ch * 1000, 1)]
            ow, oh, _cw, _ch = t["shot"]
            return [round(x * ow / cw, 1), round(y * oh / ch, 1)]
        if comp.coords_mode() != "norm1000" and not t.get("shot"):
            tools.t_computer(ctx["session"], "screenshot")
        return tools.t_computer(ctx["session"], "click", points=[norm(m[0], m[1]), norm(m[2], m[3])], mouse=mouse,
                                reason="象棋適配層代為落子", screenshot=False)

    # ---------- 給模型看的 ----------
    def report(self, ctx, b, head=""):
        ms = R.legal_moves(b, "r")
        if not ms:
            return head + R.board_text(b) + ("\n\n紅方被將死，你輸了。" if R.in_check(b, "r") else "\n\n紅方無棋可走（困斃），按規則你輸了。")
        co = self.coach(ctx)
        opts = co.options(b)
        chk = ("⚠ 紅方正被將軍，下面只列出能解將的走法。\n" if R.in_check(b, "r") else "") + co.header(b)
        l2 = self.rec.summary(b) if self.rec else ""
        return (head + "局面（紅方在下，你執紅；列 a–i、行 0–9）：\n" + R.board_text(b) + "\n\n" + l2 + chk
                + f"紅方合法走法 {len(ms)} 個（用 move 選一個：編號、中文記譜或座標都可以）{LEGEND}：\n" + CO.Coach.listing(opts))

    def pick(self, b, choice):
        ms = R.legal_moves(b, "r")
        s = str(choice).strip().replace("（", "(").split("(")[0].strip().rstrip("。.")
        if s.isdigit() and 1 <= int(s) <= len(ms):
            return ms[int(s) - 1]
        for m in ms:
            if s in (R.zh(b, m), R.code(m)):
                return m
        raise RuntimeError(f"「{choice}」不在目前的合法走法清單裏。先 action=look 看清單，再從裏面選。")

    # ---------- 走一步 ----------
    def play(self, ctx, b, m, mouse, source, wait_s=60):
        """點擊、核對、等對手。返回 (說明, 對手走完後的局面或 None, 是否結束)。"""
        rec = self.recorder(ctx, b)
        rec.my_move(b, m, source, len(R.legal_moves(b, "r")))
        before = [row[:] for row in b]
        want = R.apply(b, m)
        mine = R.zh(before, m) + ("（熟練走法，代碼直接走）" if source == "skill" else "")
        self.click(ctx, m, mouse)
        t0 = time.time()
        while True:   # 核對自己這一步
            cur, _ = self.read(ctx)
            if cur == want:
                break
            if any(R.apply(want, om) == cur for om in R.legal_moves(want, "b")):
                break     # 對手回得太快：核對前已經走完了，交給下面的等待迴圈認出對手的走法
            if time.time() - t0 > 3:
                rec.pending = None
                rec.moves.pop()
                if cur == before:
                    raise RuntimeError(f"點了 {R.zh(before, m)} 但局面沒有變化（點擊沒生效：視窗只認真滑鼠的話用 mouse=real）")
                raise RuntimeError("點完以後局面和預期不同：\n" + R.board_text(cur))
            time.sleep(0.15)
        if not R.legal_moves(want, "b"):
            self.end(rec, "win", want)   # 將死或困斃都是無棋可走的一方輸
            self.last = want
            return f"你走了 {mine}，黑方被將死，你贏了。\n" + R.board_text(want), None, True
        t0 = time.time()
        while time.time() - t0 < wait_s:   # 等對手
            if ctx.get("stop") is not None and ctx["stop"].is_set():
                return f"你走了 {mine}。（等對手時被停止）", None, False
            time.sleep(0.3)
            cur, _ = self.read(ctx)
            if cur != want:
                cur, _ = self.read_stable(ctx)
                opp = next((om for om in R.legal_moves(want, "b") if R.apply(want, om) == cur), None)
                rec.opponent_moved(want, opp, cur)
                self.last = cur
                if not opp:
                    return (f"你走了 {mine}；對手走完後的局面和任何合法走法都對不上（可能悔棋或新局），以下是現在認出的局面。",
                            cur, False)
                swing = CO.exchange_swing(before, want, opp, cur)
                note = f"（這一來一回子力 {swing:+g}）" if swing else ""
                if not R.legal_moves(cur, "r"):
                    self.end(rec, "loss", cur)
                    return f"你走了 {mine}；對手走了 {R.zh(want, opp)}{note}。紅方被將死，你輸了。", cur, True
                return f"你走了 {mine}；對手走了 {R.zh(want, opp)}{note}。", cur, False
        self.last = want
        return f"你走了 {mine}。等了 {wait_s} 秒對手還沒走（如果是雙人模式，要等另一方操作）。", None, False

    def play_and_follow(self, ctx, b, m, mouse, source, auto=True):
        """走一步；之後如果到了有熟練走法的局面，代碼接着走（最多 MAX_AUTO 步），不熟的局面才交還模型。"""
        lines = []
        for _ in range(MAX_AUTO + 1):
            text, cur, over = self.play(ctx, b, m, mouse, source)
            lines.append(text)
            if over or cur is None:
                return "\n".join(lines)
            if "對不上" in text:     # 局面不是預期的（悔棋、新局）：不自動走，交還模型
                return self.report(ctx, cur, "\n".join(lines) + "\n\n")
            sm = self.coach(ctx).skill_move(cur) if auto else None
            if not sm:
                return self.report(ctx, cur, "\n".join(lines) + "\n\n")
            b, m, source = cur, sm, "skill"
        return self.report(ctx, b, "\n".join(lines) + f"\n（熟練走法已連走 {MAX_AUTO} 步，交還給你）\n\n")

    def experience_text(self, ctx, b, choice):
        """L4 原始資料：這個局面走這一步的歷次記錄，外加 L3 找到的相似情況。"""
        m = self.pick(b, choice)
        rows = self.memory(ctx).move_cases(b, R.code(m))
        lines = [f"「{R.zh(b, m)}」在這個局面的歷次記錄（L4）："]
        tags = {"mating": "⚔ 勝著", "sacrifice": "🎣 棄子攻殺"}
        for gid, rep, sw, lesson, res, q, tag in rows:
            lines.append(f"- 對局 #{gid}：對手回 {rep or '—'}，得失 {sw:+g}，那局{ {'win': '贏', 'loss': '輸'}.get(res, res or '未結束')}"
                         + (f"，這步得分 {q:.2f}" if q is not None else "") + (f"　{tags.get(tag, tag)}" if tag else "")
                         + (f"　✗ {lesson}" if lesson else ""))
        if not rows:
            lines.append("- 沒有完全相同的記錄")
        f, bucket = CO.L3.features(b, m)
        s = self.index(ctx).similar(f, bucket, CO.BLUNDER)
        if s:
            lines.append(f"相似情況（L3，平均相似度 {s['sim']:.2f}）：{s['n']} 次，丟子 {s['blunders']} 次"
                         + (f"，平均結果 {s['score']:.2f}" if s["score"] is not None else "")
                         + (f"；例：{s['lesson']}" if s["lesson"] else ""))
        return "\n".join(lines) + "\n用 action=history、game=編號 可以看整局。"

    def stats_text(self, ctx):
        rows = self.memory(ctx).summary()
        used, n_rec, n_pos, dropped = self.index(ctx).usage()
        xc = (ctx.get("cfg") or {}).get("xiangqi", {})
        l3 = (f"L3 記憶體索引：約 {used / 1048576:.1f} MB / 上限 {float(xc.get('l3_mb', 64)):g} MB，"
              f"{n_pos} 個局面、{n_rec} 條相似檢索記錄" + (f"（已裁掉最舊的 {dropped} 條）" if dropped else ""))
        em = CO.load_eval(Path(ctx["data_dir"]) / "xiangqi_eval.json", require_useful=False)
        if em:
            m = em.meta
            l3 += (f"\n全盤評估模型（L3）：{m.get('trained')} 用 {m.get('games')} 局訓練，交叉驗證對數損失 {m.get('cv_logloss')}"
                   f"（只看子力 {m.get('baseline_logloss')}），" + ("已啟用" if m.get("useful") else "沒通過驗收，未啟用"))
        if not rows:
            return "經驗庫還是空的：下完（或中途換新局）一局後就會開始積纍。\n" + l3
        n = len(rows)
        lines = [f"L4 經驗庫：已結束 {n} 局（{self.memory(ctx).path}）", l3]
        for i in range(0, n, 10):
            blk = rows[i:i + 10]
            w = sum(r[4] == "win" for r in blk)
            lo = sum(r[4] == "loss" for r in blk)
            lines.append(f"第 {i + 1}–{i + len(blk)} 局：贏 {w}、輸 {lo}、其他 {len(blk) - w - lo}，平均結果 "
                         f"{sum(r[5] for r in blk) / len(blk):.2f}")
        return "\n".join(lines)


GAME = Game()


def xiangqi(args, ctx):
    """一局下完（贏、輸、或沒下完就開了新局）時，結果後面附上整局棋譜，並請 harness 清理這一局之前的工具輸出：
    下棋過程中上下文保持完整（模型看得到前後關聯），一局結束才清理，下一局不背着上一局的幾十張清單。"""
    GAME.ended = None
    text = _xiangqi(args, ctx)
    e, GAME.ended = GAME.ended, None
    if not e:
        return text
    res = {"win": "紅方勝", "loss": "紅方負", "draw": "和棋", "unfinished": "沒下完就開了新局"}.get(e["result"], e["result"])
    n = (len(e["moves"]) + 1) // 2
    text += (f"\n\n【這一局結束：{res}，紅方走了 {n} 步】棋譜：{' '.join(e['moves'])}\n"
             "這一局的經驗已記進經驗庫。這一局之前每一步的局面和清單會從上下文清理，棋譜留在這裏；要看細節用 action=history。")
    return text, {"collapse": {"title": f"象棋對局（{res}，紅方 {n} 步）的工具輸出", "label": f"這一局結束（{res}）"}}


def _xiangqi(args, ctx):
    action = args.get("action", "look")
    title = args.get("window") or "象棋"
    mouse = args.get("mouse") or "real"
    auto = (ctx.get("cfg") or {}).get("xiangqi", {}).get("auto_skill", True)
    try:
        if action == "stats":
            return GAME.stats_text(ctx)
        if action == "history":     # L4：SSD 上的原始對局記錄，按需讀
            gid = args.get("game")
            return GAME.memory(ctx).game_text(int(gid)) if gid else GAME.memory(ctx).games_text()
        GAME.ensure_target(ctx, title)
        if action == "calibrate":
            GAME.calib = None
            p = GAME.path(ctx)
            if p.exists():
                p.unlink()
            b, note = GAME.read(ctx)
            return note + GAME.report(ctx, b)
        b, note = GAME.read_stable(ctx)
        rec = GAME.recorder(ctx, b)
        GAME.last = b
        if not R.legal_moves(b, "r") and rec.game_id is not None:
            GAME.end(rec, "loss", b)      # 輪到紅方卻無棋可走：這一局已經輸了
        if action == "look":
            return note + GAME.report(ctx, b)
        if action == "experience":
            return GAME.experience_text(ctx, b, args.get("move", ""))
        if not R.legal_moves(b, "r"):
            return GAME.report(ctx, b)
        if action == "random":
            return GAME.play_and_follow(ctx, b, random.choice(R.legal_moves(b, "r")), mouse, "random", auto)
        if action == "move":
            return GAME.play_and_follow(ctx, b, GAME.pick(b, args.get("move", "")), mouse, "model", auto)
        return f"不認識的 action：{action}"
    except (RuntimeError, ValueError) as e:
        return f"錯誤：{e}"
    except Exception as e:  # noqa: BLE001  桌面操作的錯誤（DesktopError、ToolError）原樣告訴模型
        return f"錯誤：{type(e).__name__}: {e}"


TOOLS = [{
    "name": "xiangqi",
    "description": (
        "下中國象棋的專用工具（代替 computer 工具，不用自己看圖、點棋子）。你執紅方（棋盤下方）。"
        "action=look：讀出目前局面和紅方的全部合法走法（被將軍時只列出能解將的走法）；"
        "action=move：從清單裏選一步，move 填編號、中文記譜（如「炮二平五」）或座標（如 h2e2），"
        "工具會替你點擊、核對，並等對手走完，返回對手的走法和新的清單；"
        "action=random：隨機走一步合法的棋；action=stats：經驗庫概況。"
        "清單上每一步附帶提示：⚠⚠ 走完對手一步就能將死你（絕對別走）；⚠ 是代碼算出走完可能被白吃（除非有更大的收穫，否則別走）；"
        "★ / ★★ 是過去在這個局面走過、結果好的走法；✗ 是過去走完就丟過子的走法（別再走）；"
        "≈★ / ≈✗ 是從相似局面檢索到的經驗；⚔ 連將殺 / 勝著、🎣 誘餌 / 棄子攻殺是贏棋的機會，"
        "要結合清單上方的「對手畫像」（這個對手過去的習慣）判斷值不值得冒險。"
        "想看某一步的詳細記錄用 action=experience、move=那一步；想看過去的整局用 action=history（可帶 game=編號）。"
        "熟練走法工具會自動接着走，回到不熟的局面才交給你。"
        "選走法時只能從清單裏選，清單以外的走法都是不合法的。"
        "工具返回錯誤時照錯誤裏的提示做（通常是請使用者處理），不要改用 computer 工具自己點棋盤，也不要去讀程式原始碼。"),
    "parameters": {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["look", "move", "random", "experience", "history", "stats", "calibrate"]},
        "move": {"type": "string", "description": "action=move / experience 時：清單裏的編號、中文記譜或座標"},
        "game": {"type": "integer", "description": "action=history 時：要看的對局編號（不填就列最近的對局）"},
        "window": {"type": "string", "description": "象棋視窗標題的一部分，預設「象棋」"},
        "mouse": {"type": "string", "enum": ["real", "background"], "description": "預設 real（借用真滑鼠，會先徵得使用者同意）"},
    }, "required": ["action"]},
    "confirm": False,
    "desk": True,       # 一步一個走法：沿用桌面操作的思考上限，不長篇推演
    "think_cap": 1200,  # 從清單裏選一步用不着長考（約 18 秒）
    "fn": xiangqi,
}]
