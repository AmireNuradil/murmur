"""Small card next to the indicator showing a dictation with Copy / Insert.

Shown when there was nowhere to type the text (desktop, a button or list had focus...), or when
you click the indicator (your last dictation). It never takes focus, so you can click into the
right text box first and then press Insert.
"""
import ctypes
import os
import re
import time
import tkinter as tk
from ctypes import wintypes

from . import winapi

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetParent.argtypes = (wintypes.HWND,)
user32.GetParent.restype = wintypes.HWND
user32.GetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int)
user32.GetWindowLongW.restype = ctypes.c_long
user32.SetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int, ctypes.c_long)
user32.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)

BG, PANEL, FG, DIM, ACC = "#0e0e10", "#1c1c20", "#f5f5f7", "#8e8e93", "#ffffff"
GWL_EXSTYLE = -20
WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TOPMOST = 0x08000000, 0x00000080, 0x00000008


class Popup:
    def __init__(self, root, cfg, ctl):
        self.root, self.cfg, self.ctl = root, cfg, ctl
        self.win = None
        self.text = ""
        self._hide_at = 0.0
        self._s = max(1.0, root.winfo_fpixels("1i") / 96.0)

    @property
    def visible(self):
        return self.win is not None

    def _px(self, v):
        return int(v * self._s)

    def _font(self, size, bold=False):
        return ("Segoe UI Semibold" if bold else "Segoe UI", size)

    def _button(self, parent, label, cmd, primary=False):
        bg = ACC if primary else PANEL
        fg = BG if primary else FG
        b = tk.Label(parent, text=label, bg=bg, fg=fg, font=self._font(10, True), cursor="hand2",
                     padx=self._px(14), pady=self._px(5))
        hover = "#d9d9de" if primary else "#2c2c32"
        b.bind("<Enter>", lambda e: b.config(bg=hover))
        b.bind("<Leave>", lambda e: b.config(bg=bg))
        b.bind("<ButtonRelease-1>", lambda e: cmd())
        return b

    def show(self, text, reason="last", question="", action=None):
        """reason: 'not_typed' (there was nowhere to type it), 'last' (you clicked the indicator)
        or 'answer' (Ask mode: the answer to `question`)."""
        self.hide()
        if not text.strip():
            return
        self.text = text.strip()
        w = tk.Toplevel(self.root, bg=BG)
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        w.withdraw()
        outer = tk.Frame(w, bg=BG, padx=self._px(14), pady=self._px(12))
        outer.pack(fill="both", expand=True)
        head = tk.Frame(outer, bg=BG)
        head.pack(fill="x")
        if reason == "reminder" and not action:     # stays until you press Done
            action = ("Done", lambda: None)
        title = {"not_typed": "Couldn't find a text box – it's on your clipboard too",
                 "reminder": "⏰ Reminder · " + time.strftime("%H:%M"),
                 "answer": ("Murmur · " + question[:60] + ("…" if len(question) > 60 else "")) if question else "Murmur"
                 }.get(reason, "Last dictation")
        tk.Label(head, text=title, bg=BG, fg=DIM, font=self._font(9)).pack(side="left")
        close = tk.Label(head, text="✕", bg=BG, fg=DIM, font=self._font(10), cursor="hand2")
        close.pack(side="right")
        close.bind("<ButtonRelease-1>", lambda e: self.hide())
        close.bind("<Enter>", lambda e: close.config(fg=FG))
        close.bind("<Leave>", lambda e: close.config(fg=DIM))

        chars = 52
        lines = sum(max(1, -(-len(p) // chars)) for p in self.text.split("\n"))
        body = tk.Text(outer, bg=BG, fg=FG, font=self._font(11), wrap="word", bd=0, highlightthickness=0,
                       width=chars, height=min(14 if reason in ("answer", "reminder") else 8, lines), padx=0, pady=self._px(6), cursor="xterm",
                       selectbackground="#3a3a40", insertwidth=0)
        body.insert("1.0", self.text)
        body.config(state="disabled")
        body.pack(fill="both", expand=True)

        row = tk.Frame(outer, bg=BG)
        row.pack(fill="x", pady=(self._px(6), 0))
        hint = "Click where it should go, then Insert (or Ctrl+V)" if reason == "not_typed" else ""
        if hint:
            tk.Label(row, text=hint, bg=BG, fg=DIM, font=self._font(9)).pack(side="left")
        if action:                         # ("Forget", fn) or a list of them; fn() returns the text to show after
            for i, (label, fn) in enumerate(action if isinstance(action, list) else [action]):
                def run(fn=fn):
                    try:
                        done = fn()
                    except Exception as e:
                        done = f"Failed: {e}"
                    if done:
                        self.show(done, "answer", question)
                    else:
                        self.hide()
                self._button(row, label, run, primary=i == 0).pack(side="right", padx=(0, self._px(8) if i else 0))
        else:
            self._button(row, "Insert", self._insert, primary=True).pack(side="right")
        self._copy_btn = self._button(row, "Copy", self._copy)
        self._copy_btn.pack(side="right", padx=(0, self._px(8)))
        links = re.findall(r"(?:https?://|www\.)[^\s\"'<>)\]]+|\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|org|io|net|ru|kz|dev|ai|app)"
                           r"/[^\s\"'<>)\]]*", self.text) if reason == "answer" else []
        if links:                          # opening a link is always your click, never automatic
            url = links[0].rstrip(".,;")
            url = url if url.startswith("http") else "https://" + url
            self._button(row, "Open link", lambda: (os.startfile(url), self.hide())).pack(
                side="right", padx=(0, self._px(8)))

        w.update_idletasks()
        try:   # fit the text box to the real number of wrapped lines (measured with the real font)
            import tkinter.font as tkfont
            fnt = tkfont.Font(root=w, font=self._font(11))
            avail = chars * fnt.measure("0")
            n = 0
            for para in self.text.split("\n"):
                line, n = "", n + 1
                for word in para.split(" "):
                    trial = (line + " " + word) if line else word
                    if line and fnt.measure(trial) > avail:
                        n, line = n + 1, word
                        while fnt.measure(line) > avail:          # a very long word (a link) wraps by itself
                            cut = max(1, int(len(line) * avail / max(1, fnt.measure(line))))
                            line, n = line[cut:], n + 1
                    else:
                        line = trial
            body.config(height=max(1, min(14 if reason in ("answer", "reminder") else 8, n)))
            w.update_idletasks()
        except Exception:
            pass
        self._style_native(w)
        self._place(w)
        w.deiconify()
        self.win = w
        self._hide_at = time.time() + {"not_typed": 120, "answer": 90, "reminder": 7 * 86400}.get(reason, 20)
        self._watch()

    def _style_native(self, w):
        hwnd = user32.GetParent(w.winfo_id()) or w.winfo_id()
        ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST)
        try:   # Windows 11: rounded corners + subtle border
            dwm = ctypes.WinDLL("dwmapi")
            dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(ctypes.c_int(2)), 4)
            dwm.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(ctypes.c_uint(0x00403A3A)), 4)
        except Exception:
            pass

    def _place(self, w):
        ov = self.ctl.overlay
        l, t, r, b = ov._pill
        L, T, R, B = winapi.work_area_for_foreground()
        pw, ph = w.winfo_reqwidth(), w.winfo_reqheight()
        gap = self._px(10)
        if ov.vert == "bottom":
            x, y = (l + r) // 2 - pw // 2, t - ph - gap
        elif ov.vert == "top":
            x, y = (l + r) // 2 - pw // 2, b + gap
        elif ov.horiz == "left":
            x, y = r + gap, (t + b) // 2 - ph // 2
        else:
            x, y = l - pw - gap, (t + b) // 2 - ph // 2
        x = max(L + gap, min(x, R - pw - gap))
        y = max(T + gap, min(y, B - ph - gap))
        w.geometry(f"{pw}x{ph}+{x}+{y}")

    def _mouse_over(self):
        if not self.win:
            return False
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        x, y = self.win.winfo_rootx(), self.win.winfo_rooty()
        return x <= pt.x <= x + self.win.winfo_width() and y <= pt.y <= y + self.win.winfo_height()

    def _watch(self):
        if not self.win:
            return
        if self._mouse_over():
            self._hide_at = max(self._hide_at, time.time() + 4)
        if time.time() >= self._hide_at:
            self.hide()
            return
        self.root.after(250, self._watch)

    def hide(self):
        if self.win is not None:
            try:
                self.win.destroy()
            except Exception:
                pass
            self.win = None

    def _copy(self):
        winapi.set_clipboard_text(self.text, private=False)
        btn = self._copy_btn
        btn.config(text="Copied ✓")
        self._hide_at = max(self._hide_at, time.time() + 6)
        self.root.after(1500, lambda: btn.winfo_exists() and btn.config(text="Copy"))

    def _insert(self):
        text = self.text
        self.hide()
        self.ctl.insert_later(text)
