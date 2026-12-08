"""Horizon 自己的瀏覽器（browser 工具）：一個獨立的 Edge（自己的設定檔、自己的視窗），用 DevTools 協定操作。

點擊、打字都直接送進網頁，不動使用者的滑鼠鍵盤；視窗被擋住、不在最前面也照常工作。
和使用者的瀏覽器完全分開：登入狀態、Cookie 存在 data/own-browser/，不會碰到使用者自己的帳號。
"""
import base64
import json
import subprocess
import threading
import time
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

from .browser import NO_WINDOW, BrowserError, _Page, _WebSocket, find_browser
from .config import DATA

PROFILE = DATA / "own-browser"
_opener = build_opener(ProxyHandler({}))   # 本機連線不走系統代理

# 給模型看的可操作元素：按鈕、連結、輸入框……每個編上號，點擊時用 ref 指定，不用估座標
_READ_JS = r"""
(() => {
  const W = innerWidth, H = innerHeight, out = [];
  const sel = 'a[href],button,input,textarea,select,summary,[role=button],[role=link],[role=tab],[role=checkbox],[role=menuitem],[onclick],[contenteditable=true],label';
  document.querySelectorAll('[data-hz-ref]').forEach(e => e.removeAttribute('data-hz-ref'));
  let n = 0;
  for (const e of document.querySelectorAll(sel)) {
    const r = e.getBoundingClientRect();
    if (r.width < 2 || r.height < 2 || r.bottom < 0 || r.right < 0 || r.top > H || r.left > W) continue;
    const st = getComputedStyle(e); if (st.visibility === 'hidden' || st.display === 'none' || +st.opacity === 0) continue;
    const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
    const top = document.elementFromPoint(Math.min(W - 1, Math.max(0, cx)), Math.min(H - 1, Math.max(0, cy)));
    if (top && top !== e && !e.contains(top) && !top.contains(e)) continue;   // 被別的東西蓋住
    n++; e.setAttribute('data-hz-ref', n);
    let label = (e.getAttribute('aria-label') || e.innerText || e.value || e.placeholder || e.title || e.alt || e.name || '').trim().replace(/\s+/g, ' ');
    const tag = e.tagName.toLowerCase() + (e.type && e.tagName === 'INPUT' ? ':' + e.type : '');
    out.push(`[${n}] ${tag} 「${label.slice(0, 60)}」 @(${Math.round(cx / W * 1000)},${Math.round(cy / H * 1000)})`);
    if (n >= 80) break;
  }
  const text = (document.body ? document.body.innerText : '').replace(/\n{3,}/g, '\n\n').slice(0, 3000);
  return JSON.stringify({title: document.title, url: location.href, items: out, text});
})()
"""

# 標記用：看得見的可操作元素和它們的框（0–1000 相對視窗座標）
_ELEMS_JS = r"""
(() => {
  const W = innerWidth, H = innerHeight, out = [];
  const sel = 'a[href],button,input,textarea,select,summary,[role=button],[role=link],[role=tab],[role=checkbox],[role=menuitem],[onclick],[contenteditable=true]';
  for (const e of document.querySelectorAll(sel)) {
    let r = e.getBoundingClientRect();
    if (e.tagName === 'INPUT' && (e.type === 'radio' || e.type === 'checkbox') && e.labels && e.labels[0]) r = e.labels[0].getBoundingClientRect();
    if (r.width < 2 || r.height < 2 || r.bottom < 0 || r.right < 0 || r.top > H || r.left > W) continue;
    const st = getComputedStyle(e); if (st.visibility === 'hidden' || st.display === 'none' || +st.opacity === 0) continue;
    const cx = Math.min(W - 1, Math.max(0, r.left + r.width / 2)), cy = Math.min(H - 1, Math.max(0, r.top + r.height / 2));
    const top = document.elementFromPoint(cx, cy);
    if (top && top !== e && !e.contains(top) && !top.contains(e) && !(e.labels && [...e.labels].some(l => l.contains(top)))) continue;
    let label = (e.getAttribute('aria-label') || (e.labels && e.labels[0] && e.labels[0].innerText) || e.innerText || e.value || e.placeholder || e.title || e.name || '').trim().replace(/\s+/g, ' ');
    const tag = e.tagName.toLowerCase() + (e.tagName === 'INPUT' ? ':' + e.type : '');
    out.push({label: label.slice(0, 40), kind: tag, box: [r.left / W * 1000, r.top / H * 1000, r.right / W * 1000, r.bottom / H * 1000]});
    if (out.length >= 40) break;
  }
  return JSON.stringify(out);
})()
"""

