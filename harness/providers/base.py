import importlib


class ProviderUnavailable(Exception):
    pass


class Provider:
    name = ""
    label = ""
    host = ""
    status_url = ""
    default_model = ""
    sdk_module = ""

    def __init__(self, cfg, creds):
        self.cfg = cfg
        self.creds = creds

    def pcfg(self):
        return self.cfg.setdefault("cloud", {}).setdefault("providers", {}).setdefault(self.name, {})

    def enabled(self):
        return bool(self.pcfg().get("enabled"))

    def model(self):
        return self.pcfg().get("model") or self.default_model

    def sdk(self):
        try:
            return importlib.import_module(self.sdk_module)
        except ImportError:
            raise ProviderUnavailable(f"未安裝官方 SDK：pip install {self.sdk_module}") from None

    def available(self):
        try:
            self.sdk()
        except ProviderUnavailable as e:
            return False, str(e)
        return True, ""

    def auth_check(self):
        raise NotImplementedError

    def consult(self, system, prompt, max_tokens, effort):
        raise NotImplementedError

    def classify(self, e):
        return "client", None, None
