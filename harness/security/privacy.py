"""隱私守衛：任何內容發往雲端之前都要過這一關。
- 私鑰、憑證檔內容 → 直接攔截，整個請求不發送；
- API 金鑰、Token、密碼欄位、身分證號、手機號、Email、銀行卡號 → 替換成 [已遮罩:類型]；
- 本機使用者名稱、設定裏的私密路徑 → 替換掉。
規則是確定性的正則，不依賴模型判斷。"""
import os
import re

BLOCK_PATTERNS = [
    ("私鑰", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("憑證檔內容", re.compile(r"-----BEGIN (?:OPENSSH|PGP|ENCRYPTED) ")),
]

REDACT_PATTERNS = [
    ("API金鑰", re.compile(r"\b(?:sk-(?:ant-|proj-)?[A-Za-z0-9_\-]{20,}|AIza[0-9A-Za-z_\-]{30,}|xox[abpr]-[A-Za-z0-9\-]{10,})")),
    ("AWS金鑰", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GitHub Token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("Bearer Token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9\-_.=]{20,}")),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}")),
    ("密碼", re.compile(r"(?i)((?:password|passwd|pwd|secret|token|密碼|密码|口令)\s*[:=：]\s*)(\S+)")),
    ("身分證號", re.compile(r"(?<!\d)\d{6}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)")),
    ("手機號", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    ("Email", re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")),
]

CARD = re.compile(r"(?<!\d)(?:\d[ \-]?){15,18}\d(?!\d)")
SENSITIVE_FILE = re.compile(r"(?i)(?:^|[\\/])(?:\.env(?:\.[\w-]+)?|id_rsa|id_ed25519|id_ecdsa|[^\\/]*\.(?:pem|key|pfx|p12|kdbx|ppk)|credentials[^\\/]*|secrets?\.[\w]+)$")


def _luhn(num):
    digits = [int(c) for c in num if c.isdigit()]
    s = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2:
            d *= 2
            if d > 9:
                d -= 9
        s += d
    return s % 10 == 0


def is_sensitive_path(path):
    return bool(SENSITIVE_FILE.search(str(path).strip()))


def scan(text, private_paths=()):
    """返回 {"text": 遮罩後文字, "findings": {類型: 次數}, "blocked": 原因或 None}。"""
    findings = {}
    for name, rx in BLOCK_PATTERNS:
        if rx.search(text):
            return {"text": "", "findings": {name: 1}, "blocked": f"內容包含{name}，已攔截，不會發送到雲端"}

    def bump(name, n=1):
        findings[name] = findings.get(name, 0) + n

    for name, rx in REDACT_PATTERNS:
        if name == "密碼":
            text, n = rx.subn(lambda m: m.group(1) + "[已遮罩:密碼]", text)
        else:
            text, n = rx.subn(f"[已遮罩:{name}]", text)
        if n:
            bump(name, n)

    def card_sub(m):
        if _luhn(m.group(0)):
            bump("銀行卡號")
            return "[已遮罩:銀行卡號]"
        return m.group(0)

    text = CARD.sub(card_sub, text)
    user = os.environ.get("USERNAME") or ""
    if len(user) >= 3:
        text, n = re.subn(rf"(?i)(\\Users\\|/Users/|/home/){re.escape(user)}\b", r"\1<user>", text)
        if n:
            bump("使用者名稱", n)
    for p in private_paths or []:
        if p and p in text:
            bump("私密路徑", text.count(p))
            text = text.replace(p, "[私密路徑]")
    return {"text": text, "findings": findings, "blocked": None}
