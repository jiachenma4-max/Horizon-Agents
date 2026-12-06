"""llama-server 客戶端：OpenAI 兼容流式聊天、/tokenize 計數、slot 保存/恢復。只用標準庫。"""
import json
import re
import threading
import urllib.error
import urllib.request
from collections import OrderedDict

_CJK = re.compile(r"[⺀-鿿豈-﫿＀-￯　-〿]")


def estimate_tokens(text):
    """離線估算（服務沒起來時用）。Qwen 分詞器：中文約 0.75 token/字，英文約 3.6 字符/token，這裏偏保守。"""
    if not text:
        return 0
    cjk = len(_CJK.findall(text))
    return int(cjk * 0.9 + (len(text) - cjk) / 3.4) + 1


class LLMError(Exception):
    pass


def think_kwargs(effort, preserve=False):
    """Qwen4 模板的思考開關。llama-server 會自動注入 enable_thinking=true，
    所以關閉思考時必須顯式傳 enable_thinking=false，否則模板報「Conflicting thinking settings」。"""
    kw = {"preserve_thinking": preserve}
    if effort == "off":
        kw.update(enable_thinking=False, reasoning_effort="off")
    elif effort in ("xhigh", "high", "low"):
        kw.update(enable_thinking=True, reasoning_effort=effort)
    return kw


class LLM:
    def __init__(self, cfg):
        self.cfg = cfg
        self._local_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._tok_cache = OrderedDict()
        self._tok_lock = threading.Lock()
        self._props = None
        self._props_at = 0

    @property
    def base(self):
        r = self.cfg["runtime"]
        return f"http://{r['host']}:{r['port']}"

    def _req(self, method, path, body=None, timeout=10):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        if self.cfg["runtime"]["host"].lower() in ("127.0.0.1", "localhost", "[::1]"):
            return self._local_opener.open(req, timeout=timeout)
        return urllib.request.urlopen(req, timeout=timeout)

    def _json(self, method, path, body=None, timeout=10):
        try:
            with self._req(method, path, body, timeout) as resp:
                return json.loads(resp.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "replace")
            raise LLMError(f"HTTP {e.code} {path}: {msg[:500]}") from None
        except (urllib.error.URLError, OSError) as e:
            raise LLMError(f"連不上 llama-server（{self.base}）：{e}") from None

    # ---------------- 狀態 ----------------
    def health(self):
        try:
            with self._req("GET", "/health", timeout=2) as resp:
                return {"ok": resp.status == 200, "status": "ready"}
        except urllib.error.HTTPError as e:
            return {"ok": False, "status": "loading" if e.code == 503 else f"http {e.code}"}
        except (urllib.error.URLError, OSError):
            return {"ok": False, "status": "offline"}

    def props(self, refresh=False):
        import time
        if self._props is None or refresh or time.time() - self._props_at > 5:
            try:
                self._props = self._json("GET", "/props", timeout=3)
                self._props_at = time.time()
            except LLMError:
                self._props = None
                return None
        return self._props

    def vision_loaded(self):
        p = self.props()
        return bool(p and (p.get("modalities") or {}).get("vision"))

    # ---------------- token 計數 ----------------
    def count(self, text):
        if not text:
            return 0
        key = hash(text)
        with self._tok_lock:
            if key in self._tok_cache:
                self._tok_cache.move_to_end(key)
                return self._tok_cache[key]
        try:
            n = len(self._json("POST", "/tokenize", {"content": text}, timeout=10).get("tokens", []))
        except LLMError:
            return estimate_tokens(text)
        with self._tok_lock:
            self._tok_cache[key] = n
            while len(self._tok_cache) > 4096:
                self._tok_cache.popitem(last=False)
        return n

    # ---------------- 聊天 ----------------
    def chat(self, body, timeout=600):
        body = {**body, "stream": False}
        return self._json("POST", "/v1/chat/completions", body, timeout=timeout)

    def chat_stream(self, body, stop_event=None):
        """產生事件：('reasoning', s) / ('text', s) / ('tool_delta', name) / ('done', info)。"""
        body = {**body, "stream": True, "stream_options": {"include_usage": True}}
        try:
            resp = self._req("POST", "/v1/chat/completions", body, timeout=3600)
        except urllib.error.HTTPError as e:
            raise LLMError(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:800]}") from None
        except (urllib.error.URLError, OSError) as e:
            raise LLMError(f"連不上 llama-server（{self.base}）：{e}") from None
        calls = {}
        finish, usage, timings = None, None, None
        content_parts, reasoning_parts = [], []
        stopped = False
        try:
            for raw in resp:
                if stop_event is not None and stop_event.is_set():
                    stopped = True
                    break
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                try:
                    chunk = json.loads(payload)
                except json.JSONDecodeError:
                    continue
                if "error" in chunk:
                    raise LLMError(str(chunk["error"])[:800])
                usage = chunk.get("usage") or usage
                timings = chunk.get("timings") or timings
                for ch in chunk.get("choices") or []:
                    d = ch.get("delta") or {}
                    if d.get("reasoning_content"):
                        reasoning_parts.append(d["reasoning_content"])
                        yield ("reasoning", d["reasoning_content"])
                    if d.get("content"):
                        content_parts.append(d["content"])
                        yield ("text", d["content"])
                    for tc in d.get("tool_calls") or []:
                        i = tc.get("index", 0)
                        c = calls.setdefault(i, {"id": None, "name": "", "arguments": ""})
                        if tc.get("id"):
                            c["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            c["name"] += fn["name"]
                            yield ("tool_delta", c["name"])
                        if fn.get("arguments"):
                            c["arguments"] += fn["arguments"]
                    if ch.get("finish_reason"):
                        finish = ch["finish_reason"]
        finally:
            resp.close()
        tool_calls = []
        for i in sorted(calls):
            c = calls[i]
            tool_calls.append({"id": c["id"] or f"call_{i}", "type": "function",
                               "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}})
        yield ("done", {"finish_reason": "stopped" if stopped else finish, "usage": usage, "timings": timings,
                        "content": "".join(content_parts), "reasoning": "".join(reasoning_parts),
                        "tool_calls": tool_calls})

    # ---------------- KV slot ----------------
    def slot_action(self, action, filename, slot=0):
        return self._json("POST", f"/slots/{slot}?action={action}", {"filename": filename}, timeout=600)
