"""壓縮與淘汰：把 L1 裏的舊輪次歸檔進 L2（原文 + 摘要），把大段工具輸出換成存根。"""
import json

from .llm import LLMError, think_kwargs

SUMMARY_PROMPT = """你是記憶壓縮器。把下面這段智能體對話壓縮成「階段摘要」，供智能體之後繼續工作。
要求：
- 用對話所用的語言，條列式，總長不超過 {limit} 字。
- 依次寫：目標與需求、已完成的事、關鍵決策與約束（含原因）、重要事實與數據（檔案路徑、數字、命令、錯誤訊息要原樣保留）、未解決的問題 / 下一步。
- 不要評論，不要客套，不要編造對話裏沒有的內容。"""

MERGE_PROMPT = """把下面幾份按時間排列的階段摘要合併成一份，保留所有決策、約束、路徑、數字和未解決問題，刪去重複，總長不超過 {limit} 字。"""


def _content_text(c):
    if c is None:
        return ""
    if isinstance(c, str):
        return c
    out = []
    for p in c:
        if p.get("type") == "text":
            out.append(p.get("text", ""))
        elif p.get("type") == "image":
            out.append(f"[圖片 {p.get('name', '')}]")
    return "\n".join(out)


def render_transcript(msgs, tool_clip=None):
    lines = []
    for m in msgs:
        role = m["role"]
        if role == "user":
            who = "使用者補充（任務進行中）" if (m.get("meta") or {}).get("inject") else "使用者"
            lines.append(f"### {who}（第 {m['turn']} 輪）\n{_content_text(m['content'])}")
        elif role == "assistant":
            t = _content_text(m["content"])
            if m.get("tool_calls"):
                calls = "; ".join(f"{c['function']['name']}({c['function']['arguments'][:300]})" for c in m["tool_calls"])
                t = (t + "\n" if t else "") + f"[調用工具] {calls}"
            if t:
                lines.append(f"### 助手\n{t}")
        elif role == "tool":
            t = _content_text(m["content"])
            if tool_clip and len(t) > tool_clip:
                t = t[:tool_clip] + f"……（截斷，原長 {len(t)} 字）"
            lines.append(f"### 工具結果 {m.get('name') or ''}\n{t}")
    return "\n\n".join(lines)


