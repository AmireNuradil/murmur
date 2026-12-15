"""Text from a window's pixels, for apps that hide their text from Windows (Claude/Electron apps, games,
images, PDFs in some viewers). Murmur Full feature, off by default (setting memory_ocr).

- Uses Windows' own OCR (Windows.Media.Ocr, the same engine as the Snipping Tool): local, nothing installed,
  ~40-80 ms per window. One small PowerShell helper stays running so each read costs no start-up time.
- The screenshot is written to Murmur's encrypted memory folder only for the OCR call and deleted at once;
  only the recognised text is kept (by screen memory).
- Russian engine first (it also reads Latin letters); look-alike letters are then fixed word by word
  (a Latin word with a Cyrillic "а" inside becomes all Latin, and the other way round).
"""
import ctypes
import json
import logging
import os
import re
import subprocess
import threading
from ctypes import wintypes

log = logging.getLogger(__name__)
user32 = ctypes.windll.user32

HELPER = r"""
[Console]::InputEncoding = [Text.Encoding]::UTF8
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | ? { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
Function Await($t, $type) { $n = $asTask.MakeGenericMethod($type).Invoke($null, @($t)); $n.Wait(-1) | Out-Null; $n.Result }
$engines = @{}
foreach ($tag in 'ru', 'en-US') {
  try { $e = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new($tag)); if ($e) { $engines[$tag] = $e } } catch {}
}
if ($engines.Count -eq 0) { $e = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages(); if ($e) { $engines['user'] = $e } }
[Console]::Out.WriteLine((@{ ready = $true; langs = @($engines.Keys) } | ConvertTo-Json -Compress))
[Console]::Out.Flush()
while ($true) {
  $line = [Console]::In.ReadLine()
  if ($line -eq $null -or $line -eq 'quit') { break }
  $req = $line | ConvertFrom-Json
  try {
    $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($req.path)) ([Windows.Storage.StorageFile])
    $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    $dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bmp = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $eng = $engines[$req.lang]; if (-not $eng) { $eng = @($engines.Values)[0] }
    $res = Await ($eng.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
    $lines = @($res.Lines | % { $_.Text })
    $stream.Dispose(); $bmp.Dispose()
    [Console]::Out.WriteLine((@{ ok = $true; lines = $lines } | ConvertTo-Json -Compress))
  } catch {
    [Console]::Out.WriteLine((@{ ok = $false; error = "$_" } | ConvertTo-Json -Compress))
  }
  [Console]::Out.Flush()
}
"""

_CYR2LAT = str.maketrans("аеорсхукмтнвАЕОРСХУКМТНВ", "aeopcxykmtHBAEOPCXYKMTHB")
_CYR2LAT_LINE = str.maketrans("аеорсхукмтнвиплАЕОРСХУКМТНВИПЛ", "aeopcxykmtHBunnAEOPCXYKMTHBUNN")   # English lines only
_LAT2CYR = str.maketrans("aeopcxyAEOPCXYKMTHB", "аеорсхуАЕОРСХУКМТНВ")


def fix_lookalikes(text):
    """Per word: mostly-Latin words get Latin letters, mostly-Cyrillic words get Cyrillic ones."""
    def fix(m):
        w = m.group(0)
        cyr = len(re.findall(r"[а-яёА-ЯЁ]", w))
        lat = len(re.findall(r"[a-zA-Z]", w))
        if cyr and lat:
            return w.translate(_CYR2LAT) if lat >= cyr else w.translate(_LAT2CYR)
        return w
    out = []
    for line in text.split("\n"):
        cyr = len(re.findall(r"[а-яёА-ЯЁ]", line))
        lat = len(re.findall(r"[a-zA-Z]", line))
        if lat and cyr <= lat * 0.2:          # an English line: every look-alike is Latin ("а container", "1440р")
            line = line.translate(_CYR2LAT_LINE)
            line = re.sub(r"\bl(?='m\b|'ll\b|'ve\b|'d\b)|(?<= )l(?= [a-z])", "I", line)     # l'm -> I'm, " l think"
        elif cyr and lat <= cyr * 0.2:        # a Russian line: the other way round
            line = line.translate(_LAT2CYR)
        out.append(re.sub(r"\w+", fix, line))
    return _digits_in_words("\n".join(out))


_UNITS = re.compile(r"(?i)^\d+(st|nd|rd|th|x|k|m|px|gb|mb|kb|ms|s|h|d|p|fps|hz|am|pm)$")


def _digits_in_words(text):
    """0 and 1 read inside a word are O and l ("0CR" -> OCR, "011amaClient" -> OllamaClient);
    real tokens like CS2, 1440p, 1st, v10, Qwen2.5 stay."""
    def fix(m):
        w = m.group(0)
        if _UNITS.match(w) or not re.search(r"[A-Za-z]{2,}", w):
            return w
        if not (re.match(r"^[01]+[A-Za-z]{2,}", w) or re.search(r"[A-Za-z][01]+[A-Za-z]", w)):
            return w
        if re.search(r"[2-9]", w):
            return w
        chars = list(w)
        for i, ch in enumerate(chars):
            if ch in "01":
                nxt = next((c for c in chars[i + 1:] if c.isalpha()), "")
                chars[i] = ("O" if nxt.isupper() or not nxt else "o") if ch == "0" else "l"
        out = "".join(chars)
        return out[0].upper() + out[1:] if w[0] in "01" and out[1:2].islower() else out
    return re.sub(r"\b\w+\b", fix, text)


