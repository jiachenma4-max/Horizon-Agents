"""雲端協作管理：預檢 → 隱私遮罩 → 使用者確認 → 熔斷 / 限流 → 調用 → 稽核日誌。
任何一環不通過都只會讓這次調用失敗並告訴本地模型「自己處理」，不會影響本地運行。"""
import json
import threading
import time

from ..config import DATA
from ..security import privacy
from ..security.breaker import Breakers
from ..security.credentials import Credentials
from ..security.preflight import Preflight
from .anthropic_provider import AnthropicProvider
from .base import ProviderUnavailable
from .codex_provider import CodexProvider
from .openai_provider import OpenAIProvider

AUDIT = DATA / "logs" / "cloud-audit.jsonl"

CONSULT_SYSTEM = """你是一位資深顧問，正在協助一個運行在使用者電腦上的本地 AI 智能體（Qwen4-35B-A3B）。
它遇到了自己沒把握的問題，把問題和必要的上下文轉給你。請：
- 直接給出準確、可執行的答案；涉及程式碼時給出完整可用的片段；
- 指出它原本思路裏的錯誤（如果有）；
- 不確定的地方明說，不要編造；
- 用提問所用的語言回答，簡潔，不寒暄。
上下文裏的 [已遮罩:…] 是隱私保護替換掉的內容，不要索取原文。"""


