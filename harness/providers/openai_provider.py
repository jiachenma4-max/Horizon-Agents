"""GPT（OpenAI 官方 Python SDK，Responses API）。模型在預檢拿到模型列表後由使用者在介面上選，不寫死。
store=False：不讓服務端保存對話。SDK 自帶重試關掉，由熔斷器統一管。"""
from .base import Provider, ProviderUnavailable


class OpenAIProvider(Provider):
    name = "openai"
    label = "GPT"
    host = "api.openai.com"
    status_url = "https://status.openai.com/api/v2/status.json"
    default_model = ""
    sdk_module = "openai"

    def _client(self):
        openai = self.sdk()
        key, _ = self.creds.get(self.name)
        if not key:
            raise ProviderUnavailable("尚未設定 OpenAI API Key")
        return openai.OpenAI(api_key=key, max_retries=0, timeout=float(self.pcfg().get("timeout", 180)))

    def available(self):
        ok, why = super().available()
        if ok and not self.model():
            return False, "請先在設定裏選擇 GPT 模型（點「測試連線」取得模型列表）"
        return ok, why

    def auth_check(self):
        client = self._client()
        ids = sorted(m.id for m in client.models.list())
        chat = [i for i in ids if i.startswith(("gpt", "o"))] or ids
        return {"models": chat}

    def consult(self, system, prompt, max_tokens, effort):
        client = self._client()
        kw = {"model": self.model(), "instructions": system, "input": prompt,
              "max_output_tokens": max_tokens, "store": False}
        if self.pcfg().get("reasoning_effort"):
            kw["reasoning"] = {"effort": self.pcfg()["reasoning_effort"]}
        resp = client.responses.create(**kw)
        u = getattr(resp, "usage", None)
        return {"text": getattr(resp, "output_text", "") or "", "model": getattr(resp, "model", self.model()),
                "usage": {"in": getattr(u, "input_tokens", None), "out": getattr(u, "output_tokens", None)} if u else {}}

    def classify(self, e):
        try:
            openai = self.sdk()
        except ProviderUnavailable:
            return "network", None, None
        if isinstance(e, openai.AuthenticationError):
            return "auth", 401, None
        if isinstance(e, openai.PermissionDeniedError):
            return "forbidden", 403, None
        if isinstance(e, openai.RateLimitError):
            return "rate", 429, e.response.headers.get("retry-after")
        if isinstance(e, openai.APIStatusError):
            return ("server" if e.status_code >= 500 else "client"), e.status_code, None
        if isinstance(e, (openai.APITimeoutError, openai.APIConnectionError)):
            return "network", None, None
        return "client", None, None
