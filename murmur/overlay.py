"""The floating indicator.

A native layered window (per-pixel alpha via UpdateLayeredWindow), rendered with Pillow at 2x
and animated at ~60 fps with springs: smooth edges, soft shadow, fades, morphing size, fluid
waveform. Never takes focus. Fully transparent pixels let clicks through; the visible pill is
clickable (left = last dictation / finish recording, right = choose where it sits).
"""
import collections
import ctypes
import math
import os
import random
import time
from ctypes import wintypes

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import winapi

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR),
                ("hIconSm", wintypes.HICON)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


user32.DefWindowProcW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
user32.DefWindowProcW.restype = LRESULT
user32.RegisterClassExW.argtypes = (ctypes.POINTER(WNDCLASSEXW),)
user32.CreateWindowExW.argtypes = (wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID)
user32.CreateWindowExW.restype = wintypes.HWND
user32.UpdateLayeredWindow.argtypes = (wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT),
                                       ctypes.POINTER(wintypes.SIZE), wintypes.HDC,
                                       ctypes.POINTER(wintypes.POINT), wintypes.COLORREF,
                                       ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD)
user32.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wintypes.UINT)
user32.GetDC.argtypes = (wintypes.HWND,)
user32.GetDC.restype = wintypes.HDC
gdi32.CreateCompatibleDC.argtypes = (wintypes.HDC,)
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateDIBSection.argtypes = (wintypes.HDC, ctypes.c_void_p, wintypes.UINT,
                                   ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD)
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = (wintypes.HDC, wintypes.HGDIOBJ)
gdi32.SelectObject.restype = wintypes.HGDIOBJ
kernel32.GetModuleHandleW.argtypes = (wintypes.LPCWSTR,)
kernel32.GetModuleHandleW.restype = wintypes.HMODULE

WS_POPUP = 0x80000000
WS_EX = 0x00080000 | 0x00000080 | 0x08000000 | 0x00000008  # LAYERED|TOOLWINDOW|NOACTIVATE|TOPMOST
WM_SETCURSOR, WM_MOUSEACTIVATE, WM_LBUTTONUP, WM_RBUTTONUP = 0x0020, 0x0021, 0x0202, 0x0205
user32.LoadCursorW.argtypes = (wintypes.HINSTANCE, ctypes.c_void_p)
user32.LoadCursorW.restype = wintypes.HANDLE
user32.SetCursor.argtypes = (wintypes.HANDLE,)
user32.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
SWP = 0x0001 | 0x0002 | 0x0010  # NOSIZE|NOMOVE|NOACTIVATE
FONT_DIR = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")

# palette (RGBA)
BG = (14, 14, 16)
BORDER = (255, 255, 255, 30)
WHITE = (245, 245, 247)
ACCENT = {"dictate": (245, 245, 247), "command": (196, 181, 253), "handsfree": (245, 245, 247)}
RED = (255, 69, 58)
EVERYDAY = (125, 196, 255)   # Everyday mode tint (waveform + idle marker); Prompt mode stays white


def _font(size, bold=False):
    for name in (("seguisb.ttf", "segoeuib.ttf") if bold else ("segoeui.ttf",)) + ("arial.ttf",):
        p = os.path.join(FONT_DIR, name)
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


class Spring:
    """Critically-damped smoothing toward a target (frame-rate independent)."""

    def __init__(self, v, speed=14.0):
        self.v, self.target, self.speed = float(v), float(v), speed

    def step(self, dt):
        self.v += (self.target - self.v) * (1 - math.exp(-self.speed * dt))
        return self.v

    @property
    def settled(self):
        return abs(self.target - self.v) < 0.25


