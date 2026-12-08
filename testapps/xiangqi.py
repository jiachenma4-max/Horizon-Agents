"""象棋測試台：給 Horizon 的 computer 工具練手用的桌面應用（只用標準庫 tkinter）。

規則和引擎移植自 Manim 創作工作站的中國象棋（launcher/ui/chess.js）。

    python testapps/xiangqi.py                     # 紅方由人（或 Horizon）操作，黑方由本地電腦走
    python testapps/xiangqi.py --mode duo          # 雙人：兩邊都用滑鼠走
    python testapps/xiangqi.py --mode qwen         # 和本地 Qwen 下：Qwen 執紅先走，你執黑（棋盤翻轉，你在下方）
    python testapps/xiangqi.py --state s.json      # 每次局面變化都把狀態寫進 s.json（自動化測試用來核對）

操作：點自己的棋子選中（出現粉色圓點 = 能走的位置），再點圓點落子。

對 Qwen 模式：不截圖、不動滑鼠，直接調 llama-server（沒開會自動啟動，關視窗時一併關掉）；
走法清單和無界面訓練一樣（安全提示、經驗、參謀引擎，見 xiangqi_qwen.py）。和你下的棋會記進經驗庫，
對手畫像記在「human」名下。悔棋以後這一局不再記錄。
"""
import argparse
import json
import random
import threading
import time
import tkinter as tk
from pathlib import Path

# ======================= 規則 =======================
# 棋盤：b[r][c]，r=0 是黑方底線，r=9 是紅方底線；大寫 = 紅，小寫 = 黑
# K帥 A仕 B相 N傌 R俥 C炮 P兵
VAL = {"K": 10000, "R": 900, "C": 450, "N": 400, "B": 200, "A": 200, "P": 100}


def is_red(p):
    return bool(p) and p.isupper()


def side_of(p):
    return None if not p else ("r" if p.isupper() else "b")


def on(r, c):
    return 0 <= r < 10 and 0 <= c < 9


def palace(r, c, sd):
    return 3 <= c <= 5 and (r >= 7 if sd == "r" else r <= 2)


def init():
    rows = ["rnbakabnr", ".........", ".c.....c.", "p.p.p.p.p", ".........",
            ".........", "P.P.P.P.P", ".C.....C.", ".........", "RNBAKABNR"]
    return {"b": [["" if x == "." else x for x in row] for row in rows], "turn": "r"}


