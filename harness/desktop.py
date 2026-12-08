"""桌面操作（computer use）的 Windows 底層：列視窗、聚焦、截圖、滑鼠、鍵盤。只用 ctypes，不需要第三方套件。

安全邊界寫在這裏，不靠模型自覺：
- 一次只操作一個「目標視窗」；座標換算後落在目標視窗客戶區外的點擊一律拒絕；
- 每次送出輸入前確認目標視窗在最前面（不在就先把它叫到前面，叫不回來就拒絕），鍵盤輸入不會打到別的視窗；
- 緊急停止：使用者把滑鼠移到螢幕左上角，之後的操作全部拒絕，直到使用者發下一條消息；
- 一次操作裏有多個步驟（拖曳、連點）時，發現滑鼠被使用者移開就立即中止。
"""
import ctypes
import struct
import sys
import time
import zlib
from ctypes import wintypes

IS_WIN = sys.platform == "win32"


class DesktopError(Exception):
    pass


if IS_WIN:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    try:
        dwmapi = ctypes.WinDLL("dwmapi")
    except OSError:
        dwmapi = None

    # 以實際像素工作：不然 125%/150% 縮放的螢幕上，截圖和點擊座標會對不上
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))   # PER_MONITOR_AWARE_V2
    except (AttributeError, OSError):
        try:
            ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            pass

    ULONG_PTR = ctypes.c_size_t

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                    ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.WindowFromPoint.argtypes = [wintypes.POINT]
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.SetStretchBltMode.argtypes = [wintypes.HDC, ctypes.c_int]
    gdi32.SetBrushOrgEx.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
    gdi32.StretchBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                 wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
    gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                                ctypes.c_void_p, wintypes.UINT]
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    kernel32.GetCurrentProcessId.restype = wintypes.DWORD
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                             ctypes.POINTER(wintypes.DWORD)]

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOUSEEVENTF_MOVE, MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0001, 0x0002, 0x0004
MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP = 0x0008, 0x0010, 0x0020, 0x0040
MOUSEEVENTF_WHEEL, MOUSEEVENTF_HWHEEL = 0x0800, 0x1000
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE, KEYEVENTF_SCANCODE = 0x0001, 0x0002, 0x0004, 0x0008
BUTTONS = {"left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP), "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
           "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP)}

VK = {"backspace": 0x08, "tab": 0x09, "enter": 0x0D, "return": 0x0D, "shift": 0x10, "ctrl": 0x11, "control": 0x11,
      "alt": 0x12, "pause": 0x13, "capslock": 0x14, "esc": 0x1B, "escape": 0x1B, "space": 0x20, "pageup": 0x21,
      "pagedown": 0x22, "end": 0x23, "home": 0x24, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
      "insert": 0x2D, "delete": 0x2E, "del": 0x2E, "win": 0x5B, "lwin": 0x5B, "rwin": 0x5C, "apps": 0x5D, "menu": 0x5D,
      "numlock": 0x90, "scrolllock": 0x91, "printscreen": 0x2C, "lshift": 0xA0, "rshift": 0xA1, "lctrl": 0xA2,
      "rctrl": 0xA3, "lalt": 0xA4, "ralt": 0xA5,
      ";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0, "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE}
VK.update({f"f{i}": 0x6F + i for i in range(1, 25)})
VK.update({c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"})
VK.update({f"num{i}": 0x60 + i for i in range(10)})
EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D, 0xA3, 0xA5, 0x90, 0x2C}
ALIASES = {"arrowup": "up", "arrowdown": "down", "arrowleft": "left", "arrowright": "right", "pgup": "pageup",
           "pgdn": "pagedown", "cmd": "win", "super": "win", "windows": "win", "meta": "win", "option": "alt",
           "plus": "=", "minus": "-", "comma": ",", "period": ".", "slash": "/"}


def parse_combo(combo):
    """'ctrl+shift+s' -> [0x11, 0x10, 0x53]；單個字元也可以，如 'w'、'1'、'F5'、'Esc'。"""
    s = (combo or "").strip()
    if not s:
        raise DesktopError("key 不能是空的")
    parts = [p.strip().lower() for p in (s.split("+") if s not in ("+",) else ["="])]
    out = []
    for p in parts:
        p = ALIASES.get(p, p)
        if p not in VK:
            raise DesktopError(f"不認識的按鍵：{p}（可用：字母、數字、F1–F24、enter、esc、tab、space、backspace、delete、"
                               "up/down/left/right、home/end、pageup/pagedown、shift、ctrl、alt）")
        out.append(VK[p])
    return out


# ---------------- 視窗 ----------------
def _title(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _pid(hwnd):
    pid = wintypes.DWORD()
    tid = user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value, tid


def _exe(pid):
    h = kernel32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(h)


def _elevated(pid):
    """目標進程是不是以系統管理員身份執行。是的話，普通權限的 Horizon 送的輸入會被 Windows（UIPI）擋掉。
    返回 True / False / None（查不到，多半就是提權進程）。"""
    h = kernel32.OpenProcess(0x1000, False, pid)
    if not h:
        return None
    tok = wintypes.HANDLE()
    try:
        if not advapi32.OpenProcessToken(h, 0x0008, ctypes.byref(tok)):   # TOKEN_QUERY
            return None
        val, n = wintypes.DWORD(), wintypes.DWORD()
        ok = advapi32.GetTokenInformation(tok, 20, ctypes.byref(val), 4, ctypes.byref(n))   # TokenElevation
        kernel32.CloseHandle(tok)
        return bool(val.value) if ok else None
    finally:
        kernel32.CloseHandle(h)


def _cloaked(hwnd):
    if not dwmapi:
        return False
    v = wintypes.DWORD()
    try:
        dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(v), 4)   # DWMWA_CLOAKED（隱藏的 UWP / 其他虛擬桌面）
    except OSError:
        return False
    return bool(v.value)


def client_rect(hwnd):
    """客戶區在螢幕上的位置 (left, top, width, height)，實際像素。"""
    rc = wintypes.RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(rc)):
        raise DesktopError("目標視窗已經不在了")
    pt = wintypes.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return pt.x, pt.y, rc.right - rc.left, rc.bottom - rc.top


def list_windows():
    me = kernel32.GetCurrentProcessId()
    out = []

    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or _cloaked(hwnd):
            return True
        if user32.GetWindow(hwnd, 4):        # GW_OWNER：對話框 / 浮動工具列這類附屬視窗不列
            return True
        if user32.GetWindowLongW(hwnd, -20) & 0x80:   # WS_EX_TOOLWINDOW
            return True
        title = _title(hwnd)
        if not title:
            return True
        pid, _tid = _pid(hwnd)
        exe = _exe(pid)
        try:
            _l, _t, w, h = client_rect(hwnd)
        except DesktopError:
            return True
        out.append({"hwnd": int(hwnd), "title": title, "pid": pid, "exe": exe.rsplit("\\", 1)[-1], "path": exe,
                    "w": w, "h": h, "minimized": bool(user32.IsIconic(hwnd)), "self": pid == me})
        return True
    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return out


def window_info(hwnd):
    if not user32.IsWindow(hwnd):
        raise DesktopError("目標視窗已經關閉了，用 action=\"windows\" 重新找、再 target")
    pid, _ = _pid(hwnd)
    exe = _exe(pid)
    return {"hwnd": int(hwnd), "title": _title(hwnd), "pid": pid, "exe": exe.rsplit("\\", 1)[-1], "path": exe,
            "elevated": _elevated(pid), "minimized": bool(user32.IsIconic(hwnd))}


def is_foreground(hwnd):
    fg = user32.GetForegroundWindow()
    return bool(fg) and (fg == hwnd or user32.GetAncestor(fg, 3) == hwnd)   # GA_ROOTOWNER


def focus(hwnd, timeout=1.5):
    """把目標視窗叫到最前面。Windows 不讓背景進程隨便搶焦點，所以先把輸入佇列掛到目前前景視窗的執行緒上。"""
    if not user32.IsWindow(hwnd):
        raise DesktopError("目標視窗已經關閉了")
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)   # SW_RESTORE
    if is_foreground(hwnd):
        return True
    fg = user32.GetForegroundWindow()
    me = kernel32.GetCurrentThreadId()
    fg_tid = _pid(fg)[1] if fg else 0
    attached = bool(fg_tid and fg_tid != me and user32.AttachThreadInput(me, fg_tid, True))
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(me, fg_tid, False)
    end = time.time() + timeout
    while time.time() < end:
        if is_foreground(hwnd):
            time.sleep(0.15)   # 讓視窗畫完
            return True
        time.sleep(0.05)
    # 最後一招：送一下 Alt（解除前景鎖定），再試一次
    _send([_key_input(0x12, False), _key_input(0x12, True)])
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.2)
    return is_foreground(hwnd)


