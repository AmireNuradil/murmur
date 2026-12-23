"""Thin ctypes layer over Win32: keyboard state, SendInput, clipboard, foreground window."""
import ctypes
import re
import threading
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

ULONG_PTR = ctypes.c_size_t
INPUT_KEYBOARD = 1
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

VK_SHIFT, VK_CONTROL, VK_MENU = 0x10, 0x11, 0x12
VK_LWIN, VK_RWIN = 0x5B, 0x5C
VK_RETURN, VK_C, VK_V = 0x0D, 0x43, 0x56
VK_DUMMY = 0xE8  # unassigned; used to stop Start menu / Alt menu from opening
MODIFIERS = (VK_SHIFT, VK_CONTROL, VK_MENU, VK_LWIN, VK_RWIN)


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _UNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _UNION)]


user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = wintypes.UINT
user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.OpenClipboard.argtypes = (wintypes.HWND,)
user32.GetClipboardData.argtypes = (wintypes.UINT,)
user32.GetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = (wintypes.UINT, wintypes.HANDLE)
user32.SetClipboardData.restype = wintypes.HANDLE
user32.RegisterClipboardFormatW.argtypes = (wintypes.LPCWSTR,)
user32.RegisterClipboardFormatW.restype = wintypes.UINT
user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
user32.IsClipboardFormatAvailable.argtypes = (wintypes.UINT,)
user32.CountClipboardFormats.restype = ctypes.c_int
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
user32.GetWindowTextLengthW.argtypes = (wintypes.HWND,)
user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
kernel32.GlobalAlloc.argtypes = (wintypes.UINT, ctypes.c_size_t)
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = (wintypes.HGLOBAL,)
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = (wintypes.HGLOBAL,)

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

# ---------------------------------------------------------------- keyboard state

KEY_NAMES = {
    "ctrl": [VK_CONTROL], "control": [VK_CONTROL], "shift": [VK_SHIFT], "alt": [VK_MENU],
    "windows": [VK_LWIN, VK_RWIN], "win": [VK_LWIN, VK_RWIN], "super": [VK_LWIN, VK_RWIN],
    "lctrl": [0xA2], "rctrl": [0xA3], "right ctrl": [0xA3], "left ctrl": [0xA2],
    "lshift": [0xA0], "rshift": [0xA1], "lalt": [0xA4], "ralt": [0xA5], "right alt": [0xA5],
    "space": [0x20], "esc": [0x1B], "escape": [0x1B], "tab": [0x09], "enter": [0x0D],
    "capslock": [0x14], "insert": [0x2D], "home": [0x24], "end": [0x23], "pause": [0x13],
    "scrolllock": [0x91], "backquote": [0xC0], "`": [0xC0], "menu": [0x5D], "apps": [0x5D],
}
for _i in range(1, 25):
    KEY_NAMES[f"f{_i}"] = [0x6F + _i]
for _c in "abcdefghijklmnopqrstuvwxyz0123456789":
    KEY_NAMES[_c] = [ord(_c.upper())]


def parse_hotkey(combo):
    """'ctrl+windows' -> [[0x11], [0x5B, 0x5C]]. Each inner list = alternatives for one key."""
    keys = []
    for part in (combo or "").lower().split("+"):
        part = part.strip()
        if not part:
            continue
        if part not in KEY_NAMES:
            raise ValueError(f"Unknown key '{part}' in hotkey '{combo}'")
        keys.append(KEY_NAMES[part])
    return keys


def is_down(vk):
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def combo_down(keys):
    return bool(keys) and all(any(is_down(vk) for vk in alts) for alts in keys)


def other_key_down(keys):
    """A key that isn't part of the hotkey: Ctrl + Win + arrow is a Windows shortcut, not somebody who wants to talk."""
    mine = {vk for alts in keys for vk in alts} | {0x10, 0x11, 0x12, 0x5B, 0x5C} | set(range(0xA0, 0xA6))
    return any(is_down(vk) for vk in range(0x08, 0xDF) if vk not in mine)


def any_modifier_down():
    return any(is_down(vk) for vk in MODIFIERS)


def wait_modifiers_released(timeout=2.5):
    end = time.time() + timeout
    while time.time() < end and any_modifier_down():
        time.sleep(0.01)


