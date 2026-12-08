"""象棋無界面訓練：本地 Qwen 和測試台的電腦引擎在程序裏對下，積纍經驗並畫出學習曲線。

不截圖、不點擊、不佔用滑鼠，可以掛在後台跑很多局。Qwen 看到的內容和 xiangqi 工具給的一樣
（文字棋盤 + 帶提示的合法走法清單），只是不經過界面；學到的經驗存在同一個經驗庫，界面對局時直接用得上。

    python testapps/xiangqi_train.py --condition experience --games 20
    python testapps/xiangqi_train.py --condition safety --games 5      # 只有安全提示，不讀寫經驗（對照組）
    python testapps/xiangqi_train.py --condition baseline --games 5    # 什麼提示都沒有（對照組）
    python testapps/xiangqi_train.py --report                          # 只印學習曲線
    python testapps/xiangqi_train.py --train-eval                      # 用 L4 裏的對局訓練全盤評估模型（不用 GPU）
    python testapps/xiangqi_train.py --condition global --games 60     # 經驗 + 全盤評估模型
    python testapps/xiangqi_train.py --condition engine --games 60     # 經驗 + 參謀引擎分數

condition：
  baseline    只有合法走法清單
  safety      加上代碼算的安全提示（吃子、會不會被白吃、將軍、⚔ 連將殺、🎣 誘餌）
  experience  安全提示 + 經驗（★ / ✗ 精確局面、≈★ / ≈✗ 相似局面、對手畫像），熟練走法由代碼直接走、不調模型
  global      experience + 全盤評估模型（每步標「全局 xx%」）；每 --retrain-every 局用新對局重新訓練一次
  engine      experience + 參謀引擎（每步標「引擎 +x」，往後看 --engine-depth 步，多核並行）

經驗分層和界面對局一樣：L2 本局 → 結束後畢業進 L3（記憶體索引，--l3-mb 上限）；原始記錄在 L4（SSD 上的 data/xiangqi_memory.db）。
"""
import argparse
import json
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "plugins"))
sys.path.insert(0, str(ROOT / "testapps"))
from harness import config as C  # noqa: E402
from harness.llm import LLM, LLMError, think_kwargs  # noqa: E402
from harness.runtime import Runtime  # noqa: E402
from xiangqi_lib import coach as CO  # noqa: E402
from xiangqi_lib import evalmodel as EM  # noqa: E402
from xiangqi_lib import rules as R  # noqa: E402
import xiangqi as ENGINE  # noqa: E402  測試台的電腦引擎（和界面對局的對手是同一個）

RESULTS = C.DATA / "logs" / "xiangqi_train.jsonl"
EVAL_PATH = C.DATA / "xiangqi_eval.json"
CONDITIONS = ("baseline", "safety", "experience", "global", "engine")
SYSTEM = ("你在下中國象棋，執紅方（棋盤下方），對手是電腦。每一步從給你的合法走法清單裏選一步，只回答 JSON：{\"choice\": 編號}。"
          "清單上的提示是代碼算出來的，可靠：⚠⚠ 表示走完對手一步就能將死你（絕對別走）；"
          "⚠ 表示走完可能被白吃子（除非有更大的收穫，否則別走）；"
          "「化解威脅」表示這步能救回正被威脅的子；吃子、將軍是機會；★ / ★★ 是過去在這個局面走過、結果好的走法；"
          "✗ 是過去走完就丟過子的走法；≈★ / ≈✗ 是相似局面的經驗；"
          "⚔ 連將殺 / 勝著是直接贏棋的機會（優先走）；🎣 誘餌 / 棄子攻殺是故意送子引對方上當，"
          "要看清單上方的「對手畫像」：這個對手過去常吃誘餌就值得走，不吃就別送。"
          "「全局 xx%」是全盤評估模型估計這步走完後最後贏的機率，看長遠形勢，和眼前的提示一起參考。"
          "「引擎 +x」是參謀引擎往後算幾步的局面分（一個兵 = 1，正數對你有利），「引擎最佳」是它算出最好的一步，"
          "通常可靠，但它看不遠；⚔ 勝著優先。"
          "目標是贏棋：先別白丟子，有機會就吃子、將軍，抓住對手的毛病。")