class Overlay:
    POSITIONS = ["bottom", "top", "left", "right", "bottom-left", "bottom-right", "top-left", "top-right"]
    NBARS = 13

    def __init__(self, root, cfg):
        self.root, self.cfg = root, cfg
        self.s = max(1.0, root.winfo_fpixels("1i") / 96.0)
        self.SS = 2  # supersampling
        self.W, self.H = int(300 * self.s), int(76 * self.s)
        self.levels = collections.deque(maxlen=8)
        self.level = 0.0
        self.bars = [0.0] * self.NBARS
        self.state, self.mode, self.handsfree = "idle", "dictate", False
        self.message, self.msg_until, self.persistent = "", 0.0, ""
        self.font = _font(int(13 * self.s * self.SS))
        self.live = True            # False while the microphone is still opening (dim waveform)
        self.hover = False
        self.on_click = None        # set by the controller: fn(button) with button "left" / "right"
        self._pill = (0, 0, 0, 0)   # visible pill in screen coords (for hover)
        self.w = Spring(self._target()[0], 16)
        self.h = Spring(self._target()[1], 16)
        self.a = Spring(self._target()[2], 12)
        self._shadow_cache = {}
        self._last = time.time()
        self._phase = 0.0
        self._topmost_t = 0
        self._dirty = True
        self._create_window()
        self.reposition()
        self._tick()

    # ------------------------------------------------------------------ native window
    def _create_window(self):
        hinst = kernel32.GetModuleHandleW(None)
        self._wndproc = WNDPROC(self._proc)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hinst
        wc.lpszClassName = "MurmurIndicator"
        user32.RegisterClassExW(ctypes.byref(wc))
        self.hwnd = user32.CreateWindowExW(WS_EX, "MurmurIndicator", "Murmur", WS_POPUP,
                                           0, 0, self.W, self.H, None, None, hinst, None)
        user32.ShowWindow(self.hwnd, 4)  # SW_SHOWNOACTIVATE
        self.screen_dc = user32.GetDC(None)
        self.mem_dc = gdi32.CreateCompatibleDC(self.screen_dc)
        bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), self.W, -self.H, 1, 32, 0, 0, 0, 0, 0, 0)
        self.bits = ctypes.c_void_p()
        self.hbmp = gdi32.CreateDIBSection(self.mem_dc, ctypes.byref(bmi), 0, ctypes.byref(self.bits), None, 0)
        gdi32.SelectObject(self.mem_dc, self.hbmp)
        self.pos = wintypes.POINT(0, 0)

    def _proc(self, h, m, w, l):
        try:
            if m == WM_MOUSEACTIVATE:
                return 3                                   # MA_NOACTIVATE: never steal focus
            if m == WM_SETCURSOR:
                user32.SetCursor(user32.LoadCursorW(None, ctypes.c_void_p(32649)))   # hand
                return 1
            if m in (WM_LBUTTONUP, WM_RBUTTONUP) and self.on_click:
                btn = "left" if m == WM_LBUTTONUP else "right"
                self.root.after(0, lambda: self.on_click(btn))
                return 0
        except Exception:
            pass
        return user32.DefWindowProcW(h, m, w, l)

    def _present(self, img):
        arr = np.asarray(img, dtype=np.uint16)                       # H, W, 4 (RGBA)
        a = arr[:, :, 3:4]
        bgra = np.empty((self.H, self.W, 4), np.uint8)
        bgra[:, :, 0:3] = ((arr[:, :, [2, 1, 0]] * a + 127) // 255).astype(np.uint8)  # premultiplied
        bgra[:, :, 3] = arr[:, :, 3]
        ctypes.memmove(self.bits, bgra.ctypes.data, bgra.nbytes)
        size = wintypes.SIZE(self.W, self.H)
        src = wintypes.POINT(0, 0)
        blend = BLENDFUNCTION(0, 0, 255, 1)
        user32.UpdateLayeredWindow(self.hwnd, self.screen_dc, ctypes.byref(self.pos), ctypes.byref(size),
                                   self.mem_dc, ctypes.byref(src), 0, ctypes.byref(blend), 2)

    # ------------------------------------------------------------------ public API (UI thread)
    def push_level(self, rms):  # audio thread
        self.levels.append(rms)

    def set_dirty(self):
        self._dirty = True

    def set_live(self, live=True):
        self.live = live
        self._dirty = True

    def set_state(self, state, mode=None, handsfree=None):
        if state == "recording" and self.state != "recording":
            self.bars = [0.0] * self.NBARS
            self.level = 0.0
            self.live = False
            self.reposition()
        self.state = state
        if mode:
            self.mode = mode
        if handsfree is not None:
            self.handsfree = handsfree
        self._dirty = True

    def flash(self, msg, seconds=2.2):
        self.message, self.msg_until = msg, time.time() + seconds
        self.reposition()
        self._dirty = True

    def set_persistent(self, msg):
        self.persistent = msg
        self._dirty = True

    def reposition(self):
        l, t, r, b = winapi.work_area_for_foreground()
        m = int(6 * self.s)
        pos = self.cfg.get("indicator_position", "bottom")
        if pos not in self.POSITIONS:
            pos = "bottom"
        self.vert = "top" if pos.startswith("top") else ("bottom" if pos.startswith("bottom") else "middle")
        self.horiz = "left" if pos.endswith("left") else ("right" if pos.endswith("right") else "center")
        x = {"left": l + m, "right": r - self.W - m}.get(self.horiz, (l + r) // 2 - self.W // 2)
        y = {"top": t + m, "bottom": b - self.H - m}.get(self.vert, (t + b) // 2 - self.H // 2)
        self.pos = wintypes.POINT(x, y)
        user32.SetWindowPos(self.hwnd, wintypes.HWND(-1), 0, 0, 0, 0, SWP)
        self._dirty = True

    # ------------------------------------------------------------------ layout targets
    def _text(self):
        return self.message if time.time() < self.msg_until else self.persistent

    def _target(self):
        """(width, height, opacity 0..1) in logical px."""
        if self.state == "recording":
            return (132 if (self.handsfree or self.mode == "command") else 112), 34, 1.0
        if self.state == "processing":
            return 64, 34, 1.0
        text = self._text()
        if text:
            tw = self.font.getlength(text) / (self.s * self.SS)
            return min(280, tw + 32), 34, 1.0
        side = getattr(self, "vert", "") == "middle" and getattr(self, "horiz", "") != "center"   # side edge: upright
        voice = self.cfg.get("voice_enabled", True)
        if self.hover and voice:
            return (10, 46, 0.95) if side else (46, 10, 0.95)
        dims = (6, 36) if side else (36, 6)
        if self.cfg.get("show_idle_pill", True) and voice:
            return dims + (0.55,)
        return dims + (0.0,)

    # ------------------------------------------------------------------ animation loop
    def _tick(self):
        try:
            self._frame()
        except Exception:
            import logging
            logging.getLogger("murmur.overlay").exception("frame")
        finally:
            active = self.state in ("recording", "processing") or not (
                self.w.settled and self.h.settled and abs(self.a.target - self.a.v) < 0.01)
            self.root.after(16 if active else 120, self._tick)

    def _frame(self):
        now = time.time()
        dt = min(0.05, now - self._last)
        self._last = now
        self._phase += dt
        self._check_hover()
        tw, th, ta = self._target()
        self.w.target, self.h.target, self.a.target = tw, th, ta

        # audio level -> smoothed (fast attack, slower release)
        if self.levels:
            raw = max(self.levels)
            self.levels.clear()
            lv = min(1.0, math.sqrt(max(raw, 0.0) * 18))
            k = 0.55 if lv > self.level else 0.12
            self.level += (lv - self.level) * k
        elif self.state != "recording":
            self.level *= 0.85

        moving = not (self.w.settled and self.h.settled and abs(ta - self.a.v) < 0.01)
        if not (moving or self._dirty or self.state in ("recording", "processing")):
            return
        self.w.step(dt), self.h.step(dt), self.a.step(dt)
        self._dirty = False
        if now - self._topmost_t > 2:
            user32.SetWindowPos(self.hwnd, wintypes.HWND(-1), 0, 0, 0, 0, SWP)
            self._topmost_t = now
        self._present(self._render(now))

    def _check_hover(self):
        """Grow the idle marker when the mouse comes near, so it's easy to click."""
        if self.state != "idle" or self._text():
            if self.hover:
                self.hover, self._dirty = False, True
            return
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        l, t, r, b = self._pill
        m = int(14 * self.s)
        near = l - m <= pt.x <= r + m and t - m <= pt.y <= b + m
        if near != self.hover:
            self.hover, self._dirty = near, True

    # ------------------------------------------------------------------ drawing
    def _shadow(self, w, h, r):
        key = (w, h)
        sh = self._shadow_cache.get(key)
        if sh is None:
            pad = int(12 * self.s)
            sh = Image.new("L", (w + pad * 2, h + pad * 2), 0)
            ImageDraw.Draw(sh).rounded_rectangle([pad, pad + int(2 * self.s), pad + w, pad + h + int(2 * self.s)],
                                                 radius=r, fill=110)
            sh = sh.filter(ImageFilter.GaussianBlur(5 * self.s))
            if len(self._shadow_cache) > 400:
                self._shadow_cache.clear()
            self._shadow_cache[key] = sh
        return sh

    def _render(self, now):
        S, s = self.SS, self.s
        W, H = self.W, self.H
        alpha = max(0.0, min(1.0, self.a.v))
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        if alpha < 0.01:
            return img
        w, h = max(4, int(round(self.w.v * s))), max(3, int(round(self.h.v * s)))
        m = int(8 * s)
        x0 = {"left": m, "right": W - m - w}.get(self.horiz, (W - w) // 2)
        y0 = {"top": m, "bottom": H - m - h}.get(self.vert, (H - h) // 2)
        r = min(w, h) // 2
        self._pill = (self.pos.x + x0, self.pos.y + y0, self.pos.x + x0 + w, self.pos.y + y0 + h)
        if self.state == "idle" and not self._text():
            # invisible (alpha 1) pad around the tiny idle marker: a comfortable click target
            pad = int(8 * s)
            ImageDraw.Draw(img).rectangle([max(0, x0 - pad), max(0, y0 - pad), min(W - 1, x0 + w + pad),
                                           min(H - 1, y0 + h + pad)], fill=(0, 0, 0, 1))

        # shadow (only for the big states, it would look heavy on the idle hairline)
        if h > 12 * s:
            sh = self._shadow(w, h, r)
            pad = int(12 * s)
            shadow_layer = Image.new("RGBA", sh.size, (0, 0, 0, 0))
            shadow_layer.putalpha(sh.point(lambda v: int(v * alpha)))
            img.alpha_composite(shadow_layer, (x0 - pad, y0 - pad))

        # pill body at 2x for crisp anti-aliasing
        body = Image.new("RGBA", (w * S, h * S), (0, 0, 0, 0))
        d = ImageDraw.Draw(body)
        idle_marker = self.state == "idle" and not self._text()
        everyday = self.cfg.get("dictation_mode", "prompt") == "everyday"
        fill = ((EVERYDAY if everyday else WHITE) if idle_marker else BG) + (int(235 * alpha),)
        d.rounded_rectangle([0, 0, w * S - 1, h * S - 1], radius=r * S, fill=fill,
                            outline=((0, 0, 0, int(90 * alpha)) if idle_marker else (255, 255, 255, int(28 * alpha))),
                            width=max(1, int(1 * s * S)))   # dark edge keeps the light marker visible on white pages
        cx, cy = w * S / 2, h * S / 2
        content_a = max(0.0, min(1.0, (self.h.v - 14) / 16)) * alpha  # fade content in as it grows

        if content_a > 0.02 and self.state == "recording":
            if not self.live:     # mic still opening: soft breathing, the beep comes when it's live
                content_a *= 0.35 + 0.25 * math.sin(now * 9)
            self._draw_wave(d, w * S, h * S, content_a, now)
        elif content_a > 0.02 and self.state == "processing":
            for i in range(3):
                ph = (now * 2.4 - i * 0.18) % 1.0
                k = 0.35 + 0.65 * max(0.0, math.sin(ph * math.pi)) ** 2
                rr = 2.6 * s * S
                xx = cx + (i - 1) * 9 * s * S
                d.ellipse([xx - rr, cy - rr, xx + rr, cy + rr], fill=WHITE + (int(255 * k * content_a),))
        elif content_a > 0.02:
            text = self._text()
            if text:
                d.text((cx, cy), text, font=self.font, fill=WHITE + (int(240 * content_a),), anchor="mm")

        body = body.resize((w, h), Image.LANCZOS)
        img.alpha_composite(body, (x0, y0))
        return img

    def _draw_wave(self, d, W2, H2, ca, now):
        S, s = self.SS, self.s
        n = self.NBARS
        extra = self.handsfree or self.mode == "command"
        left = 16 * s * S
        right = W2 - (34 if extra else 16) * s * S
        span = right - left
        step = span / (n - 1)
        bw = 2.6 * s * S
        maxh = H2 - 14 * s * S
        color = ACCENT.get(self.mode, WHITE)
        if self.mode == "dictate" and self.cfg.get("dictation_mode", "prompt") == "everyday":
            color = EVERYDAY
        for i in range(n):
            # centre-weighted envelope + gentle per-bar motion so it feels alive, not random
            u = (i - (n - 1) / 2) / ((n - 1) / 2)
            env = 0.35 + 0.65 * math.exp(-2.2 * u * u)
            wob = 0.72 + 0.28 * math.sin(now * 7.0 + i * 1.7) * math.sin(now * 3.1 + i * 0.9)
            target = max(0.08, min(1.0, self.level * 1.35 * env * wob))
            self.bars[i] += (target - self.bars[i]) * 0.45
            bh = max(bw, self.bars[i] * maxh)
            x = left + i * step
            d.rounded_rectangle([x - bw / 2, H2 / 2 - bh / 2, x + bw / 2, H2 / 2 + bh / 2],
                                radius=bw / 2, fill=color + (int(255 * ca),))
        if self.mode == "command":
            # small sparkle glyph on the right
            x, y, k = W2 - 19 * s * S, H2 / 2, 5 * s * S
            d.polygon([(x, y - k), (x + k * 0.28, y - k * 0.28), (x + k, y), (x + k * 0.28, y + k * 0.28),
                       (x, y + k), (x - k * 0.28, y + k * 0.28), (x - k, y), (x - k * 0.28, y - k * 0.28)],
                      fill=ACCENT["command"] + (int(255 * ca),))
        elif self.handsfree:
            # stop button: tells you it's latched on and how to end it
            x, y, k = W2 - 19 * s * S, H2 / 2, 4.2 * s * S
            d.rounded_rectangle([x - k, y - k, x + k, y + k], radius=1.6 * s * S, fill=RED + (int(255 * ca),))
