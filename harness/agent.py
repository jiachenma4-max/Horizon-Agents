"""智能體主迴圈：組裝 L1 → 預算檢查（必要時壓縮 / 淘汰）→ 流式推理 → 執行工具 → 迴圈。"""
import json
import sys
import threading
import time
import traceback

from .budget import ContextBuilder
from .compactor import Compactor
from .llm import LLMError, think_kwargs
from .tools import ASK_CLOUD_SPEC, CODEX_CREATE_SPEC, TOOL_SPECS, ToolError, Tools


class Busy(Exception):
    pass


class _Skip(Exception):
    pass


class Agent:
    def __init__(self, store, llm, cfg, embedder=None, runtime=None, workspace=None, cloud=None, thermal=None):
        self.store, self.llm, self.cfg = store, llm, cfg
        self.runtime = runtime
        self.workspace, self.cloud, self.thermal = workspace, cloud, thermal
        self.last_vision_use = time.time()
        self.ctx = ContextBuilder(store, llm, cfg)
        self.ctx.workspace = workspace
        self.comp = Compactor(store, llm, self.ctx, cfg)
        from .executor import Executor
        from .plugins import Plugins
        self.executor = Executor(cfg)
        self.plugins = Plugins()
        self.tools = Tools(store, llm, self.ctx, self.comp, cfg, embedder, workspace=workspace, cloud=cloud,
                           executor=self.executor, plugins=self.plugins)
        self.approvals = {}  # id -> {"event", "allow"}
        self.busy = threading.Lock()
        self.stop_event = threading.Event()
        self.last_timings = None
        self.running_session = None
        self.debug = {}  # sid -> 最近一輪每一步的實際請求（調試面板用）
        # 任務進行中的補充：使用者在模型運行時發的消息先排隊，下一步開始前插入對話
        self.inject_lock = threading.Lock()
        self.pending = []          # [{"qid", "text", "images", "now"}]
        self.accepting = False     # 當前這一輪還能不能接收補充（迴圈決定結束時關閉，避免補充丟失）
        self.interrupt = threading.Event()  # 「立即傳送」：中止當前這一步生成，帶上補充重做

    # ---------------- 任務進行中的補充 ----------------
    def inject(self, sid, text, images, now=False):
        """排隊一條補充。返回 qid；這個會話沒有在運行（或這一輪已在收尾）時返回 None，由前端改為正常發送。"""
        with self.inject_lock:
            if not self.accepting or self.running_session != sid:
                return None
            qid = f"q{int(time.time() * 1000)}{len(self.pending)}"
            self.pending.append({"qid": qid, "text": text, "images": images, "now": bool(now)})
        if now:
            self.interrupt.set()
        return qid

    def inject_action(self, sid, qid, action):
        """對還沒插入的補充：now 立即傳送（中止當前這一步）、cancel 取消。返回被操作的項目或 None。"""
        with self.inject_lock:
            if self.running_session != sid:
                return None
            item = next((x for x in self.pending if x["qid"] == qid), None)
            if not item:
                return None
            if action == "cancel":
                self.pending.remove(item)
                if not any(x["now"] for x in self.pending):
                    self.interrupt.clear()
            elif action == "now":
                item["now"] = True
        if action == "now":
            self.interrupt.set()
        return item

    def _drain(self, sid, turn, emit):
        """把排隊的補充寫進對話（當前輪），返回條數。"""
        with self.inject_lock:
            items, self.pending = self.pending, []
            self.interrupt.clear()
        for it in items:
            content = ([{"type": "text", "text": it["text"]}] if it["text"] else []) + it["images"] if it["images"] else it["text"]
            uid = self.store.add_message(sid, turn, "user", content, meta={"inject": True, **({"now": True} if it["now"] else {})})
            emit({"type": "injected", "qid": it["qid"], "id": uid, "text": it["text"], "now": it["now"]})
        return len(items)

    def _record(self, sid, turn, step, body, stats):
        def slim(m):
            m = dict(m)
            c = m.get("content")
            if isinstance(c, list):
                m["content"] = [p if p.get("type") != "image_url" else {"type": "image_url", "image_url": "<圖片 base64 已省略>"} for p in c]
            m["_chars"] = len(c) if isinstance(c, str) else sum(len(p.get("text", "")) for p in c or [] if isinstance(p, dict))
            return m
        steps = self.debug.setdefault(sid, [])
        if steps and steps[-1]["turn"] != turn:
            steps.clear()
        params = {k: v for k, v in body.items() if k not in ("messages", "tools")}
        rec = {"turn": turn, "step": step, "at": time.time(), "stats": stats, "params": params,
               "messages": [slim(m) for m in body["messages"]], "_body": body, "timings": None}
        steps.append(rec)
        return rec

    def stop(self):
        self.stop_event.set()
        for a in list(self.approvals.values()):
            a["event"].set()

    def tool_specs(self, session):
        """順序固定（內建 → 本機執行 → 上網 → 雲端 → 外掛），工具定義在提示詞最前面，順序穩定前綴快取才能命中。
        雲端工具只在有通過預檢的服務、且會話不是「僅本地」時出現；「僅本地」也不給上網工具。"""
        from .tools import EXEC_SPECS, WEB_FETCH_SPEC, WEB_SEARCH_SPEC
        specs = list(TOOL_SPECS)
        if self.cfg.get("exec", {}).get("enabled", True):
            specs += EXEC_SPECS
        st = self.store.get_session(session["id"])["state"]
        local_only = st.get("local_only")
        web = self.cfg.get("web", {})
        if not local_only and web.get("enabled", True):
            specs.append(WEB_FETCH_SPEC)
            if self.tools.search_backend():
                specs.append(WEB_SEARCH_SPEC)
        if self.cloud and not local_only:
            ready = self.cloud.ready_names()
            if ready:
                specs.append(ASK_CLOUD_SPEC)
            if "codex" in ready:
                specs.append(CODEX_CREATE_SPEC)
        if self.cfg.get("browser", {}).get("enabled"):
            from .tools import BROWSER_SPEC
            specs.append(BROWSER_SPEC)
        comp = self.cfg.get("computer", {})
        if comp.get("enabled") and sys.platform == "win32":
            from .tools import computer_spec
            specs.append(computer_spec(comp.get("coords", "norm1000")))
        return specs + self.plugins.specs()

    # ---------------- 雲端調用的使用者確認 ----------------
    def _make_approver(self, sid, emit):
        def approve(label, model, text, findings, kind="cloud", key=None):
            """kind：cloud 雲端調用 / exec 本機執行 / web 上網 / plugin 外掛工具。
            「本會話都允許」按 key（預設 = kind）分開記：允許了執行命令，不代表也允許上網。"""
            key = key or kind
            st = self.store.get_session(sid)["state"]
            if st.get("perm_mode") == "auto":  # 全自動模式：不問，直接放行（攔截清單在更前面已經擋掉）
                return True
            if kind == "cloud" and (not self.cfg.get("cloud", {}).get("confirm_each_call", True) or st.get("cloud_auto_approve")):
                return True
            if (st.get("auto_approve") or {}).get(key):
                return True
            aid = f"ap{int(time.time() * 1000)}"
            ev = threading.Event()
            self.approvals[aid] = {"event": ev, "allow": False, "remember": False, "sid": sid, "kind": kind}
            emit({"type": "approval", "id": aid, "kind": kind, "provider": label, "model": model, "text": text[:8000],
                  "chars": len(text), "findings": findings})
            ev.wait(timeout=300)
            a = self.approvals.pop(aid, {})
            if a.get("allow") and a.get("remember"):
                st = self.store.get_session(sid)["state"]
                if kind == "cloud":
                    st["cloud_auto_approve"] = True
                else:
                    st.setdefault("auto_approve", {})[key] = True
                self.store.update_session(sid, state=st)
            emit({"type": "approval_done", "id": aid, "allow": bool(a.get("allow"))})
            return bool(a.get("allow"))
        return approve

    def resolve_approval(self, aid, allow, remember=False, mode=None, feedback=None):
        a = self.approvals.get(aid)
        if not a:
            return False
        a["allow"], a["remember"] = bool(allow), bool(remember)
        a["mode"], a["feedback"] = mode, feedback
        a["event"].set()
        return True

    # ---------------- 權限模式：手動 / 全自動 / 規劃 ----------------
    def set_mode(self, sid, mode, emit=None):
        """切換會話的權限模式。切到全自動時，這個會話正在等確認的卡片（計劃卡片除外）一併放行。"""
        from .tools import PERM_MODES
        if mode not in PERM_MODES:
            raise ValueError(f"未知的模式：{mode}")
        s = self.store.get_session(sid)
        if not s:
            raise ValueError("會話不存在")
        st = s["state"]
        st["perm_mode"] = mode
        self.store.update_session(sid, state=st)
        if mode == "auto":
            for aid, a in list(self.approvals.items()):
                if a.get("sid") == sid and a.get("kind") != "plan":
                    self.resolve_approval(aid, True)
        if emit:
            emit({"type": "mode", "mode": mode})
        return mode

    def _make_plan_gate(self, sid, emit):
        def gate(plan):
            """規劃模式的 exit_plan_mode：把計劃交給使用者，等批准（批准時選擇接下來用全自動還是手動）。"""
            aid = f"pl{int(time.time() * 1000)}"
            ev = threading.Event()
            self.approvals[aid] = {"event": ev, "allow": False, "remember": False, "sid": sid, "kind": "plan"}
            emit({"type": "approval", "id": aid, "kind": "plan", "provider": "計劃", "model": "", "text": plan[:20000],
                  "chars": len(plan), "findings": {}})
            ev.wait(timeout=3600)  # 計劃要讀，等久一點
            a = self.approvals.pop(aid, {})
            if self.stop_event.is_set() or not ev.is_set():
                emit({"type": "approval_done", "id": aid, "allow": False})
                return {"decision": "none"}
            mode = a.get("mode") if a.get("mode") in ("auto", "ask") else "ask"
            if a.get("allow"):
                self.set_mode(sid, mode, emit)
                emit({"type": "approval_done", "id": aid, "allow": True, "mode": mode})
                return {"decision": mode, "feedback": a.get("feedback")}
            emit({"type": "approval_done", "id": aid, "allow": False})
            return {"decision": "revise", "feedback": a.get("feedback")}
        return gate

    MODE_NOTES = {
        "auto": ("[Harness] 目前是「全自動模式」：使用者授權你不經確認直接動手，命令、改檔、上網、外掛都會自動放行"
                 "（格式化、關機這類不可挽回的操作仍會被攔截）。自主把任務做完：小的選擇用合理的預設，不要停下來徵求同意；"
                 "只有真正缺少關鍵資訊，或操作有明顯風險（刪除大量資料、對外發送內容）時才停下來問。"),
        "plan": ("[Harness] 目前是「規劃模式」：先探索、再提計劃，使用者批准之前不要修改任何東西。"
                 "可以讀檔、搜尋、讀文件、上網查資料、跑唯讀命令（ls、Get-Content、git status / diff / log），"
                 "筆記可以寫在你的工作區 notes/；不能改使用者的檔案、不能執行程式、不能操作視窗、不能調用外掛。"
                 "弄清楚以後用 exit_plan_mode 提交一份具體的計劃（做什麼、改哪些檔案、怎麼改、怎麼驗證），等使用者批准。"
                 "如果使用者只是問問題、不需要動手，直接回答即可，不用提交計劃。"),
    }

    def _mode_note(self, sid):
        """當前模式的提示，附在對話末尾（不放系統提示：放那裏一切換模式整段 KV 快取就失效）。"""
        mode = self.store.get_session(sid)["state"].get("perm_mode")
        text = self.MODE_NOTES.get(mode)
        return [{"role": "system", "content": text}] if text else []

    # ---------------- 溫度守護 ----------------
    def _thermal_wait(self, sid, emit):
        t = self.thermal
        if not t or not t.tcfg().get("enabled", True):
            return
        hot = t.hot() or (["gpu"] if t.critical() else [])
        if not hot:
            return
        s = self.store.get_session(sid)
        self.store.save_state(sid, "thermal-auto", {"plan": s["state"].get("plan", []), "notes": s["state"].get("notes", ""),
                                                    "turn": self.store.max_turn(sid)})
        t.paused = True
        emit({"type": "notice", "text": f"溫度守護：{t.describe(hot)}，暫停推理降溫（任務狀態已自動保存）…"})
        t0 = time.time()
        while not self.stop_event.is_set() and not t.cooled():
            time.sleep(3)
        t.paused = False
        if not self.stop_event.is_set():
            emit({"type": "notice", "text": f"溫度已回落（等待 {int(time.time() - t0)} 秒），繼續任務"})

    # ---------------- 視覺模組按需載入 ----------------
    def switch_vision(self, on, emit=None):
        """帶 / 不帶 mmproj 重啟 llama-server。先保存主槽位的 KV 快取，重啟後恢復，避免整段重新預填。"""
        if not self.runtime:
            raise LLMError("harness 沒有管理 llama-server，無法切換視覺模組")
        t0 = time.time()
        saved = False
        try:
            self.llm.slot_action("save", "_vision_switch.bin", slot=0)
            saved = True
        except LLMError:
            pass
        self.runtime.stop()
        time.sleep(1.5)
        self.runtime.start(vision=on)
        for _ in range(180):
            time.sleep(1)
            if self.llm.health()["ok"]:
                break
            if self.runtime.exited_with_error() is not None:
                raise LLMError("llama-server 重啟失敗，請查看日誌")
        else:
            raise LLMError("llama-server 重啟超時")
        self.llm.props(refresh=True)
        restored = False
        if saved:
            try:
                self.llm.slot_action("restore", "_vision_switch.bin", slot=0)
                restored = True
            except LLMError:
                pass
        self.last_vision_use = time.time()
        msg = f"視覺模組已{'載入' if on else '卸載'}（{time.time() - t0:.0f}s{'，KV 快取已恢復' if restored else ''}）"
        if emit:
            emit({"type": "notice", "text": msg})
        print(msg)
        return msg

    def ensure_vision(self, emit):
        if self.llm.vision_loaded():
            self.last_vision_use = time.time()
            return
        if not self.cfg["runtime"].get("use_vision"):
            raise LLMError("視覺模組未啟用（config.json runtime.use_vision）")
        emit({"type": "notice", "text": "本輪有圖片，正在載入視覺模組（約 10–20 秒）…"})
        self.switch_vision(True, emit)

    # ---------------- 預算守門 ----------------
    def _fit(self, session, recall_query, emit, tools=TOOL_SPECS):
        api, stats, _ = self.ctx.build(session, tools, recall_query)
        if not self.ctx.over_trigger(stats) and not self.ctx.over_hard(stats):
            return api, stats
        # 1) 先把舊的大段工具輸出換成存根（最便宜，不需要調模型）
        r = self.comp.evict_tool_results(session, include_current=False)
        if r["evicted"]:
            emit({"type": "notice", "text": f"Harness：移出 {r['evicted']} 段舊工具輸出（約 {r['freed']} tokens）到 L2"})
            api, stats, _ = self.ctx.build(session, tools, recall_query)
        # 2) 壓縮最舊輪次，目標把歷史降到歷史預算的一半
        if self.ctx.over_trigger(stats) or self.ctx.over_hard(stats):
            need = stats["history_tokens"] - int(stats["history_budget"] * 0.5)
            self.comp.compact(session, need_tokens=max(need, 1), emit=emit)
            api, stats, _ = self.ctx.build(session, tools, recall_query)
        # 3) 還不夠：當前輪的工具輸出也換存根
        if self.ctx.over_hard(stats):
            r = self.comp.evict_tool_results(session, min_tokens=200, include_current=True)
            if r["evicted"]:
                emit({"type": "notice", "text": f"Harness：當前輪 {r['evicted']} 段工具輸出移入 L2"})
            api, stats, _ = self.ctx.build(session, tools, recall_query)
        if self.ctx.over_hard(stats):
            raise LLMError(f"上下文 {stats['total']} tokens 超過 L1 預算 {stats['l1_limit']}，且已無可壓縮內容。"
                           f"請調高 L1 預算，或縮短輸入。")
        return api, stats

    # ---------------- 一輪對話 ----------------
    def _auto_title(self, sid, text, emit):
        """第一輪結束後讓模型起一個簡短標題（走輔助槽位，不影響主對話快取）。"""
        msgs = self.store.messages(sid)
        reply = next((m["content"] for m in reversed(msgs) if m["role"] == "assistant" and m["content"]), "") or ""
        # 判斷使用者寫的是繁體、簡體還是英文，明確告訴模型（否則它常常默認用簡體）
        trad = set("這個們說對會為來時還後點經過裏體學應該讓與從現實見長問題記憶資料檔設畫兩張貓")
        simp = set("这个们说对会为来时还后点经过里体学应该让与从现实见长问题记忆资料档设画两张猫")
        nt, ns = sum(c in trad for c in text), sum(c in simp for c in text)
        lang = "繁體中文" if nt > ns else "简体中文" if ns > nt else ("English" if text.isascii() else "跟使用者相同的語言")
        prompt = ("為下面這段對話起一個簡短的標題，像資料夾名一樣：不超過 14 個字，名詞短語，不要標點、引號、表情，"
                  f"不要「關於」「討論」這類虛詞。標題必須使用{lang}。只輸出標題本身。\n\n"
                  f"使用者：{text[:600]}\n\n助手：{reply[:400]}")
        try:
            r = self.llm.chat({"messages": [{"role": "user", "content": prompt}], "max_tokens": 32, "temperature": 0.3,
                               "chat_template_kwargs": think_kwargs("off"), "cache_prompt": False, "id_slot": 1}, timeout=60)
            title = (r["choices"][0]["message"].get("content") or "").strip().splitlines()[0]
        except (LLMError, KeyError, IndexError):
            return
        title = title.strip(" \"'“”「」『』《》#*：:。.").replace("標題", "").strip()[:24]
        if title:
            self.store.update_session(sid, title=title)
            emit({"type": "title", "title": title})

    def run_turn(self, sid, text, images, emit):
        if not self.busy.acquire(blocking=False):
            raise Busy("模型正在處理另一個請求")
        self.stop_event.clear()
        with self.inject_lock:
            self.running_session = sid
            self.pending, self.accepting = [], True
            self.interrupt.clear()
        try:
            first = self.store.max_turn(sid) == 0
            self._turn(sid, text, images, emit)
            if first and not self.stop_event.is_set():
                self._auto_title(sid, text or "（圖片）", emit)
        except LLMError as e:
            emit({"type": "error", "text": str(e)})
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            emit({"type": "error", "text": f"{type(e).__name__}: {e}"})
        finally:
            try:
                self.tools.computer_release()  # 借用的滑鼠鍵盤：這一輪不管怎麼結束都要還給使用者
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            with self.inject_lock:
                left, self.pending, self.accepting = self.pending, [], False
                self.running_session = None
                self.interrupt.clear()
            if left:  # 停止 / 出錯 / 達到步數上限時還沒插入的補充：退回輸入框，不丟失
                emit({"type": "inject_dropped", "items": [{"qid": x["qid"], "text": x["text"]} for x in left]})
            self.busy.release()
            emit({"type": "done"})

    def _turn(self, sid, text, images, emit):
        session = self.store.get_session(sid)
        if not session:
            raise LLMError("會話不存在")
        turn = self.store.max_turn(sid) + 1
        if images:
            content = ([{"type": "text", "text": text}] if text else []) + images
        else:
            content = text
        uid = self.store.add_message(sid, turn, "user", content)
        emit({"type": "user_saved", "id": uid, "turn": turn})
        if session["title"] in ("新對話", "") and text:
            title = text.strip().splitlines()[0][:28]
            self.store.update_session(sid, title=title)
            emit({"type": "title", "title": title})

        gen = self.cfg["generation"]
        recall_query = text
        if self.workspace:
            self.workspace.sync(session)
        self.tools.emit = emit
        self.tools.approver = self._make_approver(sid, emit)
        self.tools.plan_gate = self._make_plan_gate(sid, emit)
        self.tools.computer_reset()  # 使用者發了新消息：解除桌面操作的緊急停止
        stop_ev, intr_ev = self.stop_event, self.interrupt

        class _ToolStop:  # 長任務（doc_digest）：使用者停止或「立即傳送」補充時中斷
            @staticmethod
            def is_set():
                return stop_ev.is_set() or intr_ev.is_set()

        self.tools.stop = _ToolStop
        self.tools.between = lambda: self._thermal_wait(sid, emit)
        changed, errs = self.plugins.refresh()  # 外掛檔改過就重新載入
        for e in errs:
            emit({"type": "notice", "text": f"外掛載入失敗（已跳過）：{e}"})
        if changed and self.plugins.tools:
            emit({"type": "notice", "text": "外掛工具：" + "、".join(self.plugins.tools)})
        tools = self.tool_specs(session)
        max_steps = int(gen.get("max_steps", 150))
        think_cap = self.ctx.effort_profile()["think_cap_tokens"]  # 按思考強度：極高 3 萬，其他 1 萬
        think_retry = 0  # 同一步因為思考失控重做的次數
        # 操作電腦時（上一步用了 computer / browser）思考上限更緊：每一步只是看截圖、決定下一個動作，
        # 實測不設限時一步常想 2000–6000 tokens（30–90 秒），大半時間花在反覆重新分析
        desk_cap = desk_cap0 = int(self.cfg.get("computer", {}).get("think_cap_tokens", 3000) or 0)
        desk_mode = False
        step = -1
        while step + 1 < max_steps:
            step += 1
            self._thermal_wait(sid, emit)
            if self.stop_event.is_set():
                emit({"type": "notice", "text": "已停止"})
                return
            if self._drain(sid, turn, emit):
                max_steps = max(max_steps, step + 8)  # 補充可能帶來新工作，給足步數
            api, stats = self._fit(session, recall_query, emit, tools)
            has_img = any(isinstance(m.get("content"), list) and any(p.get("type") == "image_url" for p in m["content"])
                          for m in api)
            if has_img:
                if not self.llm.vision_loaded():
                    self.ensure_vision(emit)
                    api, stats = self._fit(session, recall_query, emit, tools)
                self.last_vision_use = time.time()
            emit({"type": "context", "stats": stats})
            effort = gen.get("reasoning_effort")
            cap = min(think_cap or desk_cap, desk_cap) if (desk_mode and desk_cap) else think_cap
            api = api + self._mode_note(sid)  # 模式每一步重新讀：使用者可以在任務中途切換
            if think_retry:
                # 上一次這一步思考失控被中止：在對話末尾附一句提示再做（附在末尾不影響前面的 KV 快取）；
                # 連續兩次失控才降低思考強度（改強度會讓整段重新預填，所以放在最後手段）
                api = api + [{"role": "system", "content":
                              f"[Harness] 你上一次在這一步思考超過 {cap or stats['max_tokens']} tokens 仍沒有產出，已被中止。"
                              "這次不要長篇推演：根據已有資訊直接行動（調用工具或回答），思考控制在幾段之內。"}]
                if think_retry >= 2 and effort in ("xhigh", "high"):
                    effort = "low"
            body = {
                "messages": api,
                "tools": tools,
                "max_tokens": stats["max_tokens"],
                "temperature": gen.get("temperature", 1.0),
                "top_p": gen.get("top_p", 0.95),
                "top_k": gen.get("top_k", 20),
                "cache_prompt": True,
                "parallel_tool_calls": True,
                "chat_template_kwargs": think_kwargs(effort, preserve=self.ctx.preserve_thinking),
                "id_slot": 0,
            }
            emit({"type": "step_start", "step": step + 1})
            # 調試記錄裏附上這一步的思考強度和思考上限（思考上限由 Harness 執行，不在發給模型的請求裏）
            rec = self._record(sid, turn, step + 1, body, {**stats, "effort": effort, "think_cap": cap})
            t0 = time.time()
            info = None
            first_tok = None
            think_start = think_end = None
            thermal = self.thermal
            user_stop = self.stop_event
            interrupt = self.interrupt
            runaway = [False]  # 思考超過 think_cap 還沒有任何回答 / 工具調用

            class _Stop:  # 使用者按停止、「立即傳送」補充、思考失控，或 GPU 溫度超過警戒值 +8°C，都會中止這一步
                @staticmethod
                def is_set():
                    return (user_stop.is_set() or interrupt.is_set() or runaway[0]
                            or bool(thermal and thermal.tcfg().get("enabled", True) and thermal.critical()))

            n_think, answered = 0, False
            for ev, data in self.llm.chat_stream(body, _Stop):
                if ev in ("reasoning", "text") and first_tok is None:
                    first_tok = time.time() - t0
                if ev == "reasoning":
                    think_start = think_start or time.time()
                    n_think += 1  # llama-server 流式每個片段約一個 token
                    if cap and n_think > cap and not answered:
                        runaway[0] = True
                    emit({"type": "reasoning", "delta": data})
                else:
                    if think_start and not think_end:
                        think_end = time.time()
                    if ev == "text":
                        answered = answered or bool(data.strip())
                        emit({"type": "text", "delta": data})
                    elif ev == "tool_delta":
                        answered = True
                        emit({"type": "tool_pending", "name": data})
                    elif ev == "done":
                        info = data
            timings = info.get("timings") or {}
            rec["timings"] = timings
            empty_length = (info["finish_reason"] == "length" and not (info["content"] or "").strip()
                            and not info["tool_calls"])
            if not self.stop_event.is_set() and not self.interrupt.is_set() and (
                    (info["finish_reason"] == "stopped" and runaway[0]) or empty_length):
                # 思考失控：一直想、沒有任何產出。丟棄這一步，帶提示重做（最多 3 次）
                think_retry += 1
                secs = int(time.time() - t0)
                emit({"type": "step_discard"})
                if think_retry > 3:
                    raise LLMError(f"模型連續 3 次思考失控（每次約 {secs} 秒仍沒有產出），已停止。可以把思考強度調低後回覆「繼續」。")
                emit({"type": "notice", "text": f"思考失控：想了 {n_think} tokens（{secs} 秒）仍沒有產出，已中止這一步並提示模型直接行動"
                                                + ("，同時降低思考強度" if think_retry >= 2 else "")})
                step -= 1  # 重做不算步數
                continue
            think_retry = 0
            if info["finish_reason"] == "stopped" and not self.stop_event.is_set() and self.interrupt.is_set():
                # 「立即傳送」：丟棄這一步的半截輸出，下一步開始時插入補充，帶著補充重做
                emit({"type": "notice", "text": "收到立即補充：中止這一步，帶上補充重新開始"})
                emit({"type": "step_discard"})
                continue
            if info["finish_reason"] == "stopped" and not self.stop_event.is_set():
                # 溫度過高中止：丟棄這一步的半截輸出，降溫後重做這一步
                emit({"type": "notice", "text": "GPU 溫度過高，已中止這一步生成，降溫後重做"})
                emit({"type": "step_discard"})
                self._thermal_wait(sid, emit)
                continue
            meta = {"timings": timings, "elapsed": round(time.time() - t0, 2), "ttft": round(first_tok or 0, 2),
                    "finish": info["finish_reason"]}
            if think_start:
                meta["think_s"] = round((think_end or time.time()) - think_start)
            self.last_timings = {**timings, "elapsed": meta["elapsed"]}
            self.store.add_message(sid, turn, "assistant", info["content"], reasoning=info["reasoning"] or None,
                                   tool_calls=info["tool_calls"] or None, meta=meta)
            emit({"type": "assistant_done", "timings": timings, "elapsed": meta["elapsed"], "ttft": meta["ttft"],
                  "finish": info["finish_reason"], "usage": info.get("usage")})
            if info["finish_reason"] == "stopped":
                emit({"type": "notice", "text": "已停止"})
                return
            if info["finish_reason"] == "length":
                emit({"type": "notice", "text": f"輸出達到上限 {stats['max_tokens']} tokens 被截斷（可在設定調高「輸出預留」，或降低思考強度）"})
            if not info["tool_calls"]:
                with self.inject_lock:
                    if not self.pending:
                        self.accepting = False  # 從這裏起新的補充不再排隊，前端會改為開新一輪
                        return
                continue  # 模型本來要結束，但使用者剛補充了內容：插入補充，接著做
            new_images = []
            names = [c["function"]["name"] for c in info["tool_calls"]]
            desk_plugins = [self.plugins.get(n) for n in names if self.plugins.has(n) and self.plugins.get(n).get("desk")]
            desk_mode = any(n in ("computer", "browser") for n in names) or bool(desk_plugins)
            # 外掛可以要求更緊的上限（例如「從清單裏選一步」的工具），取最緊的那個
            desk_cap = min([desk_cap0] + [p["think_cap"] for p in desk_plugins if p.get("think_cap")]) if desk_cap0 else 0
            for call in info["tool_calls"]:
                name = call["function"]["name"]
                raw = call["function"]["arguments"] or "{}"
                emit({"type": "tool_start", "id": call["id"], "name": name, "args": raw})
                t1 = time.time()
                ok, extra = True, {}
                try:
                    if self.interrupt.is_set():
                        # 使用者「立即傳送」了補充：同一批裏還沒開始的工具先不執行，讓模型看完補充再決定
                        ok, result = False, "（未執行：使用者剛插入了一條優先補充，請先看補充，再決定是否還需要執行這個工具）"
                        raise _Skip()
                    args = json.loads(raw) if isinstance(raw, str) else raw
                    result, extra = self.tools.run(session, name, args, turn)
                except _Skip:
                    pass
                except json.JSONDecodeError as e:
                    ok, result = False, f"錯誤：參數不是合法 JSON（{e}）"
                except ToolError as e:
                    ok, result = False, f"錯誤：{e}"
                except TypeError as e:
                    ok, result = False, f"錯誤：參數不對（{e}）"
                except Exception as e:  # noqa: BLE001
                    traceback.print_exc()
                    ok, result = False, f"錯誤：{type(e).__name__}: {e}"
                mid = self.store.add_message(sid, turn, "tool", result, tool_call_id=call["id"], name=name,
                                             meta={"ok": ok, "ms": int((time.time() - t1) * 1000), **({"l2_id": extra["l2_id"]} if extra.get("l2_id") else {}),
                                                   **({"artifacts": extra["artifacts"]} if extra.get("artifacts") else {})})
                if extra.get("collapse"):
                    # 工具說一段完整的工作做完了（例如下完一局棋）：這個工具之前的輸出各收成一行、全文進 L2，
                    # 這一次的結果保留。做的過程中不清理，模型看得到完整的前後關聯
                    r = self.comp.collapse_tool_results(session, name, keep_ids={mid}, title=extra["collapse"].get("title"))
                    if r["collapsed"]:
                        emit({"type": "notice", "text": f"Harness：{extra['collapse'].get('label') or name + ' 告一段落'}，"
                                                        f"收起之前 {r['collapsed']} 段輸出（約 {r['freed']} tokens）到 L2"})
                ev = {"type": "tool_end", "id": call["id"], "name": name, "ok": ok, "result": result[:6000],
                      "ms": int((time.time() - t1) * 1000)}
                if "plan" in extra:
                    ev["plan"] = extra["plan"]
                if "compact" in extra:
                    ev["compact"] = extra["compact"]
                if extra.get("artifacts"):
                    ev["artifacts"] = extra["artifacts"]
                emit(ev)
                new_images += extra.get("images", [])
            if new_images:
                screen = all(p.get("screen") for p in new_images)
                self.store.add_message(sid, turn, "user", [{"type": "text", "text": "[computer 截圖]" if screen else "[view_image 載入的圖片]"}]
                                       + new_images, meta={"auto": True, **({"screen": True} if screen else {})})
            if self.stop_event.is_set():
                emit({"type": "notice", "text": "已停止"})
                return
        emit({"type": "notice", "text": f"已達單輪最大步數 {max_steps}，暫停。回覆「繼續」可接著做。"})