# 把標記畫在網頁最上層（截完圖馬上移除，不影響網頁本身）
_OVERLAY_JS = r"""
((marks, click) => {
  const W = innerWidth, H = innerHeight, root = document.createElement('div');
  root.id = '__hz_marks'; root.style.cssText = 'position:fixed;left:0;top:0;width:100vw;height:100vh;pointer-events:none;z-index:2147483647';
  for (const m of marks) {
    const [x0, y0, x1, y1] = m.box, ch = m.kind === '變化', col = ch ? '#00c8ff' : '#ff9f1a';
    const b = document.createElement('div');
    b.style.cssText = `position:absolute;left:${x0 / 1000 * W - 2}px;top:${y0 / 1000 * H - 2}px;width:${(x1 - x0) / 1000 * W + 4}px;height:${(y1 - y0) / 1000 * H + 4}px;border:2px ${ch ? 'solid' : 'dashed'} ${col};border-radius:3px`;
    const t = document.createElement('div');
    t.textContent = m.id;
    const ly = y0 / 1000 * H - 18;
    t.style.cssText = `position:absolute;left:${x1 / 1000 * W - 2}px;top:${ly < 0 ? y1 / 1000 * H + 2 : ly}px;background:${col};color:#000;font:bold 13px/16px Arial,sans-serif;padding:0 3px;border-radius:3px`;
    root.append(b, t);
  }
  // 刻度尺：上邊和左邊每 100 一格標上 0–1000 座標，模型對照刻度讀座標，不用憑感覺估
  for (let v = 100; v < 1000; v += 100) {
    const tx = document.createElement('div'), ty = document.createElement('div'), lx = document.createElement('div'), ly = document.createElement('div');
    tx.textContent = v; ty.textContent = v;
    const lab = 'position:absolute;background:rgba(255,255,255,.85);color:#c00;font:bold 11px/13px Arial,sans-serif;padding:0 2px;border-radius:2px';
    tx.style.cssText = `${lab};left:${v / 1000 * W - 11}px;top:0`;
    ty.style.cssText = `${lab};left:0;top:${v / 1000 * H - 6}px`;
    lx.style.cssText = `position:absolute;left:${v / 1000 * W}px;top:13px;width:1px;height:8px;background:#c00`;
    ly.style.cssText = `position:absolute;top:${v / 1000 * H}px;left:24px;height:1px;width:8px;background:#c00`;
    root.append(lx, ly, tx, ty);
  }
  if (click) {
    const c = document.createElement('div');
    c.style.cssText = `position:absolute;left:${click[0] / 1000 * W - 11}px;top:${click[1] / 1000 * H - 11}px;width:18px;height:18px;border:3px solid #ff2020;border-radius:50%`;
    root.append(c);
  }
  document.documentElement.append(root);
  return true;
})
"""

MOD = {"alt": 1, "ctrl": 2, "control": 2, "meta": 4, "cmd": 4, "shift": 8}
KEYS = {"enter": ("Enter", 13, "\r"), "esc": ("Escape", 27, ""), "escape": ("Escape", 27, ""), "tab": ("Tab", 9, ""),
        "space": (" ", 32, " "), "backspace": ("Backspace", 8, ""), "delete": ("Delete", 46, ""),
        "up": ("ArrowUp", 38, ""), "down": ("ArrowDown", 40, ""), "left": ("ArrowLeft", 37, ""), "right": ("ArrowRight", 39, ""),
        "arrowup": ("ArrowUp", 38, ""), "arrowdown": ("ArrowDown", 40, ""), "arrowleft": ("ArrowLeft", 37, ""),
        "arrowright": ("ArrowRight", 39, ""), "home": ("Home", 36, ""), "end": ("End", 35, ""), "pageup": ("PageUp", 33, ""),
        "pagedown": ("PageDown", 34, ""), **{f"f{i}": (f"F{i}", 111 + i, "") for i in range(1, 13)}}