def decide(llm, b, coach, rec, think, temperature, opts=None):
    """返回 (走法, 選項數, 用時秒, 那一步的提示)。"""
    opts = opts or coach.options(b)
    chk = "⚠ 你正被將軍，清單裏只有能解將的走法。\n" if R.in_check(b, "r") else ""
    text = (f"局面（列 a–i、行 0–9）：\n{R.board_text(b)}\n\n{rec.summary(b)}{chk}{coach.header(b)}"
            f"合法走法 {len(opts)} 個：\n{CO.Coach.listing(opts)}\n\n選一步，只回答 JSON。")
    schema = {"type": "object", "properties": {"choice": {"type": "integer", "minimum": 1, "maximum": len(opts)}},
              "required": ["choice"]}
    body = {"messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": text}],
            "max_tokens": 1500 if think != "off" else 30, "temperature": temperature,
            "chat_template_kwargs": think_kwargs(think),
            "response_format": {"type": "json_schema", "json_schema": {"name": "pick", "schema": schema}},
            "id_slot": 1, "cache_prompt": True}
    t0 = time.time()
    for _ in range(3):
        try:
            r = llm.chat(body, timeout=180)
            k = int(json.loads(r["choices"][0]["message"]["content"] or "{}")["choice"])
            if 1 <= k <= len(opts):
                return opts[k - 1]["move"], len(opts), time.time() - t0, opts[k - 1]["note"]
        except (LLMError, KeyError, ValueError, IndexError, TypeError):
            pass
    o = random.choice(opts)       # 模型三次都沒給出合法編號：隨機一步
    return o["move"], len(opts), time.time() - t0, o["note"]


def explore_pick(opts):
    """探索：在安全的走法（沒有 ⚠ / ✗）裏挑一步，優先挑這個局面從沒試過的。"""
    safe = [o for o in opts if "⚠" not in o["note"] and "✗" not in o["note"]]
    fresh = [o for o in safe if not o["tried"]]
    pool = fresh or safe
    return random.choice(pool) if pool else None