class Compactor:
    def __init__(self, store, llm, ctx, cfg):
        self.store, self.llm, self.ctx, self.cfg = store, llm, ctx, cfg

    def _summarize(self, text, prompt, limit_chars, max_tokens=1500):
        body = {
            "messages": [{"role": "system", "content": prompt.format(limit=limit_chars)},
                         {"role": "user", "content": text}],
            "max_tokens": max_tokens,
            "temperature": 0.3,
            "chat_template_kwargs": think_kwargs("off"),
            "cache_prompt": False,
            "id_slot": 1,  # 輔助槽位，不覆蓋主對話在 slot 0 的 KV 快取
        }
        r = self.llm.chat(body)
        return (r["choices"][0]["message"].get("content") or "").strip()

    def _fallback_summary(self, msgs):
        """模型不可用時的抽取式摘要。"""
        out = []
        for m in msgs:
            if m["role"] == "user":
                out.append("- 使用者：" + _content_text(m["content"])[:200])
            elif m["role"] == "assistant" and m["content"]:
                out.append("- 助手：" + _content_text(m["content"])[:300])
        return "（抽取式摘要，模型離線時生成）\n" + "\n".join(out)

    def summarize_long(self, transcript):
        # 輸入過長時分塊摘要，保證壓縮調用本身也不超 L1
        chunk_tokens = max(4000, self.ctx.l1_limit() - 6000)
        chunk_chars = int(chunk_tokens * 1.2)
        if len(transcript) <= chunk_chars:
            return self._summarize(transcript, SUMMARY_PROMPT, 800)
        parts = [transcript[i:i + chunk_chars] for i in range(0, len(transcript), chunk_chars)]
        sums = [self._summarize(p, SUMMARY_PROMPT, 500) for p in parts]
        return self._summarize("\n\n---\n\n".join(sums), MERGE_PROMPT, 900)

    def compact(self, session, need_tokens=None, force_turns=None, emit=None):
        """歸檔最舊的若干輪。返回結果 dict；沒有可壓縮的輪次時返回 None。"""
        msgs = self.store.messages(session["id"])
        if not msgs:
            return None
        current = max(m["turn"] for m in msgs)
        turns = sorted({m["turn"] for m in msgs if m["turn"] != current})
        keep = int(self.cfg["budget"]["keep_recent_turns"])
        if force_turns:
            cands = turns[:int(force_turns)]
        else:
            cands = turns[:-keep] if keep and len(turns) > keep else ([] if keep else turns)
            if not cands and need_tokens:
                cands = turns  # 實在不夠時連最近幾輪也壓
            if need_tokens and cands:
                chosen, freed = [], 0
                for t in cands:
                    chosen.append(t)
                    freed += sum(self.ctx.message_tokens(m) for m in msgs if m["turn"] == t)
                    if freed >= need_tokens:
                        break
                cands = chosen
        if not cands:
            return None
        sel = [m for m in msgs if m["turn"] in set(cands)]
        freed = sum(self.ctx.message_tokens(m) for m in sel)
        if emit:
            emit({"type": "compact_start", "turns": [cands[0], cands[-1]], "tokens": freed})
        full = render_transcript(sel)
        label = f"第 {cands[0]}–{cands[-1]} 輪" if len(cands) > 1 else f"第 {cands[0]} 輪"
        archive_id = self.store.add_memory("L2", "archive", full, title=f"對話原文 {label}",
                                           session_id=session["id"], project=session["project"],
                                           tokens=self.llm.count(full))
        try:
            summary = self.summarize_long(render_transcript(sel, tool_clip=1500))
        except (LLMError, KeyError, IndexError):
            summary = self._fallback_summary(sel)
        summary += f"\n（原文：memory_read({archive_id})）"
        sum_id = self.store.add_memory("L2", "summary", summary, title=f"階段摘要 {label}",
                                       session_id=session["id"], project=session["project"],
                                       tokens=self.llm.count(summary))
        self.store.archive_turns(session["id"], cands)
        merged = self.merge_summaries(session)
        res = {"turns": [cands[0], cands[-1]], "archive_id": archive_id, "summary_id": sum_id,
               "freed": freed, "summary_tokens": self.llm.count(summary), "merged": merged}
        if emit:
            emit({"type": "compact_done", **res})
        return res

    def merge_summaries(self, session):
        sums = self.store.summaries(session["id"])
        total = sum(s["tokens"] for s in sums)
        if total <= int(self.cfg["budget"]["summary_max"]) or len(sums) < 2:
            return None
        old = sums[:-1]
        text = "\n\n".join(f"[{s['title']}]\n{s['content']}" for s in old)
        try:
            merged = self._summarize(text, MERGE_PROMPT, 1200, max_tokens=2000)
        except (LLMError, KeyError, IndexError):
            merged = text[: int(self.cfg["budget"]["summary_max"])]
        mid = self.store.add_memory("L2", "summary", merged, title=f"合併摘要（{len(old)} 段）",
                                    session_id=session["id"], project=session["project"],
                                    tokens=self.llm.count(merged))
        for s in old:  # 舊摘要退出 L1，但仍可被檢索
            self.store.update_memory(s["id"], kind="summary_old")
        # 新的合併摘要要排在最前：重新插入最後一段讓順序正確
        last = sums[-1]
        self.store.update_memory(last["id"], kind="summary_old")
        nid = self.store.add_memory("L2", "summary", last["content"], title=last["title"],
                                    session_id=session["id"], project=session["project"], tokens=last["tokens"])
        self.store.delete_memory(last["id"])
        return {"merged_id": mid, "count": len(old), "latest_id": nid}

    def collapse_tool_results(self, session, name, keep_ids=(), title=None):
        """一段完整的工作做完了（例如下完一局棋）：把這個工具之前的輸出各自收成第一行，全文合併成一份存進 L2。
        做的時候不動（保持上下文完整、讓模型看得到前後關聯），做完才清理；只改一次，KV 快取也只重算一次。"""
        msgs = self.store.messages(session["id"])
        targets = [m for m in msgs if m["role"] == "tool" and m.get("name") == name and m["id"] not in keep_ids
                   and not (m.get("meta") or {}).get("stub")]
        if not targets:
            return {"collapsed": 0, "freed": 0}
        texts = [m["content"] if isinstance(m["content"], str) else json.dumps(m["content"], ensure_ascii=False) for m in targets]
        full = "\n\n---\n\n".join(texts)
        l2 = self.store.add_memory("L2", "tool_output", full, title=title or f"{name} 輸出合集（{len(targets)} 段）",
                                   session_id=session["id"], project=session["project"], tokens=self.llm.count(full))
        freed = 0
        for m, text in zip(targets, texts):
            line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")[:160]
            stub = f"{line}（完整輸出已清理，原文 memory_read({l2})）"
            freed += self.ctx.message_tokens(m) - self.llm.count(stub)
            self.store.update_message(m["id"], content=stub, tokens=None,
                                      meta={**(m.get("meta") or {}), "stub": True, "l2_id": l2})
        return {"collapsed": len(targets), "freed": freed, "l2_id": l2}

    def evict_tool_results(self, session, min_tokens=400, include_current=False):
        """把 L1 裏的大段工具輸出換成存根，原文存進 L2。"""
        msgs = self.store.messages(session["id"])
        if not msgs:
            return {"evicted": 0, "freed": 0}
        current = max(m["turn"] for m in msgs)
        n, freed = 0, 0
        for m in msgs:
            if m["role"] != "tool" or (m["turn"] == current and not include_current):
                continue
            if (m.get("meta") or {}).get("stub"):
                continue
            t = self.ctx.message_tokens(m)
            if t < min_tokens:
                continue
            text = m["content"] if isinstance(m["content"], str) else json.dumps(m["content"], ensure_ascii=False)
            l2 = (m.get("meta") or {}).get("l2_id")
            if not l2:
                l2 = self.store.add_memory("L2", "tool_output", text, title=f"{m.get('name') or '工具'} 輸出（第 {m['turn']} 輪）",
                                           session_id=session["id"], project=session["project"], tokens=t)
            stub = f"[已移出 L1：{m.get('name') or '工具'} 輸出 {t} tokens，原文 memory_read({l2})]\n{text[:200]}……"
            meta = {**(m.get("meta") or {}), "stub": True, "l2_id": l2}
            self.store.update_message(m["id"], content=stub, tokens=None, meta=meta)
            n += 1
            freed += t - self.llm.count(stub)
        return {"evicted": n, "freed": freed}