def _key_parts(combo):
    parts = [p.strip() for p in (combo or "").split("+") if p.strip()]
    if not parts:
        raise BrowserError("key 不能是空的")
    mods, main = 0, parts[-1]
    for p in parts[:-1]:
        if p.lower() not in MOD:
            raise BrowserError(f"不認識的修飾鍵：{p}")
        mods |= MOD[p.lower()]
    low = main.lower()
    if low in KEYS:
        key, vk, text = KEYS[low]
    elif len(main) == 1:
        key, text = main, main
        vk = ord(main.upper()) if main.isalnum() else 0
    else:
        raise BrowserError(f"不認識的按鍵：{main}")
    code = (f"Key{main.upper()}" if len(main) == 1 and main.isalpha() else f"Digit{main}" if len(main) == 1 and main.isdigit()
            else key)
    if mods & ~8:
        text = ""   # 有 Ctrl / Alt 時不輸入文字（Ctrl+A 是全選，不是打一個 a）
    return mods, key, code, vk, text


class OwnBrowser:
    def __init__(self, cfg):
        self.cfg = cfg
        self.proc = None
        self.port = None
        self.tabs = {}      # sid -> {"page": _Page, "ws": _WebSocket, "id": target id}
        self.lock = threading.Lock()

    def bcfg(self):
        return self.cfg.get("browser", {})

    # ----- 啟動 -----
    def _alive(self):
        if not self.port:
            return False
        try:
            _opener.open(f"http://127.0.0.1:{self.port}/json/version", timeout=2).read()
            return True
        except OSError:
            return False

    def start(self):
        if self._alive():
            return
        self.tabs = {}
        exe = find_browser(self.cfg.get("exec", {}).get("browser"))
        PROFILE.mkdir(parents=True, exist_ok=True)
        port_file = PROFILE / "DevToolsActivePort"
        try:   # 上次 Horizon 開的瀏覽器還在：直接接上（同一個設定檔不能再開第二個）
            self.port = int(port_file.read_text().splitlines()[0])
            if self._alive():
                return
        except (OSError, ValueError, IndexError):
            pass
        self.port = None
        try:
            port_file.unlink()
        except OSError:
            pass
        w, h = int(self.bcfg().get("width", 1280)), int(self.bcfg().get("height", 900))
        args = [exe, "--remote-debugging-port=0", f"--user-data-dir={PROFILE}", "--no-first-run", "--no-default-browser-check",
                "--disable-extensions", f"--window-size={w},{h}", "--disable-features=Translate,msEdgeSidebarV2",
                # 視窗被擋住、在背景時照常渲染（不然截圖會卡住、計時器變慢）
                "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
                "--disable-background-timer-throttling", "about:blank"]
        if self.bcfg().get("headless"):
            args.insert(1, "--headless=new")
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
        for _ in range(150):
            if port_file.exists() and port_file.read_text().strip():
                break
            if self.proc.poll() is not None:
                raise BrowserError(f"瀏覽器啟動失敗（結束碼 {self.proc.returncode}）。可能是上次的 Horizon 瀏覽器還開著，關掉再試")
            time.sleep(0.1)
        else:
            raise BrowserError("瀏覽器 15 秒內沒有就緒")
        self.port = int(port_file.read_text().splitlines()[0])

    def page(self, sid):
        with self.lock:
            self.start()
            t = self.tabs.get(sid)
            if t:
                try:
                    t["page"].call("Runtime.evaluate", {"expression": "1", "returnByValue": True}, timeout=5)
                    return t["page"]
                except (BrowserError, OSError):
                    t["ws"].close()
                    self.tabs.pop(sid, None)
            # 第一個會話用瀏覽器開著的分頁，之後的會話各開一個新分頁。
            # 接上一個不是這次開的瀏覽器（Horizon 重啟過）時，舊分頁都是沒人管的：只留一個，其餘關掉，免得對局開在背景分頁裏
            targets = [x for x in json.loads(_opener.open(f"http://127.0.0.1:{self.port}/json/list", timeout=5).read())
                       if x.get("type") == "page"]
            used = {x["id"] for x in self.tabs.values()}
            if not self.tabs and len(targets) > 1:
                for x in targets[1:]:
                    try:
                        _opener.open(f"http://127.0.0.1:{self.port}/json/close/{x['id']}", timeout=3).read()
                    except OSError:
                        pass
                targets = targets[:1]
            blank = (targets[0] if not self.tabs and targets else
                     next((x for x in targets if x["id"] not in used and x.get("url") == "about:blank"), None))
            if not blank:
                blank = json.loads(_opener.open(Request(f"http://127.0.0.1:{self.port}/json/new?about:blank", method="PUT"),
                                                timeout=5).read())
            ws = _WebSocket(blank["webSocketDebuggerUrl"])
            pg = _Page(ws)
            for m in ("Page.enable", "Runtime.enable"):
                pg.call(m)
            try:   # 不讓網頁自己下載檔案
                pg.call("Page.setDownloadBehavior", {"behavior": "deny"})
            except BrowserError:
                pass
            self.tabs[sid] = {"page": pg, "ws": ws, "id": blank["id"]}
            self._front(pg)
            return pg

    @staticmethod
    def _front(pg):
        """把這個分頁切到前台：瀏覽器不渲染背景分頁，截不到最新畫面，硬截還會讓視窗閃爍。"""
        try:
            pg.call("Page.bringToFront", timeout=5)
        except BrowserError:
            pass

    def close(self, sid=None):
        with self.lock:
            for k in ([sid] if sid else list(self.tabs)):
                t = self.tabs.pop(k, None)
                if t:
                    try:
                        _opener.open(f"http://127.0.0.1:{self.port}/json/close/{t['id']}", timeout=3).read()
                    except OSError:
                        pass
                    t["ws"].close()

    # ----- 頁面 -----
    def _dialogs(self, pg):
        """網頁彈出 alert / confirm 時一律按取消（confirm 常常是「確定刪除嗎」），把內容告訴模型。"""
        notes = []
        for e in pg.events:
            if e.get("method") == "Page.javascriptDialogOpening":
                msg = e["params"].get("message", "")
                try:
                    pg.call("Page.handleJavaScriptDialog", {"accept": e["params"].get("type") == "alert"})
                except BrowserError:
                    pass
                notes.append(f"網頁彈出了對話框（{e['params'].get('type')}）：「{msg[:200]}」，已自動關掉"
                             + ("（按了取消）" if e["params"].get("type") != "alert" else ""))
        pg.events = [e for e in pg.events if e.get("method") != "Page.javascriptDialogOpening"][-50:]
        return notes

    def navigate(self, sid, url):
        pg = self.page(sid)
        pg.events = []
        nav = pg.call("Page.navigate", {"url": url}, timeout=30)
        if nav.get("errorText"):
            raise BrowserError(f"打不開：{nav['errorText']}")
        pg.pump(15, until=lambda e: e["method"] == "Page.loadEventFired")
        pg.pump(0.5)
        self._front(pg)
        return self._dialogs(pg)

    def viewport(self, pg):
        m = pg.call("Page.getLayoutMetrics")
        v = m.get("cssLayoutViewport") or m.get("layoutViewport")
        return v["clientWidth"], v["clientHeight"]

    def _frame(self, pg, max_w, max_h):
        """取一幀畫面（PNG bytes）。用畫面串流（screencast）而不是 captureScreenshot：串流直接拿合成好的畫面，
        不會臨時改渲染尺寸，可見視窗不會閃爍；每幀約 0.02 秒。"""
        vis = pg.call("Runtime.evaluate", {"expression": "document.visibilityState", "returnByValue": True})["result"].get("value")
        if vis != "visible":
            self._front(pg)
        pg.events = [e for e in pg.events if e.get("method") != "Page.screencastFrame"]
        pg.call("Page.startScreencast", {"format": "png", "maxWidth": int(max_w), "maxHeight": int(max_h), "everyNthFrame": 1})
        try:
            pg.pump(4, until=lambda e: e["method"] == "Page.screencastFrame")
        finally:
            pg.call("Page.stopScreencast")
        frames = [e for e in pg.events if e.get("method") == "Page.screencastFrame"]
        pg.events = [e for e in pg.events if e.get("method") != "Page.screencastFrame"]
        if not frames:   # 極少數情況（視窗被最小化）拿不到幀：退回一般截圖
            return base64.b64decode(pg.call("Page.captureScreenshot", {"format": "png"}, timeout=30)["data"])
        for f in frames:
            try:
                pg.call("Page.screencastFrameAck", {"sessionId": f["params"]["sessionId"]})
            except BrowserError:
                pass
        return base64.b64decode(frames[-1]["params"]["data"])

    def screenshot(self, sid, path, max_px=1_000_000):
        pg = self.page(sid)
        w, h = self.viewport(pg)
        k = min(1.0, (max_px / max(1, w * h)) ** 0.5)
        Path(path).write_bytes(self._frame(pg, w * k, h * k))
        return self._dialogs(pg)

    def elements(self, sid):
        pg = self.page(sid)
        r = pg.call("Runtime.evaluate", {"expression": _ELEMS_JS, "returnByValue": True}, timeout=15)
        return json.loads((r.get("result") or {}).get("value") or "[]")

    def low(self, sid):
        """比對用的低解析度截圖：(w, h, bpp, bytes)。"""
        from .marks import LOW_W, png_rgb
        pg = self.page(sid)
        w, h = self.viewport(pg)
        return png_rgb(self._frame(pg, LOW_W, LOW_W * h / max(w, 1) + 1))

    def marked_screenshot(self, sid, path, marks, click=None, max_px=1_000_000):
        """截圖時把標記編號和上次點擊位置疊在網頁最上層，截完立刻移除（使用者只會看到一瞬間）。"""
        pg = self.page(sid)
        args = json.dumps([[{"id": m["id"], "kind": m["kind"], "box": list(m["box"])} for m in marks], click])
        pg.call("Runtime.evaluate", {"expression": f"({_OVERLAY_JS.strip()})(...{args})", "returnByValue": True})
        try:   # 等兩個動畫幀，確保標記已經畫上去
            pg.call("Runtime.evaluate", {"expression": "new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))",
                                         "awaitPromise": True}, timeout=5)
            return self.screenshot(sid, path, max_px)
        finally:
            pg.call("Runtime.evaluate", {"expression": "document.getElementById('__hz_marks')?.remove()"})

    _SIG_JS = r"""
(() => {
  let s = document.title + '|' + location.href + '|' + (document.body ? document.body.innerText.slice(0, 4000) : '');
  const c = document.createElement('canvas'); c.width = 24; c.height = 24; const g = c.getContext('2d', {willReadFrequently: true});
  for (const cv of document.querySelectorAll('canvas')) {
    try { g.clearRect(0, 0, 24, 24); g.drawImage(cv, 0, 0, 24, 24); const d = g.getImageData(0, 0, 24, 24).data;
          let h = 0; for (let i = 0; i < d.length; i++) h = (h * 31 + d[i]) | 0; s += '|' + h; } catch (e) {}
  }
  let h = 0; for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0;
  return h;
})()
"""

    def has_text(self, sid, text):
        pg = self.page(sid)
        return bool(pg.call("Runtime.evaluate", {"expression": f"(document.body ? document.body.innerText : '').includes({json.dumps(text)})",
                                                 "returnByValue": True})["result"].get("value"))

    def text_head(self, sid, n=160):
        """網頁開頭的文字（狀態列、標題這類），附在每次觀測裏，模型不用只靠看圖判斷狀態。"""
        pg = self.page(sid)
        v = pg.call("Runtime.evaluate", {"expression": r"(document.body ? document.body.innerText : '').replace(/\s+/g, ' ').trim()",
                                         "returnByValue": True})["result"].get("value") or ""
        return v[:n] + ("…" if len(v) > n else "")

    def thumb(self, sid):
        """畫面「指紋」：網頁文字 + 每個畫布的縮圖雜湊。在網頁裏算，不截圖，等待時每 0.5 秒查一次也不會閃。"""
        pg = self.page(sid)
        return pg.call("Runtime.evaluate", {"expression": self._SIG_JS, "returnByValue": True})["result"].get("value")

    def read(self, sid):
        pg = self.page(sid)
        r = pg.call("Runtime.evaluate", {"expression": _READ_JS, "returnByValue": True}, timeout=15)
        return json.loads(r["result"]["value"]), self._dialogs(pg)

    def ref_point(self, sid, ref):
        """元素編號 → 視窗裏的 CSS 座標（先捲到看得見）。"""
        pg = self.page(sid)
        js = (f"(() => {{ const e = document.querySelector('[data-hz-ref=\"{int(ref)}\"]'); if (!e) return null;"
              "e.scrollIntoView({block: 'center', inline: 'center'}); const r = e.getBoundingClientRect();"
              "return [r.left + r.width / 2, r.top + r.height / 2]; })()")
        v = pg.call("Runtime.evaluate", {"expression": js, "returnByValue": True})["result"].get("value")
        if not v:
            raise BrowserError(f"找不到元素 [{ref}]（頁面可能變了），先 action=\"read\" 重新編號")
        return v

    def norm_point(self, sid, x, y):
        pg = self.page(sid)
        w, h = self.viewport(pg)
        x, y = float(x), float(y)
        if not (0 <= x <= 1000 and 0 <= y <= 1000):
            raise BrowserError(f"座標 ({x:g}, {y:g}) 超出 0–1000 範圍")
        return x / 1000 * w, y / 1000 * h

    def click(self, sid, x, y, button="left", clicks=1):
        pg = self.page(sid)
        pg.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
        for i in range(1, clicks + 1):
            for t in ("mousePressed", "mouseReleased"):
                pg.call("Input.dispatchMouseEvent", {"type": t, "x": x, "y": y, "button": button, "clickCount": i})
        pg.pump(0.05)
        return self._dialogs(pg)

    def move(self, sid, x, y):
        self.page(sid).call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})

    def drag(self, sid, a, b, steps=12):
        pg = self.page(sid)
        pg.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": a[0], "y": a[1]})
        pg.call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": a[0], "y": a[1], "button": "left", "clickCount": 1})
        for i in range(1, steps + 1):
            pg.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": a[0] + (b[0] - a[0]) * i / steps,
                                                 "y": a[1] + (b[1] - a[1]) * i / steps, "button": "left", "buttons": 1})
            time.sleep(0.015)
        pg.call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": b[0], "y": b[1], "button": "left", "clickCount": 1})

    def scroll(self, sid, x, y, amount, horizontal=False):
        self.page(sid).call("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": x, "y": y,
                                                         "deltaX": amount * 100 if horizontal else 0,
                                                         "deltaY": 0 if horizontal else amount * 100})

    def type_text(self, sid, text):
        self.page(sid).call("Input.insertText", {"text": text})

    def key(self, sid, combo, repeat=1, hold=0.0):
        pg = self.page(sid)
        mods, key, code, vk, text = _key_parts(combo)
        for _ in range(repeat):
            down = {"type": "keyDown" if text else "rawKeyDown", "modifiers": mods, "key": key, "code": code,
                    "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk}
            if text:
                down["text"] = text
            pg.call("Input.dispatchKeyEvent", down)
            if hold:
                time.sleep(hold)
            pg.call("Input.dispatchKeyEvent", {"type": "keyUp", "modifiers": mods, "key": key, "code": code,
                                               "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk})
            time.sleep(0.03)
        return self._dialogs(pg)

    def back(self, sid):
        pg = self.page(sid)
        pg.call("Runtime.evaluate", {"expression": "history.back()"})
        pg.pump(2, until=lambda e: e["method"] == "Page.loadEventFired")
        return self._dialogs(pg)

    def url(self, sid):
        pg = self.page(sid)
        return pg.call("Runtime.evaluate", {"expression": "location.href + '\\n' + document.title", "returnByValue": True})["result"].get("value", "")