# ---------------- 截圖 ----------------
def _png(width, height, bgra):
    rows = bytearray()
    stride = width * 4
    for y in range(height):
        row = bgra[y * stride:(y + 1) * stride]
        rgb = bytearray(width * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = row[2::4], row[1::4], row[0::4]
        rows += b"\x00" + rgb

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(rows), 6)) + chunk(b"IEND", b""))


def capture(left, top, width, height, out_w, out_h, overlay=None, raw=False):
    """把螢幕上 (left, top, width, height) 這塊縮放成 out_w × out_h，返回 PNG bytes。看到的就是使用者看到的。"""
    if width <= 0 or height <= 0:
        raise DesktopError("目標視窗的大小是 0（可能被最小化了）")
    sdc = user32.GetDC(None)
    mdc = gdi32.CreateCompatibleDC(sdc)
    bmp = gdi32.CreateCompatibleBitmap(sdc, out_w, out_h)
    old = gdi32.SelectObject(mdc, bmp)
    try:
        gdi32.SetStretchBltMode(mdc, 4)   # HALFTONE：縮小時不會出現鋸齒和斷線
        gdi32.SetBrushOrgEx(mdc, 0, 0, None)
        if not gdi32.StretchBlt(mdc, 0, 0, out_w, out_h, sdc, left, top, width, height, 0x00CC0020 | 0x40000000):
            raise DesktopError("截圖失敗（StretchBlt）")
        if overlay:
            overlay(mdc, out_w, out_h)
        bi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), out_w, -out_h, 1, 32, 0, 0, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(out_w * out_h * 4)
        gdi32.SelectObject(mdc, old)
        old = None
        if not gdi32.GetDIBits(mdc, bmp, 0, out_h, buf, ctypes.byref(bi), 0):
            raise DesktopError("截圖失敗（GetDIBits）")
        return (out_w, out_h, 4, buf.raw) if raw else _png(out_w, out_h, buf.raw)
    finally:
        if old:
            gdi32.SelectObject(mdc, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mdc)
        user32.ReleaseDC(None, sdc)


