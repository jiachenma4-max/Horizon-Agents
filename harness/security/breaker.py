"""熔斷器 + 限流：防止雲端出錯時 Agent 瘋狂重試。狀態持久化，重啟後仍然有效。

| 情況 | 處理 |
|---|---|
| 200 | 正常，失敗計數歸零 |
| 401 | 熔斷，直到重新設定金鑰 |
| 403 | 立即停用該服務，必須人工在介面上重置 |
| 429 | 按 Retry-After 暫停（預設 60 秒），期間不發請求 |
| 5xx / 529 | 單次調用內最多退避重試 2 次；連續 3 次失敗 → 熔斷 5 分鐘 |
| 超時 / 連不上 | 回退本地模型；連續 3 次 → 熔斷 2 分鐘 |
另外有每分鐘、每天的調用上限，超出就拒絕。"""
import json
import threading
import time
from collections import deque

from ..config import DATA

PATH = DATA / "security" / "breakers.json"


class Breaker:
    def __init__(self, name, limits):
        self.name = name
        self.limits = limits  # {"per_minute": 6, "per_day": 100}
        self.state = "closed"  # closed / open / disabled
        self.reason = ""
        self.until = 0.0
        self.failures = 0
        self.calls = deque()
        self.day = time.strftime("%Y-%m-%d")
        self.day_count = 0
        self.last_status = None

    def to_dict(self):
        return {k: getattr(self, k) for k in ("state", "reason", "until", "failures", "day", "day_count", "last_status")}

    def load(self, d):
        for k, v in (d or {}).items():
            setattr(self, k, v)

    def allow(self):
        now = time.time()
        if self.state == "disabled":
            return False, f"已停用：{self.reason}（需在設定裏手動重置）"
        if self.state == "open":
            if now < self.until:
                return False, f"熔斷中：{self.reason}（{int(self.until - now)} 秒後恢復）"
            self.state, self.reason = "closed", ""
        today = time.strftime("%Y-%m-%d")
        if today != self.day:
            self.day, self.day_count = today, 0
        while self.calls and now - self.calls[0] > 60:
            self.calls.popleft()
        if len(self.calls) >= int(self.limits.get("per_minute", 6)):
            return False, f"限流：每分鐘最多 {self.limits.get('per_minute')} 次"
        if self.day_count >= int(self.limits.get("per_day", 100)):
            return False, f"限流：今天已調用 {self.day_count} 次，達到上限"
        return True, ""

    def note_call(self):
        self.calls.append(time.time())
        self.day_count += 1

    def record(self, kind, status=None, retry_after=None):
        """kind: ok / auth / forbidden / rate / server / network"""
        self.last_status = status
        now = time.time()
        if kind == "ok":
            self.failures = 0
            if self.state != "disabled":
                self.state, self.reason = "closed", ""
            return
        if kind == "auth":
            self.state, self.reason, self.until = "open", "401 金鑰無效或已撤銷", now + 10 ** 9
        elif kind == "forbidden":
            self.state, self.reason = "disabled", "403 拒絕存取（可能是地區、權限或帳戶限制）"
        elif kind == "rate":
            wait = float(retry_after or 60)
            self.state, self.reason, self.until = "open", f"429 限流，遵循 Retry-After {int(wait)} 秒", now + wait
        else:
            self.failures += 1
            if self.failures >= 3:
                wait = 300 if kind == "server" else 120
                label = "服務端連續錯誤" if kind == "server" else "網路連續超時 / 失敗"
                self.state, self.reason, self.until = "open", f"{label}，熔斷 {wait // 60} 分鐘", now + wait

    def reset(self):
        self.state, self.reason, self.until, self.failures = "closed", "", 0.0, 0

    def snapshot(self):
        ok, why = self.allow()
        return {"state": self.state, "reason": why if not ok else "", "failures": self.failures,
                "today": self.day_count, "per_day": self.limits.get("per_day"), "last_status": self.last_status}


class Breakers:
    def __init__(self, names, limits):
        self._lock = threading.Lock()
        self.items = {n: Breaker(n, limits) for n in names}
        if PATH.exists():
            try:
                saved = json.loads(PATH.read_text(encoding="utf-8"))
                for n, d in saved.items():
                    if n in self.items:
                        self.items[n].load(d)
            except (OSError, ValueError):
                pass

    def save(self):
        with self._lock:
            PATH.parent.mkdir(parents=True, exist_ok=True)
            PATH.write_text(json.dumps({n: b.to_dict() for n, b in self.items.items()}, ensure_ascii=False), encoding="utf-8")

    def __getitem__(self, name):
        return self.items[name]
