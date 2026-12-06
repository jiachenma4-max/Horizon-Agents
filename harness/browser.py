"""browser_check 用的無頭瀏覽器：用 Edge（Chromium）打開頁面，收集主控台訊息和未捕捉的錯誤，
模擬按鍵、執行 JS、截圖。純標準庫：自帶一個最小的 WebSocket 客戶端，走 Chrome DevTools Protocol。"""
import base64
import json
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import ProxyHandler, build_opener

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
EDGE_PATHS = [
    os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
    os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
    os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
    os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
]
# 按鍵名 → (key, code, Windows 虛擬鍵碼, 輸入的文字)
SPECIAL_KEYS = {
    "ArrowUp": ("ArrowUp", "ArrowUp", 38, ""), "ArrowDown": ("ArrowDown", "ArrowDown", 40, ""),
    "ArrowLeft": ("ArrowLeft", "ArrowLeft", 37, ""), "ArrowRight": ("ArrowRight", "ArrowRight", 39, ""),
    "Enter": ("Enter", "Enter", 13, "\r"), "Space": (" ", "Space", 32, " "), "Escape": ("Escape", "Escape", 27, ""),
    "Tab": ("Tab", "Tab", 9, ""), "Backspace": ("Backspace", "Backspace", 8, ""), "Delete": ("Delete", "Delete", 46, ""),
    "Home": ("Home", "Home", 36, ""), "End": ("End", "End", 35, ""), "PageUp": ("PageUp", "PageUp", 33, ""),
    "PageDown": ("PageDown", "PageDown", 34, ""), "Shift": ("Shift", "ShiftLeft", 16, ""),
}


class BrowserError(Exception):
    pass


def find_browser(custom=None):
    for p in ([custom] if custom else []) + EDGE_PATHS:
        if p and Path(p).is_file():
            return p
    raise BrowserError("找不到 Edge 或 Chrome（config.json exec.browser 可以填瀏覽器的完整路徑）")


