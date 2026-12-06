"""Claude（Anthropic 官方 Python SDK）。需要：pip install anthropic。
- 模型預設 claude-opus-5-5；思考是自適應的（不傳 thinking），用 output_config.effort 控制深度。
- 開啟伺服器端 refusal fallback（fallbacks="default"）：被安全分類器拒答時，同一請求自動改由回退模型完成。
- SDK 自帶重試關掉（max_retries=0），由 Harness 的熔斷器統一管。"""
from .base import Provider, ProviderUnavailable


class AnthropicProvider(Provider):
    name = "anthropic"
    label = "Claude"
    host = "api.anthropic.com"
    status_url = "https://status.anthropic.com/api/v2/status.json"
    default_model = "claude-opus-5-5"
    sdk_module = "anthropic"

    def _client(self):
        anthropic = self.sdk()
        key, src = self.creds.get(self.name)
        kw = {"max_retries": 0, "timeout": float(self.pcfg().get("timeout", 180))}
        if key:
            kw["api_key"] = key
        return anthropic.Anthropic(**kw)  # 沒有金鑰時交給 SDK 自己解析（環境變數 / ant auth login）

    def auth_check(self):
        client = self._client()
        m = client.models.retrieve(self.model())
        return {"models": [m.id]}

    def consult(self, system, prompt, max_tokens, effort):
        client = self._client()
        resp = client.beta.messages.create(
            model=self.model(),
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": effort or "high"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        if resp.stop_reason == "refusal":
            cat = getattr(getattr(resp, "stop_details", None), "category", None)
            return {"text": f"（Claude 拒絕回答這個請求{f'，類別：{cat}' if cat else ''}）", "model": resp.model,
                    "usage": self._usage(resp), "refusal": True}
        text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
        return {"text": text, "model": resp.model, "usage": self._usage(resp), "truncated": resp.stop_reason == "max_tokens"}

    @staticmethod
    def _usage(resp):
        u = getattr(resp, "usage", None)
        return {"in": getattr(u, "input_tokens", None), "out": getattr(u, "output_tokens", None)} if u else {}

    def classify(self, e):
        try:
            anthropic = self.sdk()
        except ProviderUnavailable:
            return "network", None, None
        if isinstance(e, anthropic.AuthenticationError):
            return "auth", 401, None
        if isinstance(e, anthropic.PermissionDeniedError):
            return "forbidden", 403, None
        if isinstance(e, anthropic.RateLimitError):
            return "rate", 429, e.response.headers.get("retry-after")
        if isinstance(e, anthropic.APIStatusError):
            return ("server" if e.status_code >= 500 else "client"), e.status_code, None
        if isinstance(e, (anthropic.APITimeoutError, anthropic.APIConnectionError)):
            return "network", None, None
        return "client", None, None
