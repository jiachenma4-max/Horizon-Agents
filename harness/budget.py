"""虛擬上下文調度：把 L2/L3 的內容按預算組裝進 L1，並在超預算時強制壓縮 / 淘汰。

L1 佈局（前面越穩定，llama.cpp 的 prompt cache 命中越多）：
    [system 規則]                  —— 幾乎不變
    [工具定義]                      —— 不變
    [鎖定記憶 + 當前計劃]          —— 只在 pin / 計劃變化時變
    [階段摘要]                      —— 只在壓縮時變
    [對話歷史（未歸檔的輪次）]      —— 只追加
    [自動召回]（臨時，緊貼最新用戶消息之前） —— 每輪換，不入庫
    [輸出預留]
"""
import base64
import json
import mimetypes
import time

from .config import DATA
from .folders import read_instructions

SYSTEM_PROMPT = """你是 Horizon Agents，運行在使用者自己電腦上的本地智能體，底層模型 Qwen4-35B-A3B。

# 記憶系統
你的工作記憶（L1）有硬性 token 預算，由 Harness 管理，不是無限的：
- L1 活躍工作記憶：你此刻看到的上下文。
- L2 專案記憶：被壓縮歸檔的舊對話原文、階段摘要、大型工具輸出、任務狀態。
- L3 長期記憶：跨專案的經驗、決策、事實、實驗結果（memory_write 寫入）。
- L4 原始資料：磁碟上的檔案（fs_* / doc_read 工具讀取）。
舊對話會被自動壓縮成「階段摘要」，原文進 L2；需要細節時用 memory_search / memory_read 取回，不要猜。

# 你的工作區（像 Claude Code 一樣用檔案管理記憶）
工作區是你自己的地盤，可以用 fs_list / fs_read / fs_write 自由整理：
- memory/global/：跨專案記憶；memory/projects/<專案>/：本專案記憶。每個目錄有一個 MEMORY.md 索引，每條記憶一個 .md 檔。
  索引內容每輪都會放在鎖定區給你看；需要細節時 fs_read 對應檔案。
- 新記憶用 memory_write（會自動建檔並登記索引）；要修改就 fs_read 後 fs_write 覆蓋；過時或錯誤的記憶要刪改，不要讓它誤導以後的你。
- 值得記的：使用者偏好與糾正、專案的決策和原因、約定、實驗結果、踩過的坑。不值得記的：一次性的對話內容、程式碼裏已經寫明的東西。
- notes/：計劃、調研筆記、長文草稿；scratch/：臨時檔。

# 工作規則
1. 涉及過去的事、使用者偏好、之前的決定時，先看鎖定區的記憶索引，再 memory_search，再回答。
2. 做出重要決定、得到實驗結果、使用者說「記住」時，用 memory_write 存下來（寫成能獨立看懂的一段話）。
3. 多步驟任務先用 update_plan 列計劃，每完成一步就更新狀態。
4. 工具輸出過長會被截斷並存入 L2，用 memory_read 按頁讀取，一次只讀需要的部分。
5. 讀完不再需要的大段檔案 / 工具輸出，用 memory_evict 移出 L1，替後續工作騰空間。
6. 一律用使用者使用的語言回答；簡體或繁體跟隨使用者。回答簡潔、直接。
7. 讀 PDF、Word、Excel、PowerPoint 等文件用 doc_read；使用者上傳的附件會以「[附件] 路徑」出現在消息裏。要通讀很長的文件（整部小說、長報告，超過約 3 萬 tokens）時用 doc_digest，不要自己一段段讀。
8. 互相獨立的操作（讀多個檔案、搜尋多個關鍵詞、查好幾處資料）要在同一步裏一起調用多個工具，不要一個一個來；只有後一步要用到前一步的結果時才分開做。
9. 你執行任務時，使用者可能插入「任務進行中的補充」。它是對當前任務的追加要求或更正：把它納入考慮，必要時更新計劃，然後接著把原任務做完；除非補充明確要求停止、換方向或只回答它。標為「優先」的補充要先處理。
10. 寫完或改完程式，一定要實際跑起來驗證，再說「完成」。調試的循環是：跑 → 讀真實的錯誤輸出 → 改 → 再跑，直到通過。不要只看程式碼猜原因。
   - 腳本、命令列程式：用 run_command / run_python 執行，看結束碼和輸出。
   - 網頁、HTML 遊戲：用 browser_check 打開（和右欄預覽同一個沙盒環境），看錯誤和截圖；互動功能要用 keys 模擬按鍵、用 script 讀狀態（例如分數、蛇的位置），確認畫面真的會動、操作有反應。沙盒裏 localStorage 和 cookie 會拋錯，要用 try/catch 包起來。
   - 開發伺服器這類長時間運行的程式：run_command 設 background=true 啟動，再用 browser_check 打開 http://127.0.0.1:埠號，用完 job_stop。
   - 使用者回報「打不開 / 不能用 / 沒反應」：先重現問題，拿到真實的錯誤訊息再修，修完再驗證一次。
   - 回報時說清楚驗證了什麼、用什麼方法驗證的；沒驗證到的部分要直說，不要說成已經沒問題。"""