class OCR:
    def __init__(self, work_dir):
        self.work_dir = work_dir
        self._proc = None
        self._lock = threading.Lock()
        self.langs = []
        self._last_use = 0.0
        self._idle_timer = None

    def _start(self):
        os.makedirs(self.work_dir, exist_ok=True)
        script = os.path.join(self.work_dir, "ocr_helper.ps1")
        with open(script, "w", encoding="utf-8-sig") as f:
            f.write(HELPER)
        self._proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", script],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            encoding="utf-8", bufsize=1, creationflags=0x08000000)          # CREATE_NO_WINDOW
        hello = json.loads(self._proc.stdout.readline() or "{}")
        self.langs = hello.get("langs") or []
        if isinstance(self.langs, str):
            self.langs = [self.langs]
        log.info("OCR helper ready (%s)", ", ".join(self.langs) or "no languages")

    def read_image(self, path, lang="ru"):
        with self._lock:
            if self._proc is None or self._proc.poll() is not None:
                self._start()
            self._proc.stdin.write(json.dumps({"path": path, "lang": lang}) + "\n")
            self._proc.stdin.flush()
            r = json.loads(self._proc.stdout.readline() or "{}")
        if not r.get("ok"):
            raise RuntimeError(r.get("error", "OCR failed"))
        lines = r.get("lines") or []
        if isinstance(lines, str):
            lines = [lines]
        self._schedule_idle_stop()
        return fix_lookalikes("\n".join(lines))

    def _schedule_idle_stop(self, idle=180):
        """The helper holds ~110 MB: stop it after `idle` seconds without use (restart costs ~0.6 s)."""
        import time
        self._last_use = time.time()
        if self._idle_timer is not None:
            return

        def arm(delay):
            self._idle_timer = threading.Timer(delay, check)
            self._idle_timer.daemon = True
            self._idle_timer.start()

        def check():
            left = idle - (time.time() - self._last_use)
            if left > 0:
                arm(left + 0.5)                            # used meanwhile: check again later
                return
            self._idle_timer = None
            self.stop()
            log.info("OCR helper stopped (idle)")
        arm(idle)

    def read_window(self, hwnd):
        """Screenshot a window (only its own rectangle), OCR it, delete the screenshot. '' if not possible."""
        from PIL import ImageGrab
        rect = window_rect(hwnd)
        if not rect:
            return ""
        l, t, r, b = rect
        if r - l < 80 or b - t < 40:
            return ""
        img = ImageGrab.grab(bbox=(l, t, r, b), all_screens=True)
        return self.read_pil(img)

    def read_pil(self, img):
        """OCR a PIL image (saved for the call only, then deleted)."""
        if max(img.size) > 4000:                                  # OCR engine limit
            k = 4000 / max(img.size)
            img = img.resize((int(img.width * k), int(img.height * k)))
        os.makedirs(self.work_dir, exist_ok=True)
        try:   # Windows EFS: the folder is readable only by this Windows account (same as screen memory)
            ctypes.windll.advapi32.EncryptFileW(self.work_dir)
        except Exception:
            pass
        path = os.path.join(self.work_dir, "ocr_frame.png")
        try:
            img.save(path, compress_level=1)
            return self.read_image(path)
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    def stop(self):
        with self._lock:
            if self._proc and self._proc.poll() is None:
                try:
                    self._proc.stdin.write("quit\n")
                    self._proc.stdin.flush()
                    self._proc.wait(2)
                except Exception:
                    self._proc.kill()
            self._proc = None


_shared = None
_shared_lock = threading.Lock()


def shared():
    """One OCR helper for all of Murmur (screen memory, dictation context, Ask)."""
    global _shared
    with _shared_lock:
        if _shared is None:
            from .config import DATA
            _shared = OCR(os.path.join(DATA, "memory"))
        return _shared


def read_hidden(hwnd, app=""):
    """OCR a window unless it is full-screen (games/videos) -- browsers excepted. '' when skipped/failed."""
    try:
        if is_fullscreen(hwnd) and app not in ("chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe"):
            return ""
        return shared().read_window(hwnd)
    except Exception as e:
        log.debug("OCR failed: %s", e)
        return ""


def window_rect(hwnd):
    """The window's visible rectangle in screen pixels (without the invisible resize border)."""
    r = wintypes.RECT()
    try:
        if ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 9, ctypes.byref(r), ctypes.sizeof(r)) == 0:
            return r.left, r.top, r.right, r.bottom
    except Exception:
        pass
    if user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r)):
        return r.left, r.top, r.right, r.bottom
    return None


def monitor_rect(hwnd):
    """The rectangle of the monitor the window is on (screen pixels)."""
    from .winapi import MONITORINFO
    mon = user32.MonitorFromWindow(hwnd, 2)
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if not user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
        return None
    m = mi.rcMonitor
    return m.left, m.top, m.right, m.bottom


def is_fullscreen(hwnd):
    """Covers its whole monitor (a game or a video): not worth OCR, and capturing could cost a game frames."""
    from .winapi import MONITORINFO
    rect = window_rect(hwnd)
    if not rect:
        return False
    mon = user32.MonitorFromWindow(hwnd, 2)
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if not user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
        return False
    m = mi.rcMonitor
    return rect[0] <= m.left and rect[1] <= m.top and rect[2] >= m.right and rect[3] >= m.bottom