def pseudo(s, sd=None):
    sd = sd or s["turn"]
    out, b = [], s["b"]
    for r in range(10):
        for c in range(9):
            p = b[r][c]
            if not p or side_of(p) != sd:
                continue
            t = p.upper()

            def add(rr, cc):
                if on(rr, cc) and side_of(b[rr][cc]) != sd:
                    out.append((r, c, rr, cc, b[rr][cc]))
            if t == "K":
                for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    if palace(r + dr, c + dc, sd):
                        add(r + dr, c + dc)
            elif t == "A":
                for dr, dc in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
                    if palace(r + dr, c + dc, sd):
                        add(r + dr, c + dc)
            elif t == "B":
                for dr, dc in ((2, 2), (2, -2), (-2, 2), (-2, -2)):
                    rr, cc = r + dr, c + dc
                    if not on(rr, cc) or b[r + dr // 2][c + dc // 2]:
                        continue
                    if (rr >= 5) if sd == "r" else (rr <= 4):
                        add(rr, cc)
            elif t == "N":
                for dr, dc, lr, lc in ((-2, -1, -1, 0), (-2, 1, -1, 0), (2, -1, 1, 0), (2, 1, 1, 0),
                                       (-1, -2, 0, -1), (1, -2, 0, -1), (-1, 2, 0, 1), (1, 2, 0, 1)):
                    if on(r + lr, c + lc) and not b[r + lr][c + lc]:
                        add(r + dr, c + dc)
            elif t in ("R", "C"):
                for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    rr, cc, screen = r + dr, c + dc, False
                    while on(rr, cc):
                        q = b[rr][cc]
                        if t == "R":
                            if q:
                                if side_of(q) != sd:
                                    add(rr, cc)
                                break
                            add(rr, cc)
                        elif not screen:
                            if q:
                                screen = True
                            else:
                                add(rr, cc)
                        elif q:
                            if side_of(q) != sd:
                                add(rr, cc)
                            break
                        rr += dr
                        cc += dc
            elif t == "P":
                d = -1 if sd == "r" else 1
                crossed = r <= 4 if sd == "r" else r >= 5
                add(r + d, c)
                if crossed:
                    add(r, c - 1)
                    add(r, c + 1)
    return out


def make(s, m):
    fr, fc, tr, tc, _ = m
    b = [row[:] for row in s["b"]]
    b[tr][tc], b[fr][fc] = b[fr][fc], ""
    return {"b": b, "turn": "b" if s["turn"] == "r" else "r"}


def find(s, k):
    for r in range(10):
        for c in range(9):
            if s["b"][r][c] == k:
                return r, c
    return None


def facing(s):
    R, B = find(s, "K"), find(s, "k")
    if not R or not B or R[1] != B[1]:
        return False
    return not any(s["b"][r][R[1]] for r in range(B[0] + 1, R[0]))


def in_check(s, sd):
    k = find(s, "K" if sd == "r" else "k")
    if not k:
        return True
    return any(m[2] == k[0] and m[3] == k[1] for m in pseudo(s, "b" if sd == "r" else "r"))


def legal(s):
    out = []
    for m in pseudo(s):
        n = make(s, m)
        if not facing(n) and not in_check(n, s["turn"]):
            out.append(m)
    return out


def code(m):
    return "abcdefghi"[m[1]] + str(9 - m[0]) + "abcdefghi"[m[3]] + str(9 - m[2])


def evaluate(s):
    v = 0
    for r, row in enumerate(s["b"]):
        for c, p in enumerate(row):
            if not p:
                continue
            t = p.upper()
            x = VAL[t]
            if t == "P" and ((r <= 4) if is_red(p) else (r >= 5)):
                x += 100 - abs(4 - c) * 10
            if t in ("N", "C"):
                x += (4 - abs(4 - c)) * 5
            v += x if is_red(p) else -x
    return v if s["turn"] == "r" else -v


def _cap_val(m):
    return VAL[m[4].upper()] if m[4] else 0


def search(s, depth, alpha, beta):
    if depth == 0:
        return evaluate(s)
    ms = sorted(legal(s), key=_cap_val, reverse=True)
    if not ms:
        return -50000 - depth
    for m in ms:
        v = -search(make(s, m), depth - 1, -beta, -alpha)
        if v > alpha:
            alpha = v
        if alpha >= beta:
            break
    return alpha


def best(s, depth=2):
    bm, bv = None, float("-inf")
    ms = legal(s)
    random.shuffle(ms)
    for m in ms:
        v = -search(make(s, m), depth - 1, float("-inf"), -bv)
        if v > bv:
            bv, bm = v, m
    return bm


# 中文記譜：紅方路數用漢字、從紅方右邊數起；黑方用數字、從黑方右邊數起
NAME = {"K": "帥", "A": "仕", "B": "相", "N": "傌", "R": "俥", "C": "炮", "P": "兵",
        "k": "將", "a": "士", "b": "象", "n": "馬", "r": "車", "c": "砲", "p": "卒"}
CN, AR = "一二三四五六七八九", "123456789"


def zh(s, m):
    fr, fc, tr, tc, _ = m
    p = s["b"][fr][fc]
    red, t = is_red(p), p.upper()

    def col_no(c):
        return CN[8 - c] if red else AR[c]
    same = sorted((r for r in range(10) if s["b"][r][fc] == p), reverse=not red)
    head = NAME[p] + col_no(fc)
    if len(same) > 1:
        i = same.index(fr)
        words = ["前", "後"] if len(same) == 2 else ["前", "中", "後"] if len(same) == 3 else list("一二三四五")
        head = words[i] + NAME[p]
    fwd = fr - tr if red else tr - fr
    if not fwd:
        return head + "平" + col_no(tc)
    n = abs(fwd)
    return head + ("進" if fwd > 0 else "退") + (col_no(tc) if t in "NBA" else (CN[n - 1] if red else AR[n - 1]))


# ======================= 視窗 =======================
M, S, R = 56, 58, 25           # 邊距、格距、棋子半徑
W, H = 2 * M + 8 * S, 2 * M + 9 * S
BG, LINE, RED, BLACK, HILITE = "#f3dfb8", "#7a4a1e", "#c0392b", "#222222", "#ff4fa3"


class App:
    def __init__(self, root, mode, state_path, depth, qwen_engine_depth=3):
        self.root, self.mode, self.state_path, self.depth = root, mode, state_path, depth
        self.qwen_engine_depth = qwen_engine_depth
        self.player = None          # QwenPlayer（第一次進入對 Qwen 模式時建立）
        self.recording = False      # 這一局是否記進 Qwen 的經驗庫
        root.title("象棋測試台")
        root.configure(bg="#2b2420")
        root.resizable(False, False)
        top = tk.Frame(root, bg="#2b2420")
        top.pack(fill="x", padx=10, pady=(10, 4))
        self.status = tk.Label(top, text="", font=("Microsoft JhengHei UI", 15, "bold"), fg="#ffe9b0", bg="#2b2420", anchor="w")
        self.status.pack(side="left", fill="x", expand=True)
        self.info = tk.Label(root, text="", font=("Microsoft JhengHei UI", 11), fg="#d9c7a0", bg="#2b2420", anchor="w",
                             justify="left", wraplength=W + 200)
        self.info.pack(fill="x", padx=10)
        body = tk.Frame(root, bg="#2b2420")
        body.pack(padx=10, pady=4)
        self.cv = tk.Canvas(body, width=W, height=H, bg=BG, highlightthickness=0)
        self.cv.pack(side="left", anchor="n")
        right = tk.Frame(body, bg="#2b2420")
        right.pack(side="left", fill="y", padx=(10, 0), anchor="n")
        tk.Label(right, text="棋譜", font=("Microsoft JhengHei UI", 12, "bold"), fg="#ffe9b0", bg="#2b2420").pack(anchor="w")
        self.log = tk.Listbox(right, width=16, height=20, font=("Microsoft JhengHei UI", 12), bg="#3a302a", fg="#f5e6c8",
                              highlightthickness=0, borderwidth=0, activestyle="none")
        self.log.pack(fill="y", expand=True)
        bar = tk.Frame(root, bg="#2b2420")
        bar.pack(fill="x", padx=10, pady=(4, 10))
        self.mode_var = tk.StringVar(value=mode)
        for val, label in (("engine", "對電腦（黑方電腦走）"), ("duo", "雙人對下"), ("qwen", "對 Qwen（你執黑）")):
            tk.Radiobutton(bar, text=label, value=val, variable=self.mode_var, command=self.on_mode, font=("Microsoft JhengHei UI", 11),
                           fg="#f5e6c8", bg="#2b2420", selectcolor="#5a4a3a", activebackground="#2b2420").pack(side="left")
        self.engine_var = tk.BooleanVar(value=qwen_engine_depth > 0)
        tk.Checkbutton(bar, text="Qwen 用參謀引擎", variable=self.engine_var, command=self.on_engine_toggle,
                       state="normal" if qwen_engine_depth > 0 else "disabled", font=("Microsoft JhengHei UI", 11),
                       fg="#f5e6c8", bg="#2b2420", selectcolor="#5a4a3a", activebackground="#2b2420").pack(side="left", padx=(12, 0))
        tk.Button(bar, text="悔棋", width=6, font=("Microsoft JhengHei UI", 11), command=self.undo).pack(side="right", padx=4)
        tk.Button(bar, text="新局", width=6, font=("Microsoft JhengHei UI", 11), command=self.reset).pack(side="right", padx=4)
        self.cv.bind("<Button-1>", self.on_click)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.thinking = False
        self.reset()
        root.after(600, self.save_state)   # 視窗顯示出來以後再寫一次：這時畫布的螢幕位置才準

    # ---------- 局面 ----------
    def reset(self):
        if self.thinking and self.mode == "qwen":
            return                       # Qwen 正在想：等它走完再開新局
        self.end_record("unfinished")
        self.recording = self.mode == "qwen"
        self.info.config(text="")
        self.s, self.hist, self.moves_zh, self.codes = init(), [], [], []
        self.sel, self.targets, self.last, self.over = None, [], None, False
        self.thinking = False
        self.log.delete(0, "end")
        self.after_move(first=True)

    def on_mode(self):
        if self.thinking and self.mode == "qwen":
            self.mode_var.set("qwen")
            return
        old, self.mode = self.mode, self.mode_var.get()
        if self.mode == "qwen" and old != "qwen":
            self.reset()                 # 和 Qwen 下總是從開局開始（它執紅先走）
            return
        if old == "qwen" and self.mode != "qwen":
            self.end_record("unfinished")
        self.after_move()

    def on_engine_toggle(self):
        if self.player:
            self.player.set_engine(self.engine_var.get())

    def end_record(self, result):
        """結束這一局在 Qwen 經驗庫裏的記錄。"""
        if self.recording and self.player and self.hist:
            self.player.end(result, self.s["b"])
        elif self.player:
            self.player.end(result, None)
        self.recording = False

    def on_close(self):
        if self.player:
            try:
                self.end_record("unfinished")
                self.player.close()
            except Exception:  # noqa: BLE001
                pass
        self.root.destroy()

    def undo(self):
        if self.thinking or not self.hist:
            return
        if self.mode == "qwen" and self.recording:
            self.end_record("unfinished")
            self.info.config(text="悔棋以後這一局不再記進 Qwen 的經驗庫。")
        steps = 1 if self.mode == "duo" else (2 if self.s["turn"] == ("r" if self.mode == "engine" else "b") else 1)
        for _ in range(min(steps, len(self.hist))):
            self.s = self.hist.pop()
            self.moves_zh.pop()
            self.codes.pop()
            self.log.delete("end")
        self.sel, self.targets, self.last, self.over = None, [], None, False
        self.after_move()

    def do_move(self, m):
        text = zh(self.s, m)
        self.hist.append(self.s)
        self.moves_zh.append(text)
        self.codes.append(code(m))
        n = len(self.moves_zh)
        self.log.insert("end", f"{(n + 1) // 2:>3}. {'紅' if n % 2 else '黑'} {text}")
        self.log.see("end")
        before = self.s
        self.s = make(self.s, m)
        if self.mode == "qwen" and self.recording and self.player and before["turn"] == "b":
            self.player.opponent_moved(before["b"], m[:4], self.s["b"])     # 你的回應：記進 Qwen 的對手畫像
        self.last, self.sel, self.targets = m, None, []
        self.after_move()

    def after_move(self, first=False):
        ms = legal(self.s)
        turn = "紅方" if self.s["turn"] == "r" else "黑方"
        q = self.mode == "qwen"
        if not ms:
            self.over = True
            winner = "黑方" if self.s["turn"] == "r" else "紅方"
            if q:
                winner = "你" if self.s["turn"] == "r" else "Qwen"
                self.end_record("loss" if self.s["turn"] == "r" else "win")
            self.status.config(text=f"絕殺！{winner}勝")
        else:
            chk = " · 將軍！" if in_check(self.s, self.s["turn"]) else ""
            who = ("（Qwen 思考中…）" if q else "（電腦思考中…）") if self.engine_turn() else ""
            if q:
                turn = "Qwen（紅方）" if self.s["turn"] == "r" else "你（黑方）"
            self.status.config(text=f"輪到{turn}走{who}{chk}")
        self.draw()
        self.save_state()
        if not self.over and self.engine_turn() and not self.thinking:
            self.thinking = True
            self.root.after(300, self.engine_go)

    def engine_turn(self):
        return (self.mode == "engine" and self.s["turn"] == "b") or (self.mode == "qwen" and self.s["turn"] == "r")

    def qwen_go(self):
        s, box = self.s, {}
        use_engine, recording = self.engine_var.get(), self.recording    # tk 的東西只在主執行緒讀

        def note(text):                  # 背景執行緒不能碰 tk：放進 box，由 poll 在主執行緒顯示
            box["note"] = text

        def work():
            try:
                if self.player is None:
                    from xiangqi_qwen import QwenPlayer
                    self.player = QwenPlayer(self.qwen_engine_depth, status=note)
                    self.player.set_engine(use_engine)
                    note("Qwen 已就緒。")
                if recording and self.player.rec is None:
                    self.player.new_game()
                m, why = self.player.move(s["b"])
                box["m"] = (m[0], m[1], m[2], m[3], s["b"][m[2]][m[3]])
                box["why"] = why
            except Exception as e:  # noqa: BLE001
                box["err"] = f"{type(e).__name__}: {e}"
        threading.Thread(target=work, daemon=True).start()

        def poll():
            if "note" in box:
                self.info.config(text=box.pop("note"))
            if not ("m" in box or "err" in box):
                self.root.after(50, poll)
                return
            self.thinking = False
            if "err" in box:
                self.info.config(text=f"Qwen 出錯：{box['err']}（換個模式或按新局再試）")
                self.status.config(text="Qwen 出錯")
                return
            if s is self.s and self.engine_turn():
                self.do_move(box["m"])
                self.info.config(text=f"Qwen：{self.moves_zh[-1]}　{box['why']}")
            else:
                self.after_move()
        poll()

    def engine_go(self):
        if self.mode == "qwen":
            return self.qwen_go()
        s, box = self.s, {}
        threading.Thread(target=lambda: box.setdefault("m", best(s, self.depth)), daemon=True).start()

        def poll():
            if "m" not in box:
                self.root.after(50, poll)
                return
            self.thinking = False
            if s is self.s and box["m"] and self.engine_turn():   # 期間沒有悔棋 / 新局 / 換模式
                self.do_move(box["m"])
            else:
                self.after_move()
        poll()

    # ---------- 滑鼠 ----------
    def on_click(self, e):
        if self.over or self.thinking or self.engine_turn():
            return
        c, r = round((e.x - M) / S), round((e.y - M) / S)
        if not (0 <= r < 10 and 0 <= c < 9) or abs(e.x - (M + c * S)) > R + 4 or abs(e.y - (M + r * S)) > R + 4:
            return
        if self.mode == "qwen":          # 棋盤翻轉：你執黑在下方
            r, c = 9 - r, 8 - c
        m = next((q for q in self.targets if q[2] == r and q[3] == c), None)
        if m:
            self.do_move(m)
            return
        p = self.s["b"][r][c]
        if p and side_of(p) == self.s["turn"]:
            self.sel = (r, c)
            self.targets = [q for q in legal(self.s) if q[0] == r and q[1] == c]
        else:
            self.sel, self.targets = None, []
        self.draw()
        self.save_state()

    # ---------- 畫面 ----------
    def draw(self):
        cv = self.cv
        cv.delete("all")
        X = lambda c: M + c * S  # noqa: E731
        Y = lambda r: M + r * S  # noqa: E731
        F = self.mode == "qwen"
        PX = (lambda c: M + (8 - c) * S) if F else X     # 棋子位置（翻轉時黑方在下）
        PY = (lambda r: M + (9 - r) * S) if F else Y
        for r in range(10):
            cv.create_line(X(0), Y(r), X(8), Y(r), fill=LINE, width=2)
        for c in range(9):
            if c in (0, 8):
                cv.create_line(X(c), Y(0), X(c), Y(9), fill=LINE, width=2)
            else:
                cv.create_line(X(c), Y(0), X(c), Y(4), fill=LINE, width=2)
                cv.create_line(X(c), Y(5), X(c), Y(9), fill=LINE, width=2)
        for a, b, c2, d in ((0, 3, 2, 5), (0, 5, 2, 3), (7, 3, 9, 5), (7, 5, 9, 3)):
            cv.create_line(X(b), Y(a), X(d), Y(c2), fill=LINE, width=1)
        font_river = ("KaiTi", 24, "bold")
        cv.create_text(X(2), Y(4.5), text="楚 河", fill=LINE, font=font_river)
        cv.create_text(X(6), Y(4.5), text="漢 界", fill=LINE, font=font_river)
        # 路數：上方黑方 1–9（從黑方右邊數），下方紅方 九–一
        for c in range(9):
            cv.create_text(PX(c), H - 18 if F else 18, text=AR[c], fill=LINE, font=("Consolas", 13, "bold"))
            cv.create_text(PX(c), 18 if F else H - 18, text=CN[8 - c], fill=LINE, font=("Microsoft JhengHei UI", 13, "bold"))
        X, Y = PX, PY
        if self.last:
            for r, c in ((self.last[0], self.last[1]), (self.last[2], self.last[3])):
                cv.create_rectangle(X(c) - R - 3, Y(r) - R - 3, X(c) + R + 3, Y(r) + R + 3, outline=HILITE, width=2)
        for r, row in enumerate(self.s["b"]):
            for c, p in enumerate(row):
                if not p:
                    continue
                col = RED if is_red(p) else BLACK
                cv.create_oval(X(c) - R + 2, Y(r) - R + 3, X(c) + R + 2, Y(r) + R + 3, fill="#a8875a", outline="")
                cv.create_oval(X(c) - R, Y(r) - R, X(c) + R, Y(r) + R, fill="#fdf1d8", outline=col, width=2)
                cv.create_oval(X(c) - R + 4, Y(r) - R + 4, X(c) + R - 4, Y(r) + R - 4, outline=col, width=1)
                if self.sel == (r, c):
                    cv.create_oval(X(c) - R - 4, Y(r) - R - 4, X(c) + R + 4, Y(r) + R + 4, outline=HILITE, width=4)
                cv.create_text(X(c), Y(r) + 1, text=NAME[p], fill=col, font=("KaiTi", 22, "bold"))
        for q in self.targets:
            x, y = X(q[3]), Y(q[2])
            cv.create_oval(x - 8, y - 8, x + 8, y + 8, fill=HILITE, outline="white", width=2)

    def save_state(self):
        if not self.state_path:
            return
        data = {"turn": self.s["turn"], "mode": self.mode, "flipped": self.mode == "qwen", "over": self.over, "status": self.status.cget("text"),
                "board": ["".join(p or "." for p in row) for row in self.s["b"]],
                "selected": self.sel, "targets": [code(q) for q in self.targets],
                "moves": self.codes, "moves_zh": self.moves_zh, "time": time.time(),
                # 棋盤畫布左上角在螢幕上的位置（實際像素）和格距：測試腳本用來算每個交叉點該點哪裏
                "canvas": {"x": self.cv.winfo_rootx(), "y": self.cv.winfo_rooty(), "margin": M, "step": S}}
        tmp = Path(self.state_path).with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.state_path)


def main():
    ap = argparse.ArgumentParser(description="象棋測試台（Horizon computer use 測試用）")
    ap.add_argument("--mode", choices=("engine", "duo", "qwen"), default="engine",
                    help="engine：黑方電腦走；duo：雙人；qwen：和本地 Qwen 下（你執黑）")
    ap.add_argument("--qwen-engine-depth", type=int, default=3, help="對 Qwen：參謀引擎往後看幾步（0 = 不給它引擎）")
    ap.add_argument("--state", help="把局面寫進這個 JSON 檔（自動化測試用）")
    ap.add_argument("--depth", type=int, default=2, help="電腦往後算幾步，預設 2")
    a = ap.parse_args()
    try:  # 高 DPI 螢幕上不要被系統放大得模糊
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:  # noqa: BLE001
        pass
    root = tk.Tk()
    App(root, a.mode, a.state, max(1, min(a.depth, 3)), a.qwen_engine_depth)
    root.mainloop()


if __name__ == "__main__":
    main()