class _WebSocket:
    """只夠 CDP 用的 WebSocket 客戶端：文字幀、分片、ping。"""

    def __init__(self, url, timeout=15):
        u = urlparse(url)
        self.sock = socket.create_connection((u.hostname, u.port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET {u.path} HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(req.encode())
        self.buf = bytearray()
        while b"\r\n\r\n" not in self.buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise BrowserError("DevTools 連線被關閉")
            self.buf += chunk
        head, _, rest = bytes(self.buf).partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise BrowserError("DevTools 握手失敗：" + head.split(b"\r\n")[0].decode(errors="replace"))
        self.buf = bytearray(rest)

    def _frame(self, op, data):
        hdr = bytearray([0x80 | op])
        n = len(data)
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126)
            hdr += struct.pack(">H", n)
        else:
            hdr.append(0x80 | 127)
            hdr += struct.pack(">Q", n)
        mask = os.urandom(4)
        body = bytearray(data)
        for i in range(n):
            body[i] ^= mask[i & 3]
        self.sock.sendall(bytes(hdr) + mask + bytes(body))

    def send(self, obj):
        self._frame(0x1, json.dumps(obj).encode("utf-8"))

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(max(65536, n - len(self.buf)))
            if not chunk:
                raise BrowserError("DevTools 連線被關閉")
            self.buf += chunk
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    def recv(self):
        msg = bytearray()
        while True:
            b1, b2 = self._read(2)
            op, n = b1 & 0x0F, b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            mask = self._read(4) if b2 & 0x80 else None
            data = bytearray(self._read(n))
            if mask:
                for i in range(n):
                    data[i] ^= mask[i & 3]
            if op == 0x8:
                raise BrowserError("DevTools 連線被關閉")
            if op == 0x9:
                self._frame(0xA, bytes(data))
                continue
            if op == 0xA:
                continue
            msg += data
            if b1 & 0x80:
                return json.loads(msg.decode("utf-8"))

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


class _Page:
    def __init__(self, ws):
        self.ws, self.n, self.events = ws, 0, []

    def call(self, method, params=None, timeout=20):
        self.n += 1
        mid = self.n
        self.ws.send({"id": mid, "method": method, "params": params or {}})
        end = time.time() + timeout
        while True:
            left = end - time.time()
            if left <= 0:
                raise BrowserError(f"{method} 逾時")
            self.ws.sock.settimeout(left)
            try:
                m = self.ws.recv()
            except socket.timeout:
                raise BrowserError(f"{method} 逾時")
            if m.get("id") == mid:
                if "error" in m:
                    raise BrowserError(f"{method}：{m['error'].get('message')}")
                return m.get("result", {})
            if "method" in m:
                self.events.append(m)

    def pump(self, seconds, until=None):
        """收事件 seconds 秒；until(event) 為真時提前返回 True。"""
        end = time.time() + seconds
        while True:
            left = end - time.time()
            if left <= 0:
                return False
            self.ws.sock.settimeout(left)
            try:
                m = self.ws.recv()
            except socket.timeout:
                return False
            if "method" in m:
                self.events.append(m)
                if until and until(m):
                    return True


def _arg_text(a):
    if "value" in a:
        v = a["value"]
        return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return a.get("description") or a.get("unserializableValue") or a.get("type", "")


def _logs(events):
    out = []
    for e in events:
        m, p = e["method"], e.get("params", {})
        if m == "Runtime.consoleAPICalled":
            frame = ((p.get("stackTrace") or {}).get("callFrames") or [{}])[0]
            where = f"（{Path(urlparse(frame.get('url', '')).path).name}:{frame.get('lineNumber', 0) + 1}）" if frame.get("url") else ""
            out.append((p.get("type", "log"), " ".join(_arg_text(a) for a in p.get("args", []))[:600] + where))
        elif m == "Runtime.exceptionThrown":
            d = p.get("exceptionDetails", {})
            desc = (d.get("exception") or {}).get("description") or d.get("text", "")
            where = f"（{Path(urlparse(d.get('url', '')).path).name}:{d.get('lineNumber', 0) + 1}）" if d.get("url") else ""
            out.append(("未捕捉的錯誤", desc[:900] + where))
        elif m == "Log.entryAdded":
            en = p.get("entry", {})
            if en.get("level") in ("error", "warning"):
                out.append((en.get("level"), (en.get("text", "") + (f" {en['url']}" if en.get("url") else ""))[:600]))
    return out


def _key_events(name):
    if name in SPECIAL_KEYS:
        key, code, vk, text = SPECIAL_KEYS[name]
    elif len(name) == 1:
        ch = name
        key, text = ch, ch
        code = f"Key{ch.upper()}" if ch.isalpha() else f"Digit{ch}" if ch.isdigit() else ""
        vk = ord(ch.upper()) if ch.isalnum() else 0
    else:
        raise BrowserError(f"不認識的按鍵：{name}（可用：{', '.join(SPECIAL_KEYS)}，或單個字母 / 數字）")
    down = {"type": "keyDown" if text else "rawKeyDown", "key": key, "code": code, "windowsVirtualKeyCode": vk,
            "nativeVirtualKeyCode": vk}
    if text:
        down["text"] = text
    up = {"type": "keyUp", "key": key, "code": code, "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk}
    return down, up


def check(url, shot_path=None, wait_ms=1500, keys=None, key_interval_ms=150, script=None, width=1024, height=768,
          browser=None, stop=None):
    """打開 url，返回 dict：ok、error、title、text、logs、script_result、screenshot。"""
    exe = find_browser(browser)
    profile = tempfile.mkdtemp(prefix="horizon-browser-")
    proc = subprocess.Popen([exe, "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={profile}",
                             "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--mute-audio",
                             "--disable-background-networking", f"--window-size={width},{height}", "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    ws = page = None
    res = {"ok": False, "error": None, "title": "", "text": "", "logs": [], "script_result": None, "screenshot": None}
    try:
        port_file = Path(profile) / "DevToolsActivePort"
        for _ in range(100):
            if port_file.exists() and port_file.read_text().strip():
                break
            if proc.poll() is not None:
                raise BrowserError(f"瀏覽器啟動失敗（結束碼 {proc.returncode}）")
            time.sleep(0.1)
        else:
            raise BrowserError("瀏覽器 10 秒內沒有就緒")
        port = int(port_file.read_text().splitlines()[0])
        opener = build_opener(ProxyHandler({}))  # 本機連線不走系統代理
        targets = json.loads(opener.open(f"http://127.0.0.1:{port}/json/list", timeout=5).read())
        page_t = next((t for t in targets if t.get("type") == "page"), None)
        if not page_t:
            raise BrowserError("找不到瀏覽器分頁")
        ws = _WebSocket(page_t["webSocketDebuggerUrl"])
        page = _Page(ws)
        for m in ("Runtime.enable", "Log.enable", "Page.enable"):
            page.call(m)
        page.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False})
        nav = page.call("Page.navigate", {"url": url}, timeout=30)
        if nav.get("errorText"):
            raise BrowserError(f"打不開頁面：{nav['errorText']}")
        if not page.pump(20, until=lambda e: e["method"] == "Page.loadEventFired"):
            res["error"] = "頁面 20 秒內沒有載入完成（load 事件沒觸發），以下是目前狀態"
        page.pump(max(0, min(int(wait_ms or 0), 15000)) / 1000)
        for k in (keys or "").split():
            if stop is not None and stop.is_set():
                break
            down, up = _key_events(k)
            page.call("Input.dispatchKeyEvent", down)
            page.call("Input.dispatchKeyEvent", up)
            page.pump(max(0, min(int(key_interval_ms or 0), 5000)) / 1000)
        if script:
            # replMode：像主控台一樣允許頂層 await、多條語句，返回最後一個表達式的值
            r = page.call("Runtime.evaluate", {"expression": script, "awaitPromise": True, "returnByValue": True,
                                               "userGesture": True, "replMode": True, "timeout": 15000}, timeout=25)
            if r.get("exceptionDetails"):
                d = r["exceptionDetails"]
                res["script_result"] = "（script 拋錯）" + ((d.get("exception") or {}).get("description") or d.get("text", ""))
            else:
                v = (r.get("result") or {}).get("value")
                res["script_result"] = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, indent=1)
            page.pump(0.3)
        info = page.call("Runtime.evaluate", {"expression": "JSON.stringify({t: document.title, x: (document.body && document.body.innerText || '').slice(0, 1500)})",
                                              "returnByValue": True})
        try:
            d = json.loads((info.get("result") or {}).get("value") or "{}")
            res["title"], res["text"] = d.get("t", ""), d.get("x", "")
        except ValueError:
            pass
        if shot_path:
            png = page.call("Page.captureScreenshot", {"format": "png"}, timeout=30)["data"]
            Path(shot_path).write_bytes(base64.b64decode(png))
            res["screenshot"] = str(shot_path)
        res["logs"] = _logs(page.events)
        res["ok"] = True
        try:
            page.call("Browser.close", timeout=3)
        except BrowserError:
            pass
    except (BrowserError, OSError, ValueError) as e:
        res["error"] = str(e)
        if page:
            res["logs"] = _logs(page.events)
    finally:
        if ws:
            ws.close()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        for _ in range(10):
            shutil.rmtree(profile, ignore_errors=True)
            if not Path(profile).exists():
                break
            time.sleep(0.3)
    return res
