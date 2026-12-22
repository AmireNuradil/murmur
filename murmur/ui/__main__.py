import ctypes
import json
import os
import subprocess
import sys
import time

import requests
import webview

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
DATA = os.path.join(ROOT, "data")
TITLE = "Murmur"
STARTUP_LNK = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup\Murmur.lnk")


def already_open():
    """Bring an open Murmur app window to the front instead of opening a second one."""
    k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
    k32.CreateMutexW(None, False, "Local\\MurmurAppWindow")
    if k32.GetLastError() != 183:            # ERROR_ALREADY_EXISTS
        return False
    hwnd = u32.FindWindowW(None, TITLE)
    if hwnd:
        u32.ShowWindow(hwnd, 9)
        u32.SetForegroundWindow(hwnd)
    return True


class Bridge:
    """Called from the page as window.pywebview.api.<name>(...)."""
    def __init__(self, page):
        self.page = page
        self._api = None

    def _conn(self):
        try:
            with open(os.path.join(DATA, "api.json"), encoding="utf-8") as f:
                self._api = json.load(f)
        except (OSError, ValueError):
            self._api = None
        return self._api

    def call(self, path, body=None):
        for attempt in (0, 1):
            api = self._api or self._conn()
            if not api:
                return {"error": "offline"}
            url = f"http://127.0.0.1:{api['port']}/{path.strip('/')}"
            try:
                h = {"X-Murmur-Token": api["token"]}
                r = requests.post(url, json=body or {}, headers=h, timeout=120) if body is not None else \
                    requests.get(url, headers=h, timeout=30)
                return r.json()
            except requests.RequestException:
                self._api = None                 # Murmur restarted: new port/token, read again once
        return {"error": "offline"}

    def start_murmur(self):
        if os.path.exists(STARTUP_LNK):
            os.startfile(STARTUP_LNK)
        else:
            from murmur.launch import CWD, command
            subprocess.Popen(command(), cwd=CWD, creationflags=0x08000000)
        for _ in range(40):
            time.sleep(0.5)
            if self._conn() and self.call("state").get("error") is None:
                return True
        return False

    def start_page(self):
        return self.page

    def copy(self, text):
        import tkinter
        r = tkinter.Tk()
        r.withdraw()
        r.clipboard_clear()
        r.clipboard_append(text)
        r.update()
        r.destroy()
        return True

    def save_png(self, b64, folder=None):
        """Save the share card to Pictures\\Murmur. Returns the file's path."""
        import base64
        import datetime
        folder = folder or os.path.join(os.path.expanduser("~"), "Pictures", "Murmur")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, datetime.datetime.now().strftime("murmur-stats-%Y%m%d-%H%M%S.png"))
        with open(path, "wb") as f:
            f.write(base64.b64decode(b64))
        return path

    def copy_png(self, b64):
        """Put the share card on the clipboard as an image (paste it into any chat or post)."""
        import base64
        import io
        from PIL import Image
        img = Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")
        bmp = io.BytesIO()
        img.save(bmp, "BMP")
        data = bmp.getvalue()[14:]                      # a DIB is a BMP without its file header
        k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
        k32.GlobalAlloc.restype = ctypes.c_void_p
        k32.GlobalLock.restype = ctypes.c_void_p
        k32.GlobalLock.argtypes = k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        u32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        h = k32.GlobalAlloc(0x0002, len(data))          # GMEM_MOVEABLE
        ctypes.memmove(k32.GlobalLock(h), data, len(data))
        k32.GlobalUnlock(h)
        if not u32.OpenClipboard(None):
            return False
        try:
            u32.EmptyClipboard()
            return bool(u32.SetClipboardData(8, h))     # CF_DIB; Windows owns the memory now
        finally:
            u32.CloseClipboard()

    def pick(self, what="folder"):
        """Windows' own dialog to choose a project folder or a page (.html). '' if closed."""
        w = webview.windows[0]
        if what == "folder":
            r = w.create_file_dialog(webview.FileDialog.FOLDER)
        else:
            r = w.create_file_dialog(webview.FileDialog.OPEN, file_types=("Web pages (*.html;*.htm)",))
        return (r[0] if isinstance(r, (list, tuple)) else r) if r else ""

    def show_file(self, path):
        if path and os.path.exists(path):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        return True

    def open_path(self, path):
        if path and os.path.exists(path):
            os.startfile(path)
        return True


def main():
    if already_open():
        return
    page = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    webview.create_window(TITLE, os.path.join(HERE, "index.html"), js_api=Bridge(page), width=1180, height=800,
                          min_size=(900, 600), background_color="#171D2E", text_select=True)
    webview.start(private_mode=True, storage_path=None)


if __name__ == "__main__":
    main()