# ---------------------------------------------------------------- SendInput

def _key(vk=0, up=False, scan=0, flags=0):
    i = INPUT(type=INPUT_KEYBOARD)
    i.ki = KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags | (KEYEVENTF_KEYUP if up else 0),
                      time=0, dwExtraInfo=0)
    return i


def _send(inputs):
    arr = (INPUT * len(inputs))(*inputs)
    user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def tap_dummy():
    """A no-op keystroke. Sent while Win/Alt is held so releasing them doesn't open Start/menus."""
    _send([_key(VK_DUMMY), _key(VK_DUMMY, up=True)])


def chord(*vks):
    _send([_key(v) for v in vks] + [_key(v, up=True) for v in reversed(vks)])


def press_enter():
    chord(VK_RETURN)


def type_unicode(text):
    """Type text character by character (for apps that block paste)."""
    batch = []
    for ch in text.replace("\r\n", "\n"):
        if ch == "\n":
            if batch:
                _send(batch)
                batch = []
            chord(VK_SHIFT, VK_RETURN)
            continue
        units = ch.encode("utf-16-le")
        for k in range(0, len(units), 2):
            code = int.from_bytes(units[k:k + 2], "little")
            batch.append(_key(scan=code, flags=KEYEVENTF_UNICODE))
            batch.append(_key(scan=code, flags=KEYEVENTF_UNICODE, up=True))
        if len(batch) > 200:
            _send(batch)
            batch = []
            time.sleep(0.005)
    if batch:
        _send(batch)


# ---------------------------------------------------------------- clipboard

_clip_lock = threading.Lock()


def _open_clipboard():
    for _ in range(50):
        if user32.OpenClipboard(None):
            return True
        time.sleep(0.01)
    return False


def clipboard_seq():
    return user32.GetClipboardSequenceNumber()


def get_clipboard_text():
    """Returns text, '' if clipboard holds no text, None if clipboard holds non-text data only."""
    with _clip_lock:
        if not _open_clipboard():
            return None
        try:
            if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
                return None if user32.CountClipboardFormats() > 0 else ""
            h = user32.GetClipboardData(CF_UNICODETEXT)
            if not h:
                return ""
            p = kernel32.GlobalLock(h)
            try:
                return ctypes.wstring_at(p)
            finally:
                kernel32.GlobalUnlock(h)
        finally:
            user32.CloseClipboard()


def _set_raw(fmt, data):
    h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
    p = kernel32.GlobalLock(h)
    ctypes.memmove(p, data, len(data))
    kernel32.GlobalUnlock(h)
    user32.SetClipboardData(fmt, h)


def set_clipboard_text(text, private=True):
    """private=True keeps the entry out of Windows clipboard history (Win+V) and cloud sync."""
    with _clip_lock:
        if not _open_clipboard():
            return False
        try:
            user32.EmptyClipboard()
            _set_raw(CF_UNICODETEXT, text.encode("utf-16-le") + b"\x00\x00")
            if private:
                zero = (0).to_bytes(4, "little")
                for name in ("ExcludeClipboardContentFromMonitorProcessing",
                             "CanIncludeInClipboardHistory", "CanUploadToCloudClipboard"):
                    _set_raw(user32.RegisterClipboardFormatW(name), zero)
            return True
        finally:
            user32.CloseClipboard()


def paste_text(text, restore=True):
    prev = get_clipboard_text() if restore else None
    set_clipboard_text(text, private=restore)
    time.sleep(0.03)
    chord(VK_CONTROL, VK_V)
    if restore and prev is not None:
        seq = clipboard_seq()

        def _restore():
            # only restore if nothing else touched the clipboard meanwhile
            if clipboard_seq() == seq:
                set_clipboard_text(prev, private=True)
        threading.Timer(0.7, _restore).start()


def get_selection(timeout=0.5):
    """Copy the current selection in the foreground app and return it ('' if nothing selected)."""
    prev = get_clipboard_text()
    seq = clipboard_seq()
    chord(VK_CONTROL, VK_C)
    end = time.time() + timeout
    while time.time() < end and clipboard_seq() == seq:
        time.sleep(0.01)
    if clipboard_seq() == seq:
        return ""
    time.sleep(0.02)
    sel = get_clipboard_text() or ""
    if prev is not None:
        set_clipboard_text(prev, private=True)
    return sel


