"""Mouse side buttons (XBUTTON1 = rear/"Back", XBUTTON2 = front/"Forward").

A low-level mouse hook catches the side buttons and swallows them, so they no longer do
browser Back/Forward while Murmur is running (other mouse input passes straight through).

The hook runs in its own tiny helper process (`python -m murmur.mouse`). Windows calls a
low-level hook for EVERY mouse move, and inside Murmur's main process the hook had to wait
whenever Whisper or the UI was busy (measured up to ~100 ms), which made the cursor stutter.
The helper does nothing else, so the mouse never waits. Main <-> helper talk over pipes:
main sends "cfg <wanted> <enabled> <passthrough>", the helper answers "x1" / "x2".
"""
import os
import subprocess
import sys
import time
import ctypes
import logging
import threading
from ctypes import wintypes

log = logging.getLogger("murmur.mouse")

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WH_MOUSE_LL = 14
WM_XBUTTONDOWN = 0x020B
WM_XBUTTONUP = 0x020C
WM_QUIT = 0x0012
LLMHF_INJECTED = 0x01


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
user32.SetWindowsHookExW.argtypes = (ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD)
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.CallNextHookEx.argtypes = (wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = (wintypes.HHOOK,)
user32.GetMessageW.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT)
user32.PostThreadMessageW.argtypes = (wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
kernel32.GetModuleHandleW.argtypes = (wintypes.LPCWSTR,)
kernel32.GetModuleHandleW.restype = wintypes.HMODULE

NAMES = {"x1": 1, "x2": 2, "back": 1, "forward": 2}


class _Hook:
    """The actual hook (runs inside the helper process, or in-process as a fallback)."""

    def __init__(self, events):
        self.events = events
        self.wanted = set()          # {1, 2}
        self.enabled = True
        self.passthrough = False     # True while a game / fullscreen app is in front: buttons work normally
        self._hook = None
        self._tid = None
        self._proc = HOOKPROC(self._callback)   # keep a reference (or it gets garbage-collected)

    def configure(self, wanted_names, enabled):
        self.wanted = {NAMES[n] for n in wanted_names if n in NAMES}
        self.enabled = enabled

    def _callback(self, code, wparam, lparam):
        # Keep this fast: Windows drops hooks that take too long. Mouse moves exit on line 1.
        if code == 0 and (wparam == WM_XBUTTONDOWN or wparam == WM_XBUTTONUP) and self.enabled:
            info = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
            btn = (info.mouseData >> 16) & 0xFFFF
            # (injected clicks are accepted too: mouse software like G Hub sends remapped buttons that way)
            if btn in self.wanted and not self.passthrough:
                if wparam == WM_XBUTTONDOWN:
                    self.events.put_nowait("x%d" % btn)
                return 1  # swallow both down and up
        return user32.CallNextHookEx(None, code, wparam, lparam)

    def _run(self):
        self._tid = kernel32.GetCurrentThreadId()
        self._hook = user32.SetWindowsHookExW(WH_MOUSE_LL, self._proc, kernel32.GetModuleHandleW(None), 0)
        if not self._hook:
            log.error("Could not install mouse hook (error %s)", ctypes.get_last_error())
            return
        log.info("Mouse side buttons active")
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
        user32.UnhookWindowsHookEx(self._hook)

    def start(self):
        threading.Thread(target=self._run, daemon=True, name="mouse-hook").start()

    def stop(self):
        if self._tid:
            user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)