class CloudManager:
    def __init__(self, cfg):
        self.cfg = cfg
        cfg.setdefault("cloud", {}).setdefault("providers", {})
        cfg.setdefault("security", {})
        self.creds = Credentials()
        self.providers = {p.name: p for p in (AnthropicProvider(cfg, self.creds), OpenAIProvider(cfg, self.creds),
                                               CodexProvider(cfg, self.creds))}
        limits = cfg["cloud"].get("limits") or {"per_minute": 6, "per_day": 100}
        self.breakers = Breakers(list(self.providers), limits)
        self.preflight = Preflight(self, cfg)
        self._lock = threading.Lock()

    def start(self):
        threading.Thread(target=self.preflight.run, daemon=True).start()
        threading.Thread(target=self.preflight.loop, daemon=True).start()

    def classify(self, name, e):
        if isinstance(e, ProviderUnavailable):
            return "client", None, None
        return self.providers[name].classify(e)

    # ---------------- 狀態 ----------------
    def ready(self, name):
        p = self.preflight.report.get("providers", {}).get(name) or {}
        if not p.get("ready"):
            return False, p.get("reason") or "尚未完成預檢"
        return self.breakers[name].allow()

    def ready_names(self):
        prefer = self.cfg["cloud"].get("prefer") or ["anthropic", "openai", "codex"]
        return [n for n in prefer if n in self.providers and self.ready(n)[0]]

    def status(self):
        rep = self.preflight.report
        out = {"mode": rep.get("mode", "local"), "at": rep.get("at"), "running": rep.get("running"),
               "network": rep.get("network", {}), "security": {k: v for k, v in self.cfg["security"].items()},
               "confirm_each_call": self.cfg["cloud"].get("confirm_each_call", True),
               "limits": self.cfg["cloud"].get("limits") or {"per_minute": 6, "per_day": 100}, "providers": {}}
        for n, prov in self.providers.items():
            pr = rep.get("providers", {}).get(n, {})
            avail, why = prov.available()
            ok, reason = self.ready(n)
            out["providers"][n] = {
                "label": prov.label, "enabled": prov.enabled(), "model": prov.model(),
                "sdk": avail or "金鑰" in why or "模型" in why, "sdk_hint": why if not avail else "", "kind": "cli" if n == "codex" else "api",
                "login": pr.get("login"),
                "credential": self.creds.describe(n), "ready": ok, "reason": reason,
                "breaker": self.breakers[n].snapshot(), "host": pr.get("host"), "status": pr.get("status"),
                "models": pr.get("models", []), "auth": pr.get("auth"),
            }
        return out

    # ---------------- 調用 ----------------
    def consult(self, provider, question, context, approve, emit=None):
        """返回 (ok, 文字)。approve(provider_label, model, text, findings) -> bool。"""
        names = self.ready_names()
        if provider and provider != "auto":
            name = {"claude": "anthropic", "gpt": "openai"}.get(provider, provider)
            if name not in self.providers:
                return False, f"未知的雲端服務：{provider}"
            ok, why = self.ready(name)
            if not ok:
                return False, f"{self.providers[name].label} 目前不可用：{why}。請自己處理這個問題。"
        else:
            if not names:
                return False, "目前是純本地模式（沒有通過預檢的雲端服務），請自己處理這個問題。"
            name = names[0]
        prov = self.providers[name]
        raw = question.strip() + (("\n\n## 上下文\n" + context.strip()) if context and context.strip() else "")
        max_chars = int(self.cfg["cloud"].get("max_chars", 24000))
        if len(raw) > max_chars:
            return False, f"要發送的內容有 {len(raw)} 字，超過上限 {max_chars}。請只保留和問題直接相關的部分再試。"
        scan = privacy.scan(raw, self.cfg["security"].get("private_paths") or [])
        if scan["blocked"]:
            self._audit(name, prov.model(), 0, scan, "blocked")
            return False, scan["blocked"]
        if not approve(prov.label, prov.model(), scan["text"], scan["findings"]):
            self._audit(name, prov.model(), len(scan["text"]), scan, "denied")
            return False, "使用者拒絕了這次雲端調用。請自己處理。"
        br = self.breakers[name]
        effort = self.cfg["cloud"].get("effort", "high")
        max_tokens = int(self.cfg["cloud"].get("max_output_tokens", 16000))
        delays = [2, 6]
        attempt = 0
        while True:
            ok, why = br.allow()
            if not ok:
                self.breakers.save()
                return False, f"{prov.label} {why}。已退回本地，請自己處理。"
            br.note_call()
            t0 = time.time()
            try:
                res = prov.consult(CONSULT_SYSTEM, scan["text"], max_tokens, effort)
                br.record("ok", 200)
                self.breakers.save()
                self._audit(name, res.get("model"), len(scan["text"]), scan, "ok", usage=res.get("usage"), ms=int((time.time() - t0) * 1000))
                head = f"[來自 {prov.label}（{res.get('model')}），{int(time.time() - t0)} 秒]"
                if res.get("truncated"):
                    head += "（回答達到長度上限被截斷）"
                return True, head + "\n" + (res.get("text") or "（空回答）")
            except Exception as e:  # noqa: BLE001
                kind, status, ra = self.classify(name, e)
                br.record(kind, status, ra)
                self.breakers.save()
                self._audit(name, prov.model(), len(scan["text"]), scan, f"error:{kind}:{status}", ms=int((time.time() - t0) * 1000))
                if kind == "server" and attempt < len(delays):
                    if emit:
                        emit({"type": "notice", "text": f"{prov.label} 服務端錯誤 {status}，{delays[attempt]} 秒後重試（{attempt + 1}/{len(delays)}）"})
                    time.sleep(delays[attempt])
                    attempt += 1
                    continue
                msg = {"auth": "401 金鑰無效，已停用直到重新設定金鑰",
                       "forbidden": "403 拒絕存取，已停用該服務（需在設定裏手動重置）",
                       "rate": f"429 限流，暫停 {ra or 60} 秒",
                       "network": "網路超時或連不上"}.get(kind, f"請求失敗（{status or type(e).__name__}）：{str(e)[:200]}")
                return False, f"{prov.label} {msg}。已退回本地，請自己處理這個問題。"

    # ---------------- 網路搜尋（Codex 的官方 web_search） ----------------
    def search(self, query, n, approve, emit=None):
        """返回 (ok, 結果列表或錯誤文字)。關卡和 consult 一樣：預檢 → 隱私 → 確認 → 熔斷 → 稽核。"""
        from ..web import parse_results
        name = "codex"
        ok, why = self.ready(name)
        if not ok:
            return False, f"Codex 搜尋目前不可用：{why}"
        prov = self.providers[name]
        scan = privacy.scan(query.strip(), self.cfg["security"].get("private_paths") or [])
        if scan["blocked"]:
            self._audit(name, "search", 0, scan, "blocked")
            return False, scan["blocked"]
        if not approve("Codex 網路搜尋", "搜尋詞會發送給 OpenAI", scan["text"], scan["findings"], kind="web", key="web_search"):
            self._audit(name, "search", len(scan["text"]), scan, "denied")
            return False, "使用者拒絕了這次網路搜尋。"
        br = self.breakers[name]
        ok, why = br.allow()
        if not ok:
            self.breakers.save()
            return False, f"Codex {why}"
        br.note_call()
        t0 = time.time()
        if emit:
            emit({"type": "phase", "text": f"Codex 搜尋中：{scan['text'][:40]}"})
        try:
            text = prov.search(scan["text"], n)
            br.record("ok", 200)
        except Exception as e:  # noqa: BLE001
            kind, status, ra = self.classify(name, e)
            br.record(kind, status, ra)
            self.breakers.save()
            self._audit(name, "search", len(scan["text"]), scan, f"error:{kind}:{status}", ms=int((time.time() - t0) * 1000))
            return False, f"Codex 搜尋失敗：{str(e)[:200]}"
        self.breakers.save()
        results = parse_results(text, n)
        self._audit(name, "search", len(scan["text"]), scan, f"ok:{len(results)} results", ms=int((time.time() - t0) * 1000))
        return True, results or text

    # ---------------- Codex 創作模式 ----------------
    ART_EXT = {".png": "image", ".jpg": "image", ".jpeg": "image", ".webp": "image", ".gif": "image", ".bmp": "image",
               ".svg": "image", ".mp4": "video", ".webm": "video"}

    def create(self, task, approve, emit=None):
        """讓 Codex 產出檔案（畫圖、GIF 等）。關卡和 consult 一樣：預檢 → 隱私 → 確認 → 熔斷 → 稽核。
        返回 (ok, 文字, artifacts)。產出放在 Qwen 工作區 codex-out/<任務>/ 下。"""
        from ..workspace import WS
        name = "codex"
        ok, why = self.ready(name)
        if not ok:
            return False, f"Codex 目前不可用：{why}。請告訴使用者，或改用其他方式完成。", []
        prov = self.providers[name]
        scan = privacy.scan(task.strip(), self.cfg["security"].get("private_paths") or [])
        if scan["blocked"]:
            self._audit(name, "create", 0, scan, "blocked")
            return False, scan["blocked"], []
        job = time.strftime("%Y%m%d-%H%M%S")
        job_dir = WS / "codex-out" / job
        note = f"【創作模式】Codex 可以執行命令，但只能寫入 {job_dir}\n\n"
        if not approve(prov.label + "（創作模式）", prov.model(), note + scan["text"], scan["findings"]):
            self._audit(name, "create", len(scan["text"]), scan, "denied")
            return False, "使用者拒絕了這次 Codex 創作任務。", []
        br = self.breakers[name]
        ok, why = br.allow()
        if not ok:
            return False, f"Codex {why}。", []
        br.note_call()
        t0 = time.time()
        try:
            text, usage = prov.create(scan["text"], job_dir, self.cfg["cloud"].get("effort", "high"), emit)
            br.record("ok", 200)
        except Exception as e:  # noqa: BLE001
            kind, status, ra = self.classify(name, e)
            br.record(kind, status, ra)
            self.breakers.save()
            self._audit(name, "create", len(scan["text"]), scan, f"error:{kind}:{status}", ms=int((time.time() - t0) * 1000))
            return False, f"Codex 創作失敗：{str(e)[:300]}", []
        self.breakers.save()
        arts = []
        for f in sorted(job_dir.glob("*")) if job_dir.exists() else []:
            if f.is_file() and not f.name.startswith("."):
                arts.append({"name": f.name, "path": str(f), "size": f.stat().st_size,
                             "kind": self.ART_EXT.get(f.suffix.lower(), "file"),
                             "url": f"/artifact/{job}/{f.name}"})
        self._audit(name, "create", len(scan["text"]), scan, f"ok:{len(arts)} files", usage=usage, ms=int((time.time() - t0) * 1000))
        lines = [f"[Codex 創作完成，{int(time.time() - t0)} 秒，輸出資料夾 {job_dir}]", text, "", "產出檔案："]
        lines += [f"- {a['path']}（{a['size'] // 1024} KB）" for a in arts] or ["（沒有產出檔案）"]
        if any(a["kind"] == "image" for a in arts):
            lines.append("（圖片已顯示給使用者。需要檢查效果時，可以用 view_image 看。）")
        return bool(arts), "\n".join(lines), arts

    def _audit(self, name, model, chars, scan, result, usage=None, ms=None):
        AUDIT.parent.mkdir(parents=True, exist_ok=True)
        rec = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "provider": name, "model": model, "chars": chars,
               "redactions": scan.get("findings"), "result": result, "usage": usage, "ms": ms}
        with self._lock, open(AUDIT, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def audit_tail(self, n=50):
        if not AUDIT.exists():
            return []
        lines = AUDIT.read_text(encoding="utf-8").splitlines()[-n:]
        return [json.loads(x) for x in reversed(lines) if x.strip()]