# ---------------- 輸入 ----------------
def _send(inputs):
    arr = (INPUT * len(inputs))(*inputs)
    n = user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
    if n != len(inputs):
        raise DesktopError("Windows 擋下了模擬輸入（目標程式可能以系統管理員身份執行，或畫面被鎖定 / 有 UAC 提示）")


def _mouse_input(flags, data=0, dx=0, dy=0):
    i = INPUT(type=INPUT_MOUSE)
    i.u.mi = MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, 0)
    return i


def _key_input(vk, up):
    scan = user32.MapVirtualKeyW(vk, 0)   # MAPVK_VK_TO_VSC：遊戲（DirectInput / Raw Input）多半只認掃描碼
    flags = KEYEVENTF_SCANCODE | (KEYEVENTF_KEYUP if up else 0) | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED else 0)
    if not scan:
        flags &= ~KEYEVENTF_SCANCODE
    i = INPUT(type=INPUT_KEYBOARD)
    i.u.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
    return i


def cursor():
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def move_to(x, y):
    user32.SetCursorPos(int(x), int(y))
    # 再送一個相對 0 的移動事件：有些程式（遊戲、Electron）只在收到滑鼠事件時才更新懸停狀態
    _send([_mouse_input(MOUSEEVENTF_MOVE)])


def button(name, down):
    d, u = BUTTONS[name]
    _send([_mouse_input(d if down else u)])


def wheel(clicks, horizontal=False):
    _send([_mouse_input(MOUSEEVENTF_HWHEEL if horizontal else MOUSEEVENTF_WHEEL, int(clicks) * 120)])


def move_rel(dx, dy):
    """相對移動（3D 遊戲轉視角用；遊戲讀的是原始滑鼠位移，不是游標位置）。"""
    _send([_mouse_input(MOUSEEVENTF_MOVE, dx=int(dx), dy=int(dy))])


def key_down(vks):
    _send([_key_input(v, False) for v in vks])


def key_up(vks):
    _send([_key_input(v, True) for v in reversed(vks)])


def type_text(text, interval=0.01, stop=None):
    for ch in text:
        if stop is not None and stop.is_set():
            raise DesktopError("被使用者停止")
        if ch == "\n":
            vk = 0x0D
            _send([_key_input(vk, False), _key_input(vk, True)])
        else:
            units = ch.encode("utf-16-le")
            ins = []
            for k in range(0, len(units), 2):
                code = int.from_bytes(units[k:k + 2], "little")
                for up in (False, True):
                    i = INPUT(type=INPUT_KEYBOARD)
                    i.u.ki = KEYBDINPUT(0, code, KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if up else 0), 0, 0)
                    ins.append(i)
            _send(ins)
        time.sleep(interval)


# ---------------- 後台模式：不動真實滑鼠鍵盤 ----------------
# 直接把滑鼠 / 鍵盤訊息投遞給目標視窗，游標不動、視窗不用在最前面。很多普通程式吃這一套；
# 但有些框架（tkinter、部分遊戲、DirectInput / Raw Input）讀的是真實的按鍵狀態，對投遞的訊息沒反應，那時只能借用真滑鼠。
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP, WM_LBUTTONDBLCLK = 0x0200, 0x0201, 0x0202, 0x0203
WM_RBUTTONDOWN, WM_RBUTTONUP, WM_MBUTTONDOWN, WM_MBUTTONUP = 0x0204, 0x0205, 0x0207, 0x0208
WM_MOUSEWHEEL, WM_MOUSEHWHEEL = 0x020A, 0x020E
WM_KEYDOWN, WM_KEYUP, WM_CHAR, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x0100, 0x0101, 0x0102, 0x0104, 0x0105
BG_BUTTONS = {"left": (WM_LBUTTONDOWN, WM_LBUTTONUP, 0x0001), "right": (WM_RBUTTONDOWN, WM_RBUTTONUP, 0x0002),
              "middle": (WM_MBUTTONDOWN, WM_MBUTTONUP, 0x0010)}

if IS_WIN:
    class GUITHREADINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD), ("hwndActive", wintypes.HWND),
                    ("hwndFocus", wintypes.HWND), ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
                    ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND), ("rcCaret", wintypes.RECT)]
    user32.ChildWindowFromPointEx.argtypes = [wintypes.HWND, wintypes.POINT, wintypes.UINT]
    user32.ChildWindowFromPointEx.restype = wintypes.HWND
    user32.MapWindowPoints.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.POINTER(wintypes.POINT), wintypes.UINT]
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(GUITHREADINFO)]
    user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    user32.GetDpiForWindow.argtypes = [wintypes.HWND]
    user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.MonitorFromWindow.restype = wintypes.HANDLE
    user32.MessageBoxTimeoutW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT, wintypes.WORD, wintypes.DWORD]


