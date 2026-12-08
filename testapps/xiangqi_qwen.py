"""測試台「對 Qwen」模式的 Qwen 一方：不截圖、不點滑鼠，直接把局面和帶提示的走法清單發給 llama-server。

和無界面訓練（xiangqi_train.py）用同一套：安全提示、經驗（L3 索引 / L4 經驗庫）、熟練走法由代碼直接走、
參謀引擎（可關）。和人下的棋照樣記進經驗庫，對手畫像記在「human」名下，和電腦引擎的畫像分開。
"""
import os
import time
from pathlib import Path

import xiangqi_train as T          # 會順帶把 harness / plugins 加進 sys.path
from harness import config as C
from harness.llm import LLM
from harness.runtime import Runtime
from xiangqi_lib import coach as CO
from xiangqi_lib import rules as R
from xiangqi_lib import search as SE

OPPONENT = "human"


class QwenPlayer:
    """Qwen 執紅。所有方法都可能比較慢（啟動伺服器、調模型），測試台在背景執行緒裏呼叫。"""

    def __init__(self, engine_depth=3, temperature=0.3, think="off", status=print):
        self.engine_depth, self.temperature, self.think = engine_depth, temperature, think
        self.use_engine = engine_depth > 0
        cfg = C.load()
        self.llm, self.rt = LLM(cfg), Runtime(cfg)
        self.started = False
        if not self.llm.health()["ok"]:
            status("正在啟動 Qwen（llama-server），第一次大約要一分鐘…")
            self.rt.start(vision=False)
            self.started = True
            for _ in range(240):
                time.sleep(1)
                if self.llm.health()["ok"]:
                    break
            else:
                raise RuntimeError("llama-server 沒有起來")
        self.llm.props(refresh=True)
        self.model = Path(cfg["runtime"]["model"]).name.split("-0000")[0].replace(".gguf", "")
        self.mem = CO.Memory(C.DATA / "xiangqi_memory.db")
        self.index = CO.load_index(self.mem, float(cfg.get("xiangqi", {}).get("l3_mb", 64)))
        self.pool = None
        if engine_depth > 0:
            from multiprocessing import Pool
            self.pool = Pool(max(1, (os.cpu_count() or 2) - 2))
        self.rec = None             # 這一局的記錄（L2）；None = 不記（悔棋以後、換模式以後）
        self.coach = None
        self._make_coach()

    def _engine(self, b, ms):
        return SE.move_scores(b, ms, self.engine_depth, self.pool)

    def _make_coach(self):
        self.coach = CO.Coach(self.index, opponent=OPPONENT, engine=self._engine if self.use_engine and self.pool else None)

    def new_game(self):
        """開始記錄新的一局。"""
        self.end("unfinished", None)
        self._make_coach()
        cond = "play-engine" if self.use_engine else "play"
        self.rec = CO.Recorder(self.mem, self.index, self.model, "play", OPPONENT, cond)

    def set_engine(self, on):
        """中途開關參謀引擎：下一步起生效（記錄的 condition 仍按開局時的設定）。"""
        self.use_engine = bool(on) and self.pool is not None
        if self.coach:
            self.coach.engine = self._engine if self.use_engine else None

    def move(self, b):
        """紅方走一步。返回 (走法, 說明)。"""
        rec = self.rec or CO.Recorder(None, None, self.model, "play", OPPONENT)   # 不記錄時用個空的
        m = self.coach.skill_move(b)
        if m:
            rec.my_move(b, m, "skill", len(R.legal_moves(b, "r")), 0.0)
            return m, "熟練走法（代碼直接走）"
        m, n, dt, note = T.decide(self.llm, b, self.coach, rec, self.think, self.temperature)
        rec.my_move(b, m, "model", n, dt)
        return m, f"{dt:.1f}s" + (f" ·{note.strip()}" if note.strip() else "")

    def opponent_moved(self, after_mine, om, after_reply):
        if self.rec:
            self.rec.opponent_moved(after_mine, om, after_reply)

    def end(self, result, final_b):
        """這一局結束（win / loss / unfinished）；final_b 為 None 時不寫入（例如還沒走過）。"""
        rec, self.rec = self.rec, None
        if rec and rec.moves and final_b is not None:
            rec.finish(result, final_b)

    def close(self, final_b=None):
        self.end("unfinished", final_b)
        if self.pool:
            self.pool.terminate()
        if self.started:
            self.rt.stop()