# ---------------------------------------------------------------- foreground window

def foreground():
    hwnd = user32.GetForegroundWindow()
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    app = ""
    try:
        import psutil
        app = psutil.Process(pid.value).name().lower()
    except Exception:
        pass
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return {"hwnd": hwnd, "app": app, "title": buf.value}


class RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", RECT), ("rcWork", RECT),
                ("dwFlags", wintypes.DWORD)]


user32.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
user32.MonitorFromWindow.restype = wintypes.HANDLE
user32.GetMonitorInfoW.argtypes = (wintypes.HANDLE, ctypes.POINTER(MONITORINFO))


def work_area_for_foreground():
    hmon = user32.MonitorFromWindow(user32.GetForegroundWindow(), 2)  # MONITOR_DEFAULTTONEAREST
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if hmon and user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        r = mi.rcWork
        return r.left, r.top, r.right, r.bottom
    return 0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


user32.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(RECT))
user32.GetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int)
user32.GetWindowLongW.restype = ctypes.c_long
user32.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
_SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


def is_fullscreen(hwnd):
    """True if the window covers its whole monitor (fullscreen / borderless games and videos)."""
    if not hwnd:
        return False
    buf = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(hwnd, buf, 64)
    if buf.value in _SHELL_CLASSES:
        return False
    # a normal maximized window (has a title bar) is not fullscreen, even with an auto-hiding taskbar
    if user32.GetWindowLongW(hwnd, -16) & 0x00C00000 == 0x00C00000:   # GWL_STYLE & WS_CAPTION
        return False
    r = RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return False
    hmon = user32.MonitorFromWindow(hwnd, 2)
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if not hmon or not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        return False
    m = mi.rcMonitor
    return r.left <= m.left and r.top <= m.top and r.right >= m.right and r.bottom >= m.bottom


def single_instance(name="Local\\MurmurDictationSingleton"):
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    ctypes.set_last_error(0)
    h = kernel32.CreateMutexW(None, False, name)
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        return None
    return h


def set_dpi_aware():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


# ---------------------------------------------------------------- is there a text box to type into?

class GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD), ("hwndActive", wintypes.HWND),
                ("hwndFocus", wintypes.HWND), ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
                ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND), ("rcCaret", RECT)]


class _GUID(ctypes.Structure):
    _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]

    @classmethod
    def parse(cls, s):
        import uuid
        u = uuid.UUID(s)
        g = cls()
        g.a, g.b, g.c = u.fields[0], u.fields[1], u.fields[2]
        g.d[:] = list(u.bytes[8:])
        return g


class _VARIANT(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort), ("r3", ctypes.c_ushort),
                ("val", ctypes.c_longlong), ("pad", ctypes.c_void_p)]


user32.GetGUIThreadInfo.argtypes = (wintypes.DWORD, ctypes.POINTER(GUITHREADINFO))
user32.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)

# UI Automation control types that can never take typed text
_UIA_NOT_TEXT = {50000, 50002, 50005, 50006, 50007, 50008, 50009, 50010, 50011, 50013, 50014, 50015,
                 50018, 50019, 50021, 50023, 50024, 50029, 50032, 50033, 50037}
_UIA_EDIT, _UIA_DOCUMENT, _UIA_COMBO = 50004, 50030, 50003