class MouseButtons:
    """Puts "x1"/"x2" press events on `events`. Same interface whether the hook runs in the helper
    process (normal) or in this process (fallback if the helper can't start)."""

    def __init__(self, events):
        self.events = events
        self._wanted, self._enabled, self._pass = set(), True, False
        self._proc = None
        self._local = None
        self._wlock = threading.Lock()
        self._stopping = False

    # -- state (sent to the helper on every change)
    @property
    def wanted(self):
        return self._wanted

    @property
    def passthrough(self):
        return self._pass

    @passthrough.setter
    def passthrough(self, v):
        self._pass = bool(v)
        self._push()

    def configure(self, wanted_names, enabled):
        self._wanted = {NAMES[n] for n in wanted_names if n in NAMES}
        self._enabled = enabled
        self._push()

    def _push(self):
        if self._local is not None:
            self._local.wanted, self._local.enabled, self._local.passthrough = self._wanted, self._enabled, self._pass
            return
        p = self._proc
        if p is None or p.poll() is not None:
            return
        line = "cfg %s %d %d\n" % (",".join(map(str, sorted(self._wanted))) or "-", self._enabled, self._pass)
        try:
            with self._wlock:
                p.stdin.write(line.encode())
                p.stdin.flush()
        except Exception:
            log.exception("mouse helper write")

    # -- lifecycle
    def start(self):
        threading.Thread(target=self._supervise, daemon=True, name="mouse-helper").start()

    def _spawn(self):
        from .launch import CWD, command
        flags = 0x08000000 | 0x00008000                 # CREATE_NO_WINDOW | ABOVE_NORMAL_PRIORITY_CLASS
        return subprocess.Popen(command("mouse", os.getpid()), cwd=CWD,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                creationflags=flags)

    def _supervise(self):
        fails = 0
        while not self._stopping:
            try:
                self._proc = self._spawn()
            except Exception:
                log.exception("mouse helper start")
                self._proc = None
            if self._proc is not None:
                self._push()
                t0 = time.time()
                for raw in self._proc.stdout:            # blocks until the helper exits
                    msg = raw.decode(errors="ignore").strip()
                    if msg in ("x1", "x2"):
                        self.events.put_nowait(msg)
                    elif msg == "ready":
                        log.info("Mouse side buttons active (helper process %s)", self._proc.pid)
                    elif msg.startswith("error"):
                        log.error("mouse helper: %s", msg)
                try:
                    code = self._proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    code = None
                for pipe in (self._proc.stdin, self._proc.stdout):
                    try:
                        pipe.close()
                    except Exception:
                        pass
                # When Windows shuts down or sleeps, or Murmur is closed, the helper ends a moment before
                # Murmur does. Wait a second, so only a real crash of the helper is written to the log.
                time.sleep(1.0)
                if self._stopping:
                    return
                fails = fails + 1 if time.time() - t0 < 10 else 0
                log.warning("mouse helper exited (code %s), restarting",
                            hex(code & 0xFFFFFFFF) if isinstance(code, int) and abs(code) > 255 else code)
            else:
                fails += 1
            if fails >= 3:
                log.error("mouse helper keeps failing – running the hook inside Murmur instead")
                self._local = _Hook(self.events)
                self._push()
                self._local.start()
                return
            if self._proc is None:
                time.sleep(0.5)

    def stop(self):
        self._stopping = True
        if self._local is not None:
            self._local.stop()
        p = self._proc
        if p is not None and p.poll() is None:
            try:
                p.stdin.close()      # helper exits when its input closes
                p.wait(1)
            except Exception:
                p.kill()


# ---------------------------------------------------------------- helper process

def _helper(parent_pid):
    out_lock = threading.Lock()

    class Out:
        def put_nowait(self, msg):
            with out_lock:
                try:
                    sys.stdout.write(msg + "\n")
                    sys.stdout.flush()
                except Exception:
                    os._exit(0)

    hook = _Hook(Out())
    hook.wanted, hook.enabled = set(), False      # until the first "cfg" line arrives

    def read_cmds():
        for line in sys.stdin:                      # ends when Murmur closes the pipe or dies
            parts = line.split()
            if len(parts) == 4 and parts[0] == "cfg":
                hook.wanted = set() if parts[1] == "-" else {int(x) for x in parts[1].split(",")}
                hook.enabled = parts[2] == "1"
                hook.passthrough = parts[3] == "1"
        os._exit(0)

    def watch_parent():                             # belt and braces: exit if Murmur is gone
        SYNCHRONIZE = 0x00100000
        h = kernel32.OpenProcess(SYNCHRONIZE, False, parent_pid) if parent_pid else None
        if not h:
            return
        kernel32.WaitForSingleObject(h, 0xFFFFFFFF)
        os._exit(0)

    threading.Thread(target=read_cmds, daemon=True).start()
    threading.Thread(target=watch_parent, daemon=True).start()
    hook._tid = kernel32.GetCurrentThreadId()
    hook._hook = user32.SetWindowsHookExW(WH_MOUSE_LL, hook._proc, kernel32.GetModuleHandleW(None), 0)
    if not hook._hook:
        Out().put_nowait("error hook %s" % ctypes.get_last_error())
        os._exit(1)
    Out().put_nowait("ready")
    msg = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        pass


def helper_main(argv):
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    _helper(int(argv[0]) if argv else 0)


if __name__ == "__main__":
    helper_main(sys.argv[1:])