def win_scale(hwnd):
    """視窗的 DPI 縮放倍數（螢幕實際 DPI ÷ 視窗自己認為的 DPI）。不支援高 DPI 的舊程式在 150% 螢幕上是 1.5：
    它收到的訊息座標、PrintWindow 畫出來的內容都是縮放前的大小，要換算。"""
    try:
        wd = user32.GetDpiForWindow(hwnd)
        mon = user32.MonitorFromWindow(hwnd, 2)
        dx, dy = ctypes.c_uint(), ctypes.c_uint()
        ctypes.WinDLL("shcore").GetDpiForMonitor(mon, 0, ctypes.byref(dx), ctypes.byref(dy))
        return dx.value / wd if wd and dx.value else 1.0
    except (AttributeError, OSError):
        return 1.0


def _lp(x, y):
    return ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)


def _child_at(hwnd, cx, cy):
    """客戶區座標 (cx, cy) 底下最深的子視窗，和換算到它自己客戶區的座標。"""
    sc = win_scale(hwnd)
    pt = wintypes.POINT(int(cx), int(cy))
    while True:
        c = user32.ChildWindowFromPointEx(hwnd, pt, 0x0001 | 0x0004)   # 跳過隱藏的 / 透明的
        if not c or c == hwnd:
            return hwnd, int(pt.x / sc), int(pt.y / sc)
        p = wintypes.POINT(pt.x, pt.y)
        user32.MapWindowPoints(hwnd, c, ctypes.byref(p), 1)
        hwnd, pt = c, p


def _post(hwnd, msg, wp, lp):
    if not user32.PostMessageW(hwnd, msg, wp, lp):
        raise DesktopError("訊息投遞失敗（目標程式可能以系統管理員身份執行）")


def bg_click(hwnd, cx, cy, button="left", clicks=1, hold=0.03):
    down, up, mk = BG_BUTTONS[button]
    w, x, y = _child_at(hwnd, cx, cy)
    _post(w, WM_MOUSEMOVE, 0, _lp(x, y))
    for i in range(clicks):
        _post(w, WM_LBUTTONDBLCLK if (i == 1 and button == "left") else down, mk, _lp(x, y))
        time.sleep(hold)
        _post(w, up, 0, _lp(x, y))
        time.sleep(0.05)


def bg_move(hwnd, cx, cy):
    w, x, y = _child_at(hwnd, cx, cy)
    _post(w, WM_MOUSEMOVE, 0, _lp(x, y))


def bg_drag(hwnd, a, b, steps=12):
    w, x, y = _child_at(hwnd, *a)
    _post(w, WM_MOUSEMOVE, 0, _lp(x, y))
    _post(w, WM_LBUTTONDOWN, 0x0001, _lp(x, y))
    dx, dy = b[0] - a[0], b[1] - a[1]
    for i in range(1, steps + 1):
        time.sleep(0.02)
        _post(w, WM_MOUSEMOVE, 0x0001, _lp(x + dx * i // steps, y + dy * i // steps))   # 拖曳期間一直發給按下時的子視窗
    _post(w, WM_LBUTTONUP, 0, _lp(x + dx, y + dy))


def bg_wheel(hwnd, cx, cy, clicks, horizontal=False):
    w, _x, _y = _child_at(hwnd, cx, cy)
    pt = wintypes.POINT(int(cx), int(cy))
    user32.ClientToScreen(hwnd, ctypes.byref(pt))   # 滾輪訊息的座標是螢幕座標
    sc = win_scale(hwnd)
    pt = wintypes.POINT(int(pt.x / sc), int(pt.y / sc))
    _post(w, WM_MOUSEHWHEEL if horizontal else WM_MOUSEWHEEL, (int(clicks) * 120 & 0xFFFF) << 16, _lp(pt.x, pt.y))


def _focus_child(hwnd):
    gi = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
    tid = _pid(hwnd)[1]
    if user32.GetGUIThreadInfo(tid, ctypes.byref(gi)) and gi.hwndFocus:
        return gi.hwndFocus
    return hwnd


def bg_keys(hwnd, vks, hold=0.04):
    w = _focus_child(hwnd)
    alt = 0x12 in vks
    for v in vks:
        scan = user32.MapVirtualKeyW(v, 0)
        _post(w, WM_SYSKEYDOWN if alt else WM_KEYDOWN, v, 1 | (scan << 16) | ((1 << 24) if v in EXTENDED else 0) | ((1 << 29) if alt else 0))
    time.sleep(hold)
    for v in reversed(vks):
        scan = user32.MapVirtualKeyW(v, 0)
        _post(w, WM_SYSKEYUP if alt else WM_KEYUP, v,
              1 | (scan << 16) | ((1 << 24) if v in EXTENDED else 0) | ((1 << 29) if alt else 0) | (1 << 30) | (1 << 31))


def bg_text(hwnd, text, stop=None):
    w = _focus_child(hwnd)
    for ch in text:
        if stop is not None and stop.is_set():
            raise DesktopError("被使用者停止")
        units = ch.encode("utf-16-le")
        for k in range(0, len(units), 2):
            _post(w, WM_CHAR, int.from_bytes(units[k:k + 2], "little"), 1)
        time.sleep(0.005)


def capture_window(hwnd, out_w, out_h, overlay=None, raw=False):
    """後台截圖（PrintWindow）：視窗被擋住、不在最前面也能截。返回 (PNG bytes, 是否幾乎全黑)。
    硬體加速的畫面（遊戲、部分播放器）可能截出全黑。"""
    _l, _t, cw, ch = client_rect(hwnd)
    if cw <= 0 or ch <= 0:
        raise DesktopError("目標視窗的大小是 0（可能被最小化了）")
    sdc = user32.GetDC(None)
    fdc, odc = gdi32.CreateCompatibleDC(sdc), gdi32.CreateCompatibleDC(sdc)
    fbmp, obmp = gdi32.CreateCompatibleBitmap(sdc, cw, ch), gdi32.CreateCompatibleBitmap(sdc, out_w, out_h)
    fo, oo = gdi32.SelectObject(fdc, fbmp), gdi32.SelectObject(odc, obmp)
    try:
        if not user32.PrintWindow(hwnd, fdc, 0x1 | 0x2):   # PW_CLIENTONLY | PW_RENDERFULLCONTENT
            raise DesktopError("後台截圖失敗（PrintWindow）")
        gdi32.SetStretchBltMode(odc, 4)
        gdi32.SetBrushOrgEx(odc, 0, 0, None)
        sc = win_scale(hwnd)   # 不支援高 DPI 的程式：PrintWindow 只畫出縮放前的大小，從那一塊放大
        gdi32.StretchBlt(odc, 0, 0, out_w, out_h, fdc, 0, 0, max(1, round(cw / sc)), max(1, round(ch / sc)), 0x00CC0020)
        sample_buf = None
        if overlay:   # 先判斷是不是全黑（畫上標記以後就判斷不了），再畫
            bi0 = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), out_w, -out_h, 1, 32, 0, 0, 0, 0, 0, 0)
            sample_buf = ctypes.create_string_buffer(out_w * out_h * 4)
            gdi32.SelectObject(odc, oo)
            gdi32.GetDIBits(odc, obmp, 0, out_h, sample_buf, ctypes.byref(bi0), 0)
            oo = gdi32.SelectObject(odc, obmp)
            overlay(odc, out_w, out_h)
        gdi32.SelectObject(odc, oo)
        oo = None
        bi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), out_w, -out_h, 1, 32, 0, 0, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(out_w * out_h * 4)
        if not gdi32.GetDIBits(odc, obmp, 0, out_h, buf, ctypes.byref(bi), 0):
            raise DesktopError("後台截圖失敗（GetDIBits）")
        data = buf.raw
        sample = (sample_buf.raw if sample_buf is not None else data)[::4 * 97]
        dark = max(sample[i] for i in range(0, len(sample))) < 12 if sample else True
        return ((out_w, out_h, 4, data) if raw else _png(out_w, out_h, data)), dark
    finally:
        gdi32.SelectObject(fdc, fo)
        if oo:
            gdi32.SelectObject(odc, oo)
        for o in (fbmp, obmp):
            gdi32.DeleteObject(o)
        gdi32.DeleteDC(fdc)
        gdi32.DeleteDC(odc)
        user32.ReleaseDC(None, sdc)