class _UIA:
    """Minimal UI Automation client (raw COM through ctypes, own MTA thread, hard timeout)."""

    def __init__(self):
        import queue
        self.q = queue.Queue()
        self.auto = None
        threading.Thread(target=self._run, daemon=True, name="uia").start()

    def _call(self, obj, index, *args, argtypes=()):
        vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        fn = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vtbl[index])
        return fn(obj, *args)

    def _run(self):
        ole32 = ctypes.WinDLL("ole32")
        ole32.CoInitializeEx(None, 0)                     # COINIT_MULTITHREADED
        clsid = _GUID.parse("ff48dba4-60ef-4201-aa87-54103eef594e")
        iid = _GUID.parse("30cbe57d-d9d0-452a-ab13-7ac5ac4825ee")
        p = ctypes.c_void_p()
        if ole32.CoCreateInstance(ctypes.byref(clsid), None, 1, ctypes.byref(iid), ctypes.byref(p)) == 0:
            self.auto = p
        while True:
            done, box, job = self.q.get()
            try:
                if isinstance(job, tuple):                 # ("window", hwnd, browser)
                    box.append(self._window_text(job[1], job[2]))
                else:
                    box.append(self._context() if job == "context" else self._focused())
            except Exception:
                box.append(None)
            done.set()

    def _prop(self, el, pid):
        v = _VARIANT()
        if self._call(el, 10, pid, ctypes.byref(v), argtypes=(ctypes.c_int, ctypes.POINTER(_VARIANT))) != 0:
            return None
        if v.vt == 3:                      # VT_I4
            return ctypes.c_int32(v.val & 0xFFFFFFFF).value
        if v.vt == 11:                     # VT_BOOL
            return (v.val & 0xFFFF) != 0
        if v.vt == 8:                      # VT_BSTR
            text = ctypes.wstring_at(v.val) if v.val else ""
            ctypes.WinDLL("oleaut32").VariantClear(ctypes.byref(v))
            return text
        ctypes.WinDLL("oleaut32").VariantClear(ctypes.byref(v))
        return None

    def _visible_text(self, el, limit):
        """Text currently visible in the focused control (TextPattern.GetVisibleRanges), or ''."""
        unk, tp, ranges = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        PP = ctypes.POINTER(ctypes.c_void_p)
        if self._call(el, 16, 10014, ctypes.byref(unk), argtypes=(ctypes.c_int, PP)) != 0 or not unk:
            return ""                                  # GetCurrentPattern(UIA_TextPatternId)
        try:
            iid = _GUID.parse("32eba289-3583-42c9-9c59-3b6d9a1e9b6a")   # IUIAutomationTextPattern
            if self._call(unk, 0, ctypes.byref(iid), ctypes.byref(tp), argtypes=(ctypes.c_void_p, PP)) != 0 or not tp:
                return ""
            try:
                if self._call(tp, 6, ctypes.byref(ranges), argtypes=(PP,)) != 0 or not ranges:
                    return ""                          # GetVisibleRanges
                try:
                    n = ctypes.c_int()
                    self._call(ranges, 3, ctypes.byref(n), argtypes=(ctypes.POINTER(ctypes.c_int),))
                    parts, left = [], limit
                    for i in range(min(n.value, 20)):
                        rng, bstr = ctypes.c_void_p(), ctypes.c_void_p()
                        if self._call(ranges, 4, i, ctypes.byref(rng), argtypes=(ctypes.c_int, PP)) != 0 or not rng:
                            continue
                        try:
                            if self._call(rng, 12, left, ctypes.byref(bstr), argtypes=(ctypes.c_int, PP)) == 0 and bstr:
                                t = ctypes.wstring_at(bstr.value)
                                ctypes.WinDLL("oleaut32").SysFreeString(bstr)
                                parts.append(t)
                                left -= len(t)
                        finally:
                            self._call(rng, 2)
                        if left <= 0:
                            break
                    return "\n".join(parts)
                finally:
                    self._call(ranges, 2)
            finally:
                self._call(tp, 2)
        finally:
            self._call(unk, 2)

    def _find_first(self, root, control_type):
        """First descendant of `root` with this control type (caller releases it), or None."""
        PP = ctypes.POINTER(ctypes.c_void_p)
        cond, el = ctypes.c_void_p(), ctypes.c_void_p()
        v = _VARIANT(); v.vt = 3; v.val = control_type
        if self._call(self.auto, 23, 30003, v, ctypes.byref(cond), argtypes=(ctypes.c_int, _VARIANT, PP)) != 0 or not cond:
            return None                                                   # CreatePropertyCondition
        try:
            if self._call(root, 5, 4, cond, ctypes.byref(el), argtypes=(ctypes.c_int, ctypes.c_void_p, PP)) == 0 and el:
                return el                                                 # FindFirst(TreeScope_Descendants)
        finally:
            self._call(cond, 2)
        return None

    def _find_all(self, root, control_type, most=8):
        """Descendants of `root` with this control type (caller releases them)."""
        PP = ctypes.POINTER(ctypes.c_void_p)
        cond, arr, out = ctypes.c_void_p(), ctypes.c_void_p(), []
        v = _VARIANT(); v.vt = 3; v.val = control_type
        if self._call(self.auto, 23, 30003, v, ctypes.byref(cond), argtypes=(ctypes.c_int, _VARIANT, PP)) != 0 or not cond:
            return out
        try:
            if self._call(root, 6, 4, cond, ctypes.byref(arr), argtypes=(ctypes.c_int, ctypes.c_void_p, PP)) != 0 or not arr:
                return out                                                # FindAll(TreeScope_Descendants)
            try:
                n = ctypes.c_int()
                self._call(arr, 3, ctypes.byref(n), argtypes=(ctypes.POINTER(ctypes.c_int),))
                for i in range(min(n.value, most)):
                    el = ctypes.c_void_p()
                    if self._call(arr, 4, i, ctypes.byref(el), argtypes=(ctypes.c_int, PP)) == 0 and el:
                        out.append(el)
            finally:
                self._call(arr, 2)
        finally:
            self._call(cond, 2)
        return out

    def _window_text(self, hwnd, browser=False, limit=20000):
        """What a whole window shows: {"name": accessible window name, "url": address bar (browsers),
        "text": the page/document inside it plus the focused box}. Password fields are never read."""
        if not self.auto:
            return None
        PP = ctypes.POINTER(ctypes.c_void_p)
        root = ctypes.c_void_p()
        if self._call(self.auto, 6, ctypes.c_void_p(hwnd), ctypes.byref(root), argtypes=(ctypes.c_void_p, PP)) != 0 \
                or not root:                                         # ElementFromHandle
            return None
        parts, url = [], ""
        try:
            name = self._prop(root, 30005) or ""     # browsers say "(Incognito)" / "InPrivate" here
            for doc in self._find_all(root, _UIA_DOCUMENT):     # pages (a browser can have several, + icons)
                try:
                    if self._prop(doc, 30040) and not self._prop(doc, 30019):
                        left = limit - sum(len(p) for p in parts)
                        if left > 200:
                            parts.append(self._visible_text(doc, left))
                        if browser and not url:                 # Chrome/Edge: a web page's Value is its address
                            val = (self._prop(doc, 30045) or "").strip()
                            if re.match(r"^(https?|file)://", val):
                                url = val
                finally:
                    self._call(doc, 2)
            if not any(parts) and self._prop(root, 30040):
                parts.append(self._visible_text(root, limit))
            if browser and not url:                  # else the address bar (first edit box in a browser)
                ed = self._find_first(root, _UIA_EDIT)
                if ed:
                    try:
                        if not self._prop(ed, 30019):
                            url = (self._prop(ed, 30045) or "").strip() or \
                                  (self._visible_text(ed, 600) if self._prop(ed, 30040) else "").strip()
                    finally:
                        self._call(ed, 2)
                if " " in url or "." not in url:     # not an address (search text being typed)
                    url = ""
        finally:
            self._call(root, 2)
        if user32.GetForegroundWindow() == hwnd:        # the focused box belongs to this window only then
            focused = self._context(4000) or {}
            if not focused.get("password") and focused.get("value", "") != url:
                parts.append(focused.get("value", ""))
        return {"name": name, "url": url[:500], "text": "\n".join(p for p in parts if p)[:limit]}

    def window_text(self, hwnd, browser=False, timeout=1.5):
        done, box = threading.Event(), []
        self.q.put((done, box, ("window", hwnd, browser)))
        return box[0] if done.wait(timeout) else None

    def _context(self, limit=6000):
        """What the focused control shows: its value (text box content) and its visible text.
        Never reads password fields."""
        if not self.auto:
            return None
        el = ctypes.c_void_p()
        if self._call(self.auto, 8, ctypes.byref(el), argtypes=(ctypes.POINTER(ctypes.c_void_p),)) != 0 or not el:
            return None
        try:
            if self._prop(el, 30019):      # UIA_IsPasswordPropertyId
                return {"password": True}
            value = self._prop(el, 30045) or ""          # UIA_ValueValuePropertyId
            name = self._prop(el, 30005) or ""           # UIA_NamePropertyId
            visible = self._visible_text(el, limit) if self._prop(el, 30040) else ""
            return {"value": value[-limit:], "name": name[:300], "visible": visible[:limit]}
        finally:
            self._call(el, 2)

    def _focused(self):
        if not self.auto:
            return None
        el = ctypes.c_void_p()
        if self._call(self.auto, 8, ctypes.byref(el), argtypes=(ctypes.POINTER(ctypes.c_void_p),)) != 0 or not el:
            return None
        try:
            return {"type": self._prop(el, 30003), "value": self._prop(el, 30043), "readonly": self._prop(el, 30046),
                    "text": self._prop(el, 30040)}
        finally:
            self._call(el, 2)              # Release

    def focused(self, timeout=0.3):
        done, box = threading.Event(), []
        self.q.put((done, box, "focused"))
        return box[0] if done.wait(timeout) else None

    def context(self, timeout=0.3):
        done, box = threading.Event(), []
        self.q.put((done, box, "context"))
        return box[0] if done.wait(timeout) else None


