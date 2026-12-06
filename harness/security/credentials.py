"""API 金鑰管理：用 Windows DPAPI 加密保存（只有目前這個 Windows 帳戶能解密），永不寫入日誌、永不回傳給前端。
讀取順序：介面裏保存的金鑰 → 環境變數（ANTHROPIC_API_KEY / OPENAI_API_KEY）→ 交給 SDK 自己解析（例如 ant auth login 的設定檔）。"""
import base64
import ctypes
import json
import os
import threading
from ctypes import wintypes

from ..config import DATA

PATH = DATA / "security" / "credentials.json"
ENTROPY = b"HorizonAgents/credentials/v1"
ENV_VARS = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "brave": "BRAVE_API_KEY", "baidu": "BAIDU_QIANFAN_API_KEY", "deepseek": "DEEPSEEK_API_KEY"}


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _mk(data):
    buf = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def _crypt(fn_name, data):
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    inp, _b1 = _mk(data)
    ent, _b2 = _mk(ENTROPY)
    out = _Blob()
    fn = getattr(crypt32, fn_name)
    ok = fn(ctypes.byref(inp), None, ctypes.byref(ent), None, None, 0x1, ctypes.byref(out))  # 0x1 = UI_FORBIDDEN
    if not ok:
        raise OSError(f"{fn_name} 失敗（{ctypes.GetLastError()}）")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def protect(text):
    return base64.b64encode(_crypt("CryptProtectData", text.encode("utf-8"))).decode("ascii")


def unprotect(b64):
    return _crypt("CryptUnprotectData", base64.b64decode(b64)).decode("utf-8")


class Credentials:
    def __init__(self):
        self._lock = threading.Lock()
        PATH.parent.mkdir(parents=True, exist_ok=True)

    def _load(self):
        if PATH.exists():
            try:
                return json.loads(PATH.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {}
        return {}

    def _save(self, data):
        tmp = PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(PATH)

    def set(self, provider, key):
        key = (key or "").strip()
        with self._lock:
            data = self._load()
            if key:
                data[provider] = protect(key)
            else:
                data.pop(provider, None)
            self._save(data)

    def get(self, provider):
        """返回 (key 或 None, 來源)。來源：stored / env / sdk（交給 SDK 自己找）。"""
        with self._lock:
            enc = self._load().get(provider)
        if enc:
            try:
                return unprotect(enc), "stored"
            except OSError:
                pass
        env = os.environ.get(ENV_VARS.get(provider, ""), "").strip()
        if env:
            return env, "env"
        return None, "sdk"

    def describe(self, provider):
        """給前端看的遮罩資訊，不含金鑰本身。"""
        key, src = self.get(provider)
        if not key:
            return {"set": False, "source": src, "hint": ""}
        return {"set": True, "source": src, "hint": "••••" + key[-4:]}