def unobstructed(hwnd):
    """目標視窗客戶區的中心和四角都沒被別的視窗擋住（可以直接從螢幕截，不用叫到前面）。"""
    if user32.IsIconic(hwnd):
        return False
    left, top, cw, ch = client_rect(hwnd)
    for fx, fy in ((0.5, 0.5), (0.05, 0.05), (0.95, 0.05), (0.05, 0.95), (0.95, 0.95)):
        h = user32.WindowFromPoint(wintypes.POINT(int(left + cw * fx), int(top + ch * fy)))
        if not h or (user32.GetAncestor(h, 2) != hwnd and h != hwnd):
            return False
    return True


# ---------------- 標記：子控件、在截圖上畫編號 ----------------
if IS_WIN:
    user32.EnumChildWindows.argtypes = [wintypes.HWND, WNDENUMPROC, wintypes.LPARAM]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
    gdi32.CreatePen.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.COLORREF]
    gdi32.CreatePen.restype = wintypes.HPEN
    gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
    gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
    gdi32.GetStockObject.argtypes = [ctypes.c_int]
    gdi32.GetStockObject.restype = wintypes.HGDIOBJ
    gdi32.Rectangle.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    gdi32.Ellipse.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
    gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
    gdi32.CreateFontW.argtypes = [ctypes.c_int] * 5 + [wintypes.DWORD] * 8 + [wintypes.LPCWSTR]
    gdi32.CreateFontW.restype = wintypes.HFONT
    gdi32.TextOutW.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.LPCWSTR, ctypes.c_int]

CONTROL_CLASSES = ("button", "edit", "combobox", "listbox", "richedit", "syslistview32", "systreeview32", "systabcontrol32",
                   "msctls_trackbar32", "scrollbar")


def child_controls(hwnd, limit=40):
    """目標視窗裏看得見的子控件（Win32 / WinForms 的按鈕、輸入框……），框是 0–1000 相對客戶區座標。
    tkinter、瀏覽器、遊戲這類自己畫介面的程式沒有子控件，靠畫面變化標記。"""
    left, top, cw, ch = client_rect(hwnd)
    out = []

    def cb(h, _):
        if len(out) >= limit or not user32.IsWindowVisible(h):
            return True
        buf = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(h, buf, 64)
        cls = buf.value.lower()
        text = _title(h).strip()
        if not (any(c in cls for c in CONTROL_CLASSES) or (text and "static" not in cls)):
            return True
        rc = wintypes.RECT()
        user32.GetWindowRect(h, ctypes.byref(rc))
        x0, y0, x1, y1 = rc.left - left, rc.top - top, rc.right - left, rc.bottom - top
        if x1 - x0 < 4 or y1 - y0 < 4 or x1 <= 0 or y1 <= 0 or x0 >= cw or y0 >= ch:
            return True
        kind = ("按鈕" if "button" in cls else "輸入框" if ("edit" in cls or "richedit" in cls) else "下拉框" if "combo" in cls
                else "清單" if "list" in cls else "控件")
        out.append({"label": text[:40], "kind": kind,
                    "box": (max(0, x0) / cw * 1000, max(0, y0) / ch * 1000, min(cw, x1) / cw * 1000, min(ch, y1) / ch * 1000)})
        return True
    user32.EnumChildWindows(hwnd, WNDENUMPROC(cb), 0)
    return out