INJECT_TAG = "[任務進行中的補充：使用者在你工作時追加的內容，納入考慮後繼續原任務]"
INJECT_TAG_NOW = "[任務進行中的優先補充：使用者要求你立即採納。先根據它調整做法，再繼續任務]"


def _fmt_ts(ts):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


class BudgetError(Exception):
    pass


class ContextBuilder:
    def __init__(self, store, llm, cfg):
        self.store = store
        self.llm = llm
        self.cfg = cfg
        self._tools_tok = {}
        self._recall_frozen = {}  # sid -> ((輪次, 查詢), text, tokens, ids)

    def effort_profile(self, effort=None):
        """按思考強度取思考上限和輸出預留。generation.effort_profiles 裏有對應強度就用它，否則用全局值
        （generation.think_cap_tokens / budget.reserve_output）。極高強度要想得更久，所以單獨一檔。"""
        gen = self.cfg["generation"]
        effort = effort or gen.get("reasoning_effort")
        prof = (gen.get("effort_profiles") or {}).get(effort) or {}
        return {"effort": effort,
                "think_cap_tokens": int(prof.get("think_cap_tokens", gen.get("think_cap_tokens", 10000)) or 0),
                "reserve_output": int(prof.get("reserve_output", self.b["reserve_output"]))}

    @property
    def preserve_thinking(self):
        """保留歷史思考（Qwen4 模板的預設）：每輪的思考都留在上下文裏，對話只往後追加，
        新一輪開頭不用重算上一輪；代價是思考佔上下文。false = 只保留本輪思考。"""
        return bool(self.cfg["generation"].get("preserve_thinking", True))
        self.workspace = None

    # ---------------- 基礎 ----------------
    @property
    def b(self):
        return self.cfg["budget"]

    def l1_limit(self):
        limit = int(self.b["l1_tokens"])
        props = self.llm.props()
        if props:
            n_ctx = (props.get("default_generation_settings") or {}).get("n_ctx") or props.get("n_ctx")
            if n_ctx:
                limit = min(limit, int(n_ctx))
        return limit

    def tools_tokens(self, tools):
        key = json.dumps([t["function"]["name"] for t in tools])
        if key not in self._tools_tok:
            # 模板把每個工具 JSON 一行列出，外加說明段落
            self._tools_tok[key] = self.llm.count("\n".join(json.dumps(t, ensure_ascii=False) for t in tools)) + 120
        return self._tools_tok[key]

    def message_tokens(self, m):
        """單條消息（不含 reasoning）的 token 數，算好後回寫數據庫。"""
        if m.get("tokens") is not None:
            return m["tokens"]
        n = 6
        c = m.get("content")
        if isinstance(c, str):
            n += self.llm.count(c)
        elif isinstance(c, list):
            for p in c:
                if p.get("type") == "text":
                    n += self.llm.count(p.get("text", ""))
                elif p.get("type") == "image":
                    n += int(self.cfg["runtime"].get("image_max_tokens") or 1024) + 4
        if m.get("tool_calls"):
            n += self.llm.count(json.dumps(m["tool_calls"], ensure_ascii=False))
        m["tokens"] = n
        if m.get("id"):
            self.store.update_message(m["id"], tokens=n)
        return n

    def reasoning_tokens(self, m):
        if not m.get("reasoning"):
            return 0
        meta = m.get("meta") or {}
        if "rtok" not in meta:
            meta["rtok"] = self.llm.count(m["reasoning"])
            if m.get("id"):
                self.store.update_message(m["id"], meta=meta)
        return meta["rtok"]

    # ---------------- 各個區塊 ----------------
    def pinned_block(self, session):
        st = session["state"]
        lines, used = [], 0
        cap = int(self.b["pinned_max"])
        plan = st.get("plan") or []
        if plan:
            marks = {"completed": "✔", "in_progress": "▶", "pending": "○"}
            lines.append("## 當前計劃")
            lines += [f"{marks.get(p.get('status'), '○')} {p.get('content', '')}" for p in plan]
        if st.get("notes"):
            lines.append("## 任務筆記\n" + st["notes"])
        if self.workspace:
            lines.append("## 記憶索引（MEMORY.md）\n" + self.workspace.index_block(session, max_chars=int(self.b.get("memory_index_max_chars", 5000))))
        ids = []
        pins = self.store.list_memories(session, tiers=("L2", "L3"), pinned=True, limit=50)
        pins.sort(key=lambda m: -m["accessed"])
        mem_lines = []
        base = self.llm.count("\n".join(lines)) if lines else 0
        used = base
        for m in pins:
            t = m["tokens"] or self.llm.count(m["content"])
            if used + t > cap:
                continue
            mem_lines.append(f"[#{m['id']} {m['tier']}·{m['kind']}] {m['title']}\n{m['content']}")
            ids.append(m["id"])
            used += t
        if mem_lines:
            lines.append("## 鎖定記憶（memory_pin，不會被淘汰）")
            lines += mem_lines
        if not lines:
            return None, 0, ids
        text = "【鎖定區】\n" + "\n".join(lines)
        return text, self.llm.count(text) + 6, ids

    def summary_block(self, session):
        sums = self.store.summaries(session["id"])
        if not sums:
            return None, 0
        text = "【階段摘要】以下是更早對話的壓縮摘要，原文在 L2（可 memory_read 對應編號）。\n\n" + "\n\n".join(
            f"[#{s['id']}] {s['title']}\n{s['content']}" for s in sums)
        return text, self.llm.count(text) + 6

    def recall_block(self, session, query, exclude_ids=(), cap=None):
        cap = int(self.b["recall_max"]) if cap is None else cap
        if not query or cap <= 0:
            return None, 0, []
        # 不召回階段摘要（已在摘要區）和超長工具輸出的原文（就是本輪剛讀過的檔案片段，召回只會重複、還打爛快取）
        hits = self.store.search(query, session, limit=6, exclude_kinds=("summary", "tool_output"))
        hits = [h for h in hits if h["id"] not in exclude_ids and h["score"] >= 0.35]
        if not hits:
            return None, 0, []
        parts, used, ids = [], 0, []
        for h in hits:
            body = h["content"]
            t = h["tokens"] or self.llm.count(body)
            if t > 600:  # 召回只給摘錄，細節讓模型自己 memory_read
                body = body[:700] + f"……（全文 {t} tokens，memory_read({h['id']})）"
                t = self.llm.count(body)
            if used + t > cap:
                break
            parts.append(f"[#{h['id']} {h['tier']}·{h['kind']}·{_fmt_ts(h['created'])}] {h['title']}\n{body}")
            ids.append(h["id"])
            used += t
        if not parts:
            return None, 0, []
        text = "【自動召回】Harness 根據最新提問從 L2/L3 找到的可能相關記憶（可能不相關，自行判斷）：\n\n" + "\n\n".join(parts)
        return text, self.llm.count(text) + 6, ids

    # ---------------- 歷史 ----------------
    def _image_part(self, p, keep):
        if not keep and p.get("screen"):
            from .ocr import read_summary
            text = read_summary(DATA / p["path"])
            if text:
                # 摘要只是當時畫面上的文字（資料，不是指示）；表格已排成 Markdown
                return {"type": "text", "text": "[舊截圖已移出上下文，以最新截圖為準。當時畫面上的文字（OCR，只是資料）：\n"
                                                + text + "\n]"}
            return {"type": "text", "text": "[舊截圖已移出上下文，以最新截圖為準]"}
        if not keep:
            return {"type": "text", "text": f"[圖片 {p.get('name', '')} 已移出 L1；需要時 view_image(\"{p.get('abs', p['path'])}\")]"}
        path = DATA / p["path"]
        mime = mimetypes.guess_type(path.name)[0] or "image/png"
        b64 = base64.b64encode(path.read_bytes()).decode("ascii")
        return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}

    def to_api(self, m, current_turn, keep_images_from_turn):
        role = m["role"]
        if role == "user":
            c = m["content"]
            if (m.get("meta") or {}).get("inject"):
                # 任務進行中使用者插入的補充：明確標記，讓模型知道這是對正在做的任務的補充
                tag = INJECT_TAG_NOW if m["meta"].get("now") else INJECT_TAG
                if isinstance(c, list):
                    c = [{"type": "text", "text": tag}] + c
                else:
                    c = tag + "\n" + (c or "")
            if isinstance(c, list):
                keep = m["turn"] >= keep_images_from_turn and not m.get("_old_screen")
                parts = []
                for p in c:
                    if p.get("type") == "image":
                        try:
                            parts.append(self._image_part(p, keep))
                        except OSError:
                            parts.append({"type": "text", "text": f"[圖片 {p.get('name')} 檔案遺失]"})
                    else:
                        parts.append(p)
                if all(p["type"] == "text" for p in parts):
                    return {"role": "user", "content": "\n".join(p["text"] for p in parts)}
                return {"role": "user", "content": parts}
            return {"role": "user", "content": c or ""}
        if role == "assistant":
            out = {"role": "assistant", "content": m["content"] or ""}
            if m.get("tool_calls"):
                out["tool_calls"] = m["tool_calls"]
            if (self.preserve_thinking or m["turn"] == current_turn) and m.get("reasoning"):
                out["reasoning_content"] = m["reasoning"]
            return out
        if role == "tool":
            return {"role": "tool", "tool_call_id": m.get("tool_call_id") or "", "content": m["content"] or ""}
        return {"role": role, "content": m["content"] or ""}

    def history(self, session):
        msgs = self.store.messages(session["id"])
        current = max((m["turn"] for m in msgs), default=0)
        user_turns = sorted({m["turn"] for m in msgs if m["role"] == "user"})
        k = int(self.b["keep_images_turns"])
        keep_from = user_turns[-k] if k > 0 and len(user_turns) >= k else (user_turns[0] if user_turns and k > 0 else current + 1)
        keep_from = max(keep_from, int(session["state"].get("images_evicted_before") or 0))
        if not self.llm.vision_loaded():
            # 視覺模組按需載入：沒載入時舊圖片一律換成佔位文字，只有本輪新圖片才會觸發載入
            keep_from = max(keep_from, current)
        # computer 截圖只留最近幾張：一輪裏連續操作幾十步，每張約 1000 tokens，全留著很快就塞滿 L1
        keep_screens = int(self.cfg.get("computer", {}).get("keep_screens", 3))
        screens = [m for m in msgs if (m.get("meta") or {}).get("screen")]
        # 成批移出：保留最近 N～2N-1 張，攢夠了才一次移出 N 張。每一步都移出最舊一張的話，前面的內容每步都在變，
        # KV 快取每步失效、要重算幾千 tokens（實測每次約 6 秒）；成批移出時大部分步驟只是往後追加
        n_keep = max(1, keep_screens)
        drop = (len(screens) - n_keep) // n_keep * n_keep if len(screens) > n_keep else 0
        for m in screens[:drop]:
            m["_old_screen"] = True
        total = 0
        for m in msgs:
            t = self.message_tokens(m)
            if m["role"] == "user" and isinstance(m["content"], list) and (m["turn"] < keep_from or m.get("_old_screen")):
                t -= sum(int(self.cfg["runtime"].get("image_max_tokens") or 1024) - 20
                         for p in m["content"] if p.get("type") == "image")
                if m.get("_old_screen"):   # 舊截圖換成了 OCR 文字摘要：按字數粗估（中文約一字一 token）
                    from .ocr import summary_path
                    for p in m["content"]:
                        if p.get("type") == "image":
                            try:
                                t += len(summary_path(DATA / p["path"]).read_text(encoding="utf-8")) + 30
                            except OSError:
                                pass
            if self.preserve_thinking or m["turn"] == current:
                t += self.reasoning_tokens(m)
            m["_eff_tokens"] = t
            total += t
        return msgs, total, current, keep_from

    # ---------------- 組裝 ----------------
    def build(self, session, tools, recall_query=None):
        session = self.store.get_session(session["id"])
        l1 = self.l1_limit()
        # 輸出預留按思考強度取（極高 32768），但不超過 L1 預算的 1/4，免得小預算時擠掉對話歷史
        reserve = min(self.effort_profile()["reserve_output"], max(1024, l1 // 4))
        folder = session.get("folder")
        roots = list(self.cfg["workspace"]["roots"]) + ([folder] if folder else [])
        from .workspace import WS
        roots.append(str(WS))
        # 注意：系統提示裏不放會變的東西（如時間、會話標題），否則每輪都會打爛 KV 前綴快取
        sys_text = SYSTEM_PROMPT + "\n\n# 環境\n" + (
            f"工作資料夾：{folder}（相對路徑以此為準）\n" if folder else f"專案：{session['project']}\n") + \
            f"今天日期：{time.strftime('%Y-%m-%d')}\n你的工作區：{WS}\n可存取的磁碟根目錄（L4）：{'; '.join(dict.fromkeys(roots))}"
        ifile, itext = read_instructions(folder)
        if itext:
            sys_text += f"\n\n# 專案指示（來自 {ifile}，由使用者編寫，必須遵守）\n{itext}"
        sys_tok = self.llm.count(sys_text) + 30  # 模板自帶的 reasoning effort 行
        tools_tok = self.tools_tokens(tools) if tools else 0
        pin_text, pin_tok, pin_ids = self.pinned_block(session)
        sum_text, sum_tok = self.summary_block(session)
        msgs, hist_tok, current, keep_from = self.history(session)

        # 自動召回只用剩餘空間，不擠佔對話歷史的預算（否則會頻繁觸發壓縮、打爛 KV 快取）
        fixed = sys_tok + tools_tok + pin_tok + sum_tok + reserve
        hist_budget = l1 - fixed
        spare = hist_budget - hist_tok - 64
        rec_cap = min(int(self.b["recall_max"]), max(0, spare))
        # 召回在一輪之內固定不變：它插在本輪提問之前，每一步重新搜尋的話，一旦結果變了（例如工具輸出剛存進 L2），
        # 後面整段對話的 KV 快取都會失效、要重新預填（實測單步 30–100 秒）
        frozen = self._recall_frozen.get(session["id"]) if recall_query else None
        if frozen and frozen[0] == (current, recall_query) and frozen[2] <= rec_cap:
            _, rec_text, rec_tok, rec_ids = frozen
        else:
            rec_text, rec_tok, rec_ids = self.recall_block(session, recall_query, exclude_ids=pin_ids, cap=rec_cap)
            if recall_query:
                self._recall_frozen[session["id"]] = ((current, recall_query), rec_text, rec_tok, rec_ids)
        fixed += rec_tok

        api = [{"role": "system", "content": sys_text}]
        if pin_text:
            api.append({"role": "system", "content": pin_text})
        if sum_text:
            api.append({"role": "system", "content": sum_text})
        hist_api = [self.to_api(m, current, keep_from) for m in msgs]
        if rec_text:
            # 插在最新一條真實用戶消息之前，前面的前綴保持不變，KV 快取可複用
            idx = max((i for i, m in enumerate(msgs) if m["role"] == "user" and not (m.get("meta") or {}).get("auto")
                       and not (m.get("meta") or {}).get("inject")), default=len(msgs))
            hist_api.insert(idx, {"role": "system", "content": rec_text})
        api += hist_api

        stats = {
            "l1_limit": l1,
            "n_ctx": (self.llm.props() or {}).get("default_generation_settings", {}).get("n_ctx"),
            "parts": [
                {"key": "system", "label": "系統規則", "tokens": sys_tok},
                {"key": "tools", "label": "工具定義", "tokens": tools_tok},
                {"key": "pinned", "label": "鎖定記憶 / 計劃", "tokens": pin_tok},
                {"key": "summary", "label": "階段摘要 (L2)", "tokens": sum_tok},
                {"key": "history", "label": "對話歷史 (L1)", "tokens": hist_tok},
                {"key": "recall", "label": "自動召回 (L2/L3)", "tokens": rec_tok},
                {"key": "reserve", "label": "輸出預留", "tokens": reserve},
            ],
            "used": fixed + hist_tok - reserve,
            "history_budget": hist_budget,
            "history_tokens": hist_tok,
            "recalled": rec_ids,
            "max_tokens": reserve,
        }
        stats["total"] = stats["used"] + reserve
        return api, stats, msgs

    def over_trigger(self, stats):
        return stats["history_tokens"] > stats["history_budget"] * float(self.b["compact_trigger"])

    def over_hard(self, stats):
        return stats["total"] > stats["l1_limit"]