_uia = None
_last_target = {}


def window_context(timeout=0.3):
    """Text of the focused control in the foreground window (for spelling names/terms right while
    dictating). Nothing is stored or sent anywhere; password fields are never read. {} if unavailable."""
    global _uia
    if _uia is None:
        _uia = _UIA()
    try:
        c = _uia.context(timeout) or {}
    except Exception:
        c = {}
    return {} if c.get("password") else c


def whole_window_text(hwnd, browser=False, timeout=2.0):
    """Text of a whole window (page/chat/document + focused box): {"name", "url", "text"}; {} if unavailable."""
    global _uia
    if _uia is None:
        _uia = _UIA()
    try:
        return _uia.window_text(hwnd, browser=browser, timeout=timeout) or {}
    except Exception:
        return {}


def text_target_info():
    return ", ".join(f"{k}={v}" for k, v in _last_target.items())


def text_target():
    """Is there somewhere to type in the foreground app? 'yes' / 'no' / 'unknown'.
    'no' only when sure (desktop/taskbar, or the focused thing is a button, list, page, etc.),
    so text is never held back from a real text box."""
    global _uia
    _last_target.clear()
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        _last_target["why"] = "no foreground window"
        return "unknown"                   # happens for a moment while windows switch: don't guess
    buf = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(hwnd, buf, 64)
    _last_target["class"] = buf.value
    if buf.value in _SHELL_CLASSES:
        return "no"
    if buf.value == "ApplicationFrameWindow":    # Store apps: the frame hides the real focus
        return "unknown"
    gti = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
    tid = user32.GetWindowThreadProcessId(hwnd, None)
    if user32.GetGUIThreadInfo(tid, ctypes.byref(gti)) and gti.hwndCaret:
        return "yes"                       # a blinking text cursor exists
    try:
        if _uia is None:
            _uia = _UIA()
        f = _uia.focused()
    except Exception:
        f = None
    if not f or f.get("type") is None:
        return "unknown"
    t = f["type"]
    _last_target.update(uia_type=t, value=f.get("value"), readonly=f.get("readonly"), text=f.get("text"))
    if f.get("value") and f.get("readonly") is False:
        return "yes"
    if t in (_UIA_EDIT, _UIA_COMBO) and f.get("readonly") is not True:
        return "yes"
    if buf.value.startswith(("Chrome_WidgetWin", "MozillaWindowClass")) or "WebView" in buf.value:
        # browsers / Electron apps (Chrome, Claude, Discord...): their text boxes often look like a
        # read-only page to Windows, so never claim there is nowhere to type (no card while typing)
        return "unknown"
    if f.get("text") and t != _UIA_DOCUMENT:
        return "unknown"                   # terminals and custom editors expose text this way
    if t == _UIA_DOCUMENT:
        return "no" if (f.get("value") and f.get("readonly")) else "unknown"   # a web page, not a field
    if t in _UIA_NOT_TEXT:
        return "no"
    return "unknown"


def cursor_pos():
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y