def _rgb(r, g, b):
    return r | (g << 8) | (b << 16)


def mark_painter(marks, click=None):
    """返回一個 overlay(dc, w, h)：在截圖上畫標記框、編號和上次點擊位置（0–1000 座標）。"""
    def paint(dc, w, h):
        old_brush = gdi32.SelectObject(dc, gdi32.GetStockObject(5))   # NULL_BRUSH：只畫框
        font = gdi32.CreateFontW(-15, 0, 0, 0, 700, 0, 0, 0, 1, 0, 0, 4, 0, "Arial")
        old_font = gdi32.SelectObject(dc, font)
        gdi32.SetBkMode(dc, 1)
        objs = [font]
        try:
            for m in marks:
                ch = m["kind"] == "變化"
                col = _rgb(0, 200, 255) if ch else _rgb(255, 159, 26)
                pen = gdi32.CreatePen(0 if ch else 2, 2 if ch else 1, col)
                objs.append(pen)
                gdi32.SelectObject(dc, pen)
                x0, y0, x1, y1 = (int(m["box"][0] / 1000 * w) - 2, int(m["box"][1] / 1000 * h) - 2,
                                  int(m["box"][2] / 1000 * w) + 2, int(m["box"][3] / 1000 * h) + 2)
                gdi32.Rectangle(dc, x0, y0, x1, y1)
                label = str(m["id"])
                lw, lh = 9 * len(label) + 6, 17
                ly = y0 - lh if y0 - lh >= 0 else y1
                rc = wintypes.RECT(x1 - 2, ly, x1 - 2 + lw, ly + lh)
                br = gdi32.CreateSolidBrush(col)
                objs.append(br)
                user32.FillRect(dc, ctypes.byref(rc), br)
                gdi32.SetTextColor(dc, 0)
                gdi32.TextOutW(dc, rc.left + 3, rc.top, label, len(label))
            # 刻度尺：上邊和左邊每 100 一格標上 0–1000 座標
            small = gdi32.CreateFontW(-11, 0, 0, 0, 700, 0, 0, 0, 1, 0, 0, 4, 0, "Arial")
            objs.append(small)
            gdi32.SelectObject(dc, small)
            white = gdi32.CreateSolidBrush(_rgb(255, 255, 255))
            objs.append(white)
            gdi32.SetTextColor(dc, _rgb(200, 0, 0))
            for v in range(100, 1000, 100):
                lab = str(v)
                px, py = int(v / 1000 * w), int(v / 1000 * h)
                for rc, tx, ty in ((wintypes.RECT(px - 11, 0, px + 12, 13), px - 10, 0), (wintypes.RECT(0, py - 6, 23, py + 7), 1, py - 6)):
                    user32.FillRect(dc, ctypes.byref(rc), white)
                    gdi32.TextOutW(dc, tx, ty, lab, len(lab))
            if click:
                pen = gdi32.CreatePen(0, 3, _rgb(255, 32, 32))
                objs.append(pen)
                gdi32.SelectObject(dc, pen)
                cx, cy = int(click[0] / 1000 * w), int(click[1] / 1000 * h)
                gdi32.Ellipse(dc, cx - 9, cy - 9, cx + 10, cy + 10)
        finally:
            gdi32.SelectObject(dc, old_font)
            gdi32.SelectObject(dc, old_brush)
            gdi32.SelectObject(dc, gdi32.GetStockObject(7))   # BLACK_PEN：把我們的筆換下來再刪
            for o in objs:
                gdi32.DeleteObject(o)
    return paint


# ---------------- 彈窗（借用滑鼠前後通知使用者）----------------
def ask_box(title, text, timeout=60):
    """置頂的「是 / 否」彈窗；timeout 秒沒回應算「否」。"""
    r = user32.MessageBoxTimeoutW(None, text, title, 0x4 | 0x20 | 0x40000 | 0x10000 | 0x100, 0, int(timeout * 1000))
    return r == 6   # IDYES


def notify_box(title, text, seconds=5):
    """置頂的通知彈窗，幾秒後自己關掉；不阻塞。"""
    import threading
    threading.Thread(target=lambda: user32.MessageBoxTimeoutW(None, text, title, 0x40 | 0x40000, 0, int(seconds * 1000)),
                     daemon=True).start()


# ---------------- 會話層：目標視窗、座標換算、安全檢查 ----------------
DENY_EXE = {"horizon.exe", "claude.exe", "consent.exe", "logonui.exe", "credentialuibroker.exe", "lockapp.exe"}
DENY_TITLE = ("Horizon Agents",)   # 不能操作 Horizon 自己的介面（否則模型能替使用者按「允許」）