def play_game(llm, cond, mem, index, depth, max_plies, think, temperature, model, idx, explore_open=0.0, explore=0.0,
              evalm=None, engine=None):
    exp = cond in ("experience", "global", "engine")
    opponent = f"engine-d{depth}"
    coach = CO.Coach(index if exp else None, use_safety=cond != "baseline", use_experience=exp, opponent=opponent,
                     evalm=evalm if cond == "global" else None, engine=engine if cond == "engine" else None)
    rec = CO.Recorder(mem if exp else None, index if exp else None, model, "train", opponent, cond)
    b = R.opening_board()
    st = {"llm_calls": 0, "skill_moves": 0, "explore_moves": 0, "tactic_picks": 0, "think_s": 0.0, "blunders": 0}
    result = "unfinished"
    t0 = time.time()
    for ply in range(max_plies // 2):
        if not R.legal_moves(b, "r"):
            result = "loss"     # 象棋：無棋可走的一方輸（將死、困斃都一樣）
            break
        m = coach.skill_move(b)
        opts = None
        rate = explore_open if ply < 8 else explore
        if m:
            src, n_opt, dt = "skill", len(R.legal_moves(b, "r")), 0.0
            st["skill_moves"] += 1
        elif rate and random.random() < rate and (o := explore_pick(opts := coach.options(b))):
            m, src, n_opt, dt = o["move"], "explore", len(opts), 0.0
            st["explore_moves"] += 1
        else:
            m, n_opt, dt, note = decide(llm, b, coach, rec, think, temperature, opts)
            src = "model"
            st["llm_calls"] += 1
            st["think_s"] += dt
            st["tactic_picks"] += ("⚔" in note) or ("🎣" in note)
        rec.my_move(b, m, src, n_opt, dt)
        after = R.apply(b, m)
        if not R.legal_moves(after, "b"):
            result = "win"
            b = after
            break
        bm = ENGINE.best({"b": [row[:] for row in after], "turn": "b"}, depth)
        om = (bm[0], bm[1], bm[2], bm[3])
        nb = R.apply(after, om)
        swing = CO.exchange_swing(b, after, om, nb)
        if swing <= CO.BLUNDER:
            st["blunders"] += 1
        rec.opponent_moved(after, om, nb)
        b = nb
    rec.finish(result, b)
    row = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "condition": cond, "model": model, "game": idx, "result": result,
           "score": CO.game_score(result, CO.material(b)), "final_material": CO.material(b),
           "red_moves": len(rec.moves) // 2 + len(rec.moves) % 2, "secs": round(time.time() - t0, 1),
           "avg_decision_s": round(st["think_s"] / max(1, st["llm_calls"]), 2), "think": think, **st,
           "moves": " ".join(rec.moves)}
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    with open(RESULTS, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def report(block=5):
    if not RESULTS.exists():
        print("還沒有訓練記錄")
        return
    rows = [json.loads(x) for x in RESULTS.read_text(encoding="utf-8").splitlines() if x.strip()]
    for cond in CONDITIONS:
        rs = [r for r in rows if r["condition"] == cond]
        if not rs:
            continue
        print(f"\n== {cond}（{len(rs)} 局）")
        print("局段       贏 輸 和/未完  平均結果  平均子力  丟子/局  模型調用/局  熟練走法/局  探索/局  奇兵/局  每次決策秒")
        for i in range(0, len(rs), block):
            g = rs[i:i + block]
            n = len(g)
            w, lo = sum(r["result"] == "win" for r in g), sum(r["result"] == "loss" for r in g)
            print(f"{i + 1:>3}–{i + n:<4}  {w:>4} {lo:>2} {n - w - lo:>6}   {sum(r['score'] for r in g) / n:>7.2f}  "
                  f"{sum(r['final_material'] for r in g) / n:>+8.1f}  {sum(r['blunders'] for r in g) / n:>6.1f}  "
                  f"{sum(r['llm_calls'] for r in g) / n:>10.1f}  {sum(r['skill_moves'] for r in g) / n:>11.1f}  "
                  f"{sum(r.get('explore_moves', 0) for r in g) / n:>6.1f}  {sum(r.get('tactic_picks', 0) for r in g) / n:>6.1f}  "
                  f"{sum(r['avg_decision_s'] for r in g) / n:>9.2f}")
    db = C.DATA / "xiangqi_memory.db"
    if db.exists():
        mem = CO.Memory(db)
        idx = CO.load_index(mem, 64)
        for opp in sorted(idx.opp):
            print("\n" + (idx.opp_profile(opp) or f"對手 {opp}：資料還不夠").strip())
        used, n_rec, n_pos, _ = idx.usage()
        tags = dict(mem._x("SELECT tag, COUNT(*) FROM steps WHERE tag IS NOT NULL GROUP BY tag").fetchall())
        print(f"L3：約 {used / 1048576:.2f} MB，{n_pos} 個局面、{n_rec} 條相似檢索記錄；勝著 {tags.get('mating', 0)} 步、"
              f"棄子攻殺 {tags.get('sacrifice', 0)} 步")


def _search_label(item):
    """（子進程）紅方走完以後，引擎往深算 LABEL_DEPTH 層的分數（紅方視角）。"""
    k, mv, depth = item
    after = R.apply(CO.board_from_key(k), CO.move_from_code(mv))
    if not R.legal_moves(after, "b"):
        return f"{k}|{mv}", 50000
    return f"{k}|{mv}", -ENGINE.search({"b": [r[:] for r in after], "turn": "b"}, depth, -10 ** 9, 10 ** 9)


def label_positions(mems, depth=4, workers=None):
    """給 L4 裏每個「紅方走完」的局面用引擎深算打分，增量存在 data/xiangqi_search_d{depth}.json（L4）。
    標籤來自本地引擎和 Qwen 自己下的棋，不涉及任何外部模型。"""
    import os
    from multiprocessing import Pool
    path = C.DATA / f"xiangqi_search_d{depth}.json"
    done = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    todo = sorted({(k, mv, depth) for mem in mems for k, mv in mem._x("SELECT key, move FROM steps").fetchall()
                   if f"{k}|{mv}" not in done})
    if todo:
        t0 = time.time()
        with Pool(workers or max(1, (os.cpu_count() or 2) - 2)) as pool:
            done.update(pool.imap_unordered(_search_label, todo, chunksize=8))
        path.write_text(json.dumps(done), encoding="utf-8")
        print(f"引擎深算打分：新增 {len(todo)} 個局面（{depth} 層），{time.time() - t0:.0f}s", flush=True)
    return done


def train_eval(verbose=False, label_depth=4):
    """用 L4 裏所有下完的對局（含上一輪備份的經驗庫）訓練全盤評估模型，驗收後存到 data/xiangqi_eval.json。
    label_depth > 0：訓練目標用引擎深算的分數（每一步各自的分）；0：用整局結果（噪聲大，數據少時學不出來）。"""
    mems = [CO.Memory(p) for p in (C.DATA / "xiangqi_memory.db", C.DATA / "xiangqi_memory.run1.db") if p.exists()]
    labels = label_positions(mems, label_depth) if label_depth else None
    t0 = time.time()
    ds = EM.EvalModel.dataset(mems, labels=labels)
    model = EM.EvalModel.fit_best(ds, target="search" if labels else "result")
    model.save(EVAL_PATH)
    m = model.meta
    print(f"全盤評估模型：{len({s[0] for s in ds})} 局、{len(ds)} 個局面，{time.time() - t0:.0f}s；"
          f"交叉驗證對數損失 {m['cv_logloss']}（只看子力 {m['baseline_logloss']}）→ "
          + ("通過驗收，啟用" if m["useful"] else "沒比只看子力好，不啟用"), flush=True)
    if verbose:
        print("權重最大的特徵：" + "、".join(f"{k} {v:+.2f}" for k, v in model.top_weights(15)))
    return model


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--condition", choices=CONDITIONS, default="experience")
    ap.add_argument("--games", type=int, default=10)
    ap.add_argument("--depth", type=int, default=2, help="電腦引擎往後算幾步（界面測試台預設 2）")
    ap.add_argument("--max-plies", type=int, default=120, help="一局最多多少個半回合，到了按子力折算結果")
    ap.add_argument("--think", default="off", help="Qwen 思考強度：off（預設，最快）/ low / high")
    ap.add_argument("--temperature", type=float, default=0.7)
    ap.add_argument("--l3-mb", type=float, default=64, help="L3 記憶體索引上限（MB）")
    ap.add_argument("--explore-open", type=float, default=0.2, help="experience：前 8 步探索的機率（試沒走過的安全走法）")
    ap.add_argument("--explore", type=float, default=0.05, help="experience：第 9 步起探索的機率")
    ap.add_argument("--retrain-every", type=int, default=20, help="global：每多少局用新對局重新訓練全盤評估模型")
    ap.add_argument("--engine-depth", type=int, default=3, help="engine：參謀引擎在你走完以後再往後看幾個半回合")
    ap.add_argument("--label-depth", type=int, default=4, help="全盤評估模型的訓練目標：引擎往深算幾層打分（0 = 用整局結果）")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--train-eval", action="store_true", help="只訓練全盤評估模型（CPU），存到 data/xiangqi_eval.json")
    a = ap.parse_args()
    if a.report:
        report()
        return
    if a.train_eval:
        train_eval(verbose=True, label_depth=a.label_depth)
        return
    cfg = C.load()
    llm, rt = LLM(cfg), Runtime(cfg)
    started = False
    if not llm.health()["ok"]:
        print("啟動 llama-server（純文字）…", flush=True)
        rt.start(vision=False)
        started = True
        for _ in range(240):
            time.sleep(1)
            if llm.health()["ok"]:
                break
        else:
            sys.exit("llama-server 沒有起來")
    llm.props(refresh=True)
    model = Path(cfg["runtime"]["model"]).name.split("-0000")[0].replace(".gguf", "")
    ex = a.condition in ("experience", "global", "engine")
    mem = CO.Memory(C.DATA / "xiangqi_memory.db") if ex else None
    index = CO.load_index(mem, a.l3_mb) if mem else None
    evalm = None
    engine, pool = None, None
    if a.condition == "engine":
        import os
        from multiprocessing import Pool
        from xiangqi_lib import search as SE
        pool = Pool(max(1, (os.cpu_count() or 2) - 2))
        engine = lambda bb, ms: SE.move_scores(bb, ms, a.engine_depth, pool)  # noqa: E731
    if sys.platform == "win32":                    # 跑訓練時別讓電腦閒置睡眠（合蓋另算，看電源設定）
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)
    if a.condition == "global":
        evalm = CO.load_eval(EVAL_PATH)
        print("全盤評估模型：" + (f"已載入（{evalm.meta.get('trained')} 訓練，{evalm.meta.get('games')} 局）" if evalm
                                   else "沒有通過驗收的模型，這一輪先不用（照樣積纍對局，下次重新訓練時再試）"), flush=True)
    try:
        for i in range(1, a.games + 1):
            if a.condition == "global" and a.retrain_every and i > 1 and (i - 1) % a.retrain_every == 0:
                train_eval(label_depth=a.label_depth)   # 用新積纍的對局重新訓練（CPU），通過驗收才換上
                evalm = CO.load_eval(EVAL_PATH)
            r = play_game(llm, a.condition, mem, index, a.depth, a.max_plies, a.think, a.temperature, model, i,
                          a.explore_open if ex else 0.0, a.explore if ex else 0.0, evalm, engine)
            print(f"[{a.condition}] 第 {i} 局：{r['result']:<10} 結果 {r['score']:.2f}  子力 {r['final_material']:+g}  "
                  f"紅方 {r['red_moves']} 步  丟子 {r['blunders']}  模型 {r['llm_calls']} 次（{r['avg_decision_s']}s/次）  "
                  f"熟練 {r['skill_moves']}  探索 {r['explore_moves']}  奇兵 {r['tactic_picks']}  {r['secs']:.0f}s", flush=True)
    finally:
        if pool:
            pool.terminate()
        if started:
            rt.stop()
    report()


if __name__ == "__main__":
    main()