class Computer:
    """每個會話一個目標視窗。兩種操作方式：
    - 後台（預設）：投遞訊息 + PrintWindow 截圖，不動使用者的滑鼠鍵盤；
    - 借用真滑鼠：先彈窗問使用者，同意後才送真實輸入；用完（或使用者一動滑鼠、閒置、等待太久、這一輪結束）
      就把游標和前景視窗還原，再彈窗告訴使用者。
    座標預設是 0–1000 相對座標（coords="norm1000"），也可以設成截圖像素（"pixel"）。"""

    IDLE_RELEASE = 45   # 借用中閒置這麼多秒自動歸還

    def __init__(self, cfg):
        self.cfg = cfg
        self.targets = {}      # sid -> {"hwnd", "info", "shot": (out_w, out_h, cw, ch)}
        self.halted = False    # 使用者把滑鼠移到左上角：緊急停止，直到下一條使用者消息
        self.lease = None      # 借用真滑鼠的狀態

    def ccfg(self):
        return self.cfg.get("computer", {})

    # ----- 安全 -----
    def check_failsafe(self):
        x, y = cursor()
        vx, vy = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)   # 虛擬螢幕左上角
        if (abs(x) <= 2 and abs(y) <= 2) or (abs(x - vx) <= 2 and abs(y - vy) <= 2):
            self.halted = True
        if self.halted:
            if self.lease:
                self.release("你觸發了緊急停止", restore=False)
            raise DesktopError("使用者觸發了緊急停止（滑鼠移到了螢幕左上角）。立即停止所有桌面操作，"
                               "向使用者說明做到哪一步；要等使用者發下一條消息才能繼續。")

    def denied(self, info):
        extra_exe = {e.lower() for e in self.ccfg().get("deny_exe", [])}
        if info["exe"].lower() in DENY_EXE | extra_exe:
            return f"不允許操作 {info['exe']}"
        for t in tuple(DENY_TITLE) + tuple(self.ccfg().get("deny_titles", [])):
            if t and t.lower() in info["title"].lower():
                return f"不允許操作標題含「{t}」的視窗"
        if info["pid"] == kernel32.GetCurrentProcessId():
            return "不能操作 Horizon 自己"
        return None

    def current(self, sid):
        t = self.targets.get(sid)
        if not t:
            raise DesktopError("還沒有選目標視窗：先 action=\"windows\" 看有哪些視窗，再 action=\"target\" 選一個")
        info = window_info(t["hwnd"])
        why = self.denied(info)   # 標題會變（例如瀏覽器換了分頁），每次都重新檢查
        if why:
            raise DesktopError(why)
        t["info"].update(info)
        return t

    def ensure_front(self, t):
        if not focus(t["hwnd"]):
            raise DesktopError(f"沒辦法把「{t['info']['title']}」叫到最前面（可能被別的視窗擋住或系統拒絕）。"
                               "請使用者手動點一下那個視窗，然後再試")

    # ----- 借用真滑鼠 -----
    def borrowed(self, sid, t=None):
        L = self.lease
        return bool(L and L["sid"] == sid and (t is None or L["hwnd"] == t["hwnd"]))

    def borrow(self, sid, t, reason):
        self.expire_idle()
        if self.borrowed(sid, t):
            return False
        if self.lease:
            self.release("換了目標視窗")
        why = (reason or "").strip() or "後台模式沒有反應，需要用真的滑鼠鍵盤操作"
        text = (f"Horizon 想借用你的滑鼠和鍵盤，操作這個視窗：\n「{t['info']['title']}」\n\n原因：{why[:300]}\n\n"
                "借用期間請先不要動滑鼠；你一動滑鼠，就會立即停下並還給你。\n"
                f"用完、閒置 {self.IDLE_RELEASE} 秒、或這一輪對話結束，都會自動歸還，並再彈窗告訴你。\n\n"
                "同意借用嗎？（60 秒內不回應算不同意）")
        if not ask_box("Horizon 想借用滑鼠", text):
            raise DesktopError("使用者沒有同意借用滑鼠鍵盤（或 60 秒內沒回應）。不要再問同一件事；"
                               "改用後台模式，或告訴使用者需要他做什麼")
        self.lease = {"sid": sid, "hwnd": t["hwnd"], "title": t["info"]["title"], "since": time.time(), "last": time.time(),
                      "cursor0": cursor(), "fg0": user32.GetForegroundWindow(), "ops": 0, "pos": None}
        return True

    def touch(self, pos=None):
        """記下借用期間最後一次由我們放的游標位置。"""
        if self.lease:
            self.lease["last"] = time.time()
            if pos is not None:
                self.lease["pos"] = pos

    def check_user_moved(self):
        L = self.lease
        if not L or not L["pos"]:
            return
        x, y = cursor()
        if abs(x - L["pos"][0]) > 3 or abs(y - L["pos"][1]) > 3:
            self.release("你動了滑鼠，已立即停下", restore=False)
            raise DesktopError("使用者移動了滑鼠，滑鼠已經還給使用者，操作中止。不要馬上再借：先問使用者，"
                               "或改用後台模式")

    def follow(self, expect):
        """多步操作中途確認滑鼠還在我們放的位置。"""
        self.touch(expect)
        self.check_user_moved()

    def expire_idle(self):
        if self.lease and time.time() - self.lease["last"] > self.IDLE_RELEASE:
            self.release(f"閒置超過 {self.IDLE_RELEASE} 秒，自動歸還")

    def release(self, why="用完了", restore=True):
        L, self.lease = self.lease, None
        if not L:
            return None
        if restore:   # 使用者沒動過滑鼠：游標放回原位、原本在前面的視窗叫回來
            try:
                user32.SetCursorPos(*L["cursor0"])
                if L["fg0"] and user32.IsWindow(L["fg0"]) and L["fg0"] != L["hwnd"]:
                    focus(L["fg0"], timeout=0.5)
            except (OSError, DesktopError):
                pass
        secs = int(time.time() - L["since"])
        notify_box("Horizon 已把滑鼠還給你", f"{why}。\n\n借用了 {secs} 秒，在「{L['title'][:40]}」上做了 {L['ops']} 個操作。"
                   + ("\n游標已放回原來的位置。" if restore else ""))
        return secs

    # ----- 截圖 -----
    def out_size(self, cw, ch):
        c = self.ccfg()
        max_px = int(c.get("max_pixels") or int(self.cfg["runtime"].get("image_max_tokens") or 1024) * 1000)
        max_side = int(c.get("max_side") or 1600)
        s = min(1.0, (max_px / max(1, cw * ch)) ** 0.5, max_side / max(cw, ch, 1))
        return max(1, round(cw * s)), max(1, round(ch * s))

    def grab(self, sid, ow, oh, overlay=None, raw=False):
        """返回 (PNG, 說明)。借用中：叫到前面從螢幕截；後台：PrintWindow，截出全黑時改從螢幕截（視窗沒被擋住才行）。"""
        t = self.current(sid)
        hwnd = t["hwnd"]
        left, top, cw, ch = client_rect(hwnd)
        if self.borrowed(sid, t):
            self.ensure_front(t)
            return capture(left, top, cw, ch, ow, oh, overlay, raw), ""
        data, dark = capture_window(hwnd, ow, oh, overlay, raw)
        if not dark:
            return data, ""
        if unobstructed(hwnd):
            return capture(left, top, cw, ch, ow, oh, overlay, raw), ""
        return data, ("後台截圖是全黑的（遊戲 / 硬體加速畫面截不到），視窗又被擋住了。"
                      "需要看畫面的話用 mouse=\"real\" 操作一次（會請使用者借出滑鼠），或請使用者把視窗移到不被擋住的地方。")

    def low(self, sid):
        """比對用的低解析度截圖 (w, h, 4, BGRA)。"""
        from .marks import LOW_W
        t = self.current(sid)
        _l, _t, cw, ch = client_rect(t["hwnd"])
        return self.grab(sid, LOW_W, max(1, round(ch * LOW_W / max(cw, 1))), raw=True)[0]

    def screenshot(self, sid, path, overlay=None):
        t = self.current(sid)
        _l, _t, cw, ch = client_rect(t["hwnd"])
        ow, oh = self.out_size(cw, ch)
        data, note = self.grab(sid, ow, oh, overlay)
        with open(path, "wb") as f:
            f.write(data)
        t["shot"] = (ow, oh, cw, ch)
        return ow, oh, cw, ch, note

    def thumb(self, sid):
        """64×64 小縮圖，用來偵測畫面有沒有變化。"""
        return self.grab(sid, 64, 64)[0]

    # ----- 座標 -----
    def coords_mode(self):
        return "pixel" if self.ccfg().get("coords") == "pixel" else "norm1000"

    def to_client(self, t, x, y):
        """模型給的座標 → 目標視窗客戶區的實際像素；超出範圍就拒絕。"""
        try:
            x, y = float(x), float(y)
        except (TypeError, ValueError):
            raise DesktopError("x、y 要是數字")
        _l, _t, cw, ch = client_rect(t["hwnd"])
        if self.coords_mode() == "norm1000":
            if not (0 <= x <= 1000 and 0 <= y <= 1000):
                raise DesktopError(f"座標 ({x:g}, {y:g}) 超出 0–1000 範圍")
            cx, cy = x / 1000 * cw, y / 1000 * ch
        else:
            if not t.get("shot"):
                raise DesktopError("先 action=\"screenshot\" 看一眼畫面，座標以截圖為準")
            ow, oh, scw, sch = t["shot"]
            if (scw, sch) != (cw, ch):
                raise DesktopError("視窗大小在上次截圖後變了，座標可能不準：先重新 screenshot")
            if not (0 <= x < ow and 0 <= y < oh):
                raise DesktopError(f"座標 ({x:g}, {y:g}) 在截圖範圍（{ow}×{oh}）之外")
            cx, cy = x * cw / ow, y * ch / oh
        return int(min(cx, cw - 1)), int(min(cy, ch - 1))

    def to_screen(self, t, cx, cy):
        """客戶區座標 → 螢幕座標（真滑鼠用）；那個位置被別的視窗擋住就拒絕。"""
        left, top, _cw, _ch = client_rect(t["hwnd"])
        sx, sy = left + cx, top + cy
        hit = user32.WindowFromPoint(wintypes.POINT(sx, sy))
        root = user32.GetAncestor(hit, 3) if hit else None   # GA_ROOTOWNER：目標自己的彈出選單 / 對話框也算
        if hit and root != t["hwnd"] and user32.GetAncestor(hit, 2) != t["hwnd"]:
            other = window_info(root or hit)
            raise DesktopError(f"那個位置被別的視窗（{other['title'] or other['exe']}）擋住了，沒有點下去")
        return sx, sy
