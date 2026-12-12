"""Microphone capture + little UI sounds."""
import logging
import math
import os
import threading
import time
import wave
import winsound

import numpy as np
import sounddevice as sd

from .config import DATA

log = logging.getLogger("murmur.audio")
SR = 16000


class Capture:
    """One dictation's audio: samples [start, end) of the open stream. stop() returns at once;
    audio() waits until the tail of the last word has arrived."""

    def __init__(self, rec, start, end, rate, gen):
        self.rec, self.start, self.end, self.rate, self.gen = rec, start, end, rate, gen

    def audio(self):
        return self.rec._collect(self)


class Recorder:
    """Microphone with instant start.

    The stream opens in the background (Windows takes ~0.3 s), so the press itself never waits.
    After a dictation the mic stays open for `mic_keep_warm_seconds` (audio is thrown away, only the
    last second is kept in memory), so the next press starts instantly and even catches the word
    you began a moment before pressing (`mic_preroll_seconds`).
    """

    KEEP = 1.5   # seconds of audio kept while not capturing (pre-roll source)

    def __init__(self, cfg, on_level=None, on_live=None):
        self.cfg = cfg
        self.on_level = on_level or (lambda v: None)
        self.on_live = on_live or (lambda: None)     # called once the mic is really recording
        self._stream = None
        self._chunks = []          # [(first_sample_index, mono float32)]
        self._n = 0                # samples received since the stream opened
        self._rate = SR
        self._cap_from = None      # sample index where the current capture starts (None = not capturing)
        self._lock = threading.Lock()
        self._opening = False
        self._open_err = None
        self._warm_timer = None
        self._live_cb_pending = False
        self._holds = []           # start indices of stopped captures not collected yet (don't trim them)
        self._last_end = 0         # end of the previous capture (pre-roll never reaches back past it)
        self._gen = 0              # bumps every time the stream (re)opens: sample indices restart at 0
        self.t0 = 0.0

    @property
    def active(self):
        """True while a dictation is being captured."""
        return self._cap_from is not None

    @property
    def is_open(self):
        return self._stream is not None

    def elapsed(self):
        return time.time() - self.t0 if self.active else 0.0

    def _cb(self, indata, frames, t, status):
        mono = indata[:, 0].copy() if indata.shape[1] == 1 else indata.mean(axis=1).astype(np.float32)
        with self._lock:
            self._chunks.append((self._n, mono))
            self._n += len(mono)
            capturing = self._cap_from is not None
            if not capturing:
                self._trim()
            fire = capturing and self._live_cb_pending
            if fire:
                self._live_cb_pending = False
        if capturing:
            self.on_level(float(np.sqrt(np.mean(mono * mono))) if len(mono) else 0.0)
        if fire:
            self.on_live()

    def _trim(self):
        """Drop old audio, keeping the pre-roll window and anything a pending capture still needs."""
        keep_from = self._n - int(self.KEEP * self._rate)
        if self._holds:
            keep_from = min(keep_from, min(self._holds))
        while len(self._chunks) > 1 and self._chunks[1][0] <= keep_from:
            self._chunks.pop(0)

    def _candidates(self):
        """(device, samplerate, channels) to try, best first. Some drivers / security software
        (e.g. Kaspersky mic protection) refuse one audio API but allow another."""
        dev = self.cfg.get("microphone")
        out = [(dev, SR, 1)]
        try:
            info = sd.query_devices(dev, "input")
            out.append((dev, int(info["default_samplerate"]), 1))
            for api in sd.query_hostapis():
                d = api.get("default_input_device", -1)
                if d is None or d < 0:
                    continue
                di = sd.query_devices(d)
                rate = int(di["default_samplerate"])
                out += [(d, rate, 1), (d, rate, max(1, min(2, di["max_input_channels"])))]
        except Exception:
            log.exception("enumerating audio devices")
        seen, uniq = set(), []
        for c in out:
            if c not in seen:
                seen.add(c)
                uniq.append(c)
        return uniq

    def _open_one(self, dev, rate, ch):
        with self._lock:
            self._chunks, self._n, self._rate = [], 0, rate
            self._holds = []
            self._last_end = 0
            self._gen += 1
        s = sd.InputStream(samplerate=rate, channels=ch, dtype="float32", device=dev,
                           blocksize=int(rate * 0.032), callback=self._cb)
        s.start()
        return s

    def _open(self):
        """Open the stream (slow: ~0.3 s). Raises RuntimeError if no microphone works."""
        tried = []
        cands = ([self._good] if getattr(self, "_good", None) else []) + self._candidates()
        for dev, rate, ch in cands:
            try:
                stream = self._open_one(dev, rate, ch)
                if getattr(self, "_good", None) != (dev, rate, ch):
                    log.info("Microphone opened: device=%s rate=%s ch=%s", dev, rate, ch)
                self._good = (dev, rate, ch)
                return stream
            except Exception as e:
                tried.append(f"{dev}@{rate}: {str(e)[:60]}")
                if getattr(self, "_good", None) == (dev, rate, ch):
                    self._good = None
        # a headset plugged in / removed since start: PortAudio only sees devices from its last init
        try:
            sd._terminate()
            sd._initialize()
            for dev, rate, ch in self._candidates():
                try:
                    stream = self._open_one(dev, rate, ch)
                    self._good = (dev, rate, ch)
                    log.info("Microphone opened after device refresh: device=%s rate=%s", dev, rate)
                    return stream
                except Exception as e:
                    tried.append(f"(refreshed) {dev}@{rate}: {str(e)[:60]}")
        except Exception:
            log.exception("refreshing audio devices")
        log.error("No microphone could be opened: %s", " | ".join(tried))
        raise RuntimeError("microphone blocked or unavailable")

    def _stream_ok(self):
        s = self._stream
        try:
            return s is not None and s.active
        except Exception:
            return False

    def start(self, on_fail=None):
        """Begin a capture. Returns at once; on_fail(exc) is called (from a thread) if the mic can't open."""
        self._cancel_warm_timer()
        self.t0 = time.time()
        if self._stream is not None and not self._stream_ok():
            log.info("Microphone stream died (device change?) – reopening")
            self._close(force=True)
        with self._lock:
            if self._stream is not None:
                pre = int(float(self.cfg.get("mic_preroll_seconds", 0.3) or 0) * self._rate)
                first = self._chunks[0][0] if self._chunks else self._n
                self._cap_from = max(first, self._n - pre, self._last_end)   # never re-use the last dictation's audio
                self._live_cb_pending = False
                live_now = True
            else:
                self._cap_from = 0
                self._live_cb_pending = True
                live_now = False
        if live_now:
            self.on_live()
            return
        if self._opening:
            return

        def _bg():
            self._opening = True
            try:
                stream = self._open()
                with self._lock:
                    self._stream = stream
                if self._cap_from is None:          # cancelled while opening
                    self._schedule_warm_close()
            except Exception as e:
                with self._lock:
                    self._cap_from = None
                if on_fail:
                    on_fail(e)
            finally:
                self._opening = False
        threading.Thread(target=_bg, daemon=True, name="mic-open").start()

    def stop(self):
        """End the capture. Returns a Capture at once (None if nothing was being captured)."""
        with self._lock:
            start, self._cap_from = self._cap_from, None
            self._live_cb_pending = False
            if start is None:
                return None
            if self._stream is None:          # released before a cold mic even opened: nothing recorded
                cap = Capture(self, 0, 0, self._rate, -1)
            else:
                end = self._n + int(0.12 * self._rate)      # + the tail of the last word
                self._holds.append(start)
                self._last_end = end
                cap = Capture(self, start, end, self._rate, self._gen)
        self._schedule_warm_close()
        return cap

    def _collect(self, cap):
        if cap.gen < 0:
            return np.zeros(0, np.float32)
        deadline = time.time() + 1.0
        while self._n < cap.end and self._gen == cap.gen and time.time() < deadline:
            time.sleep(0.01)
        with self._lock:
            if cap.start in self._holds:
                self._holds.remove(cap.start)
            if self._gen != cap.gen:
                return np.zeros(0, np.float32)
            parts = []
            for first, chunk in self._chunks:
                lo, hi = max(cap.start, first), min(cap.end, first + len(chunk))
                if hi > lo:
                    parts.append(chunk[lo - first:hi - first])
            if self._cap_from is None:
                self._trim()
        if not parts:
            return np.zeros(0, np.float32)
        audio = np.concatenate(parts).astype(np.float32)
        if cap.rate != SR:
            audio = resample(audio, cap.rate, SR)
        return audio

    def cancel(self):
        with self._lock:
            self._cap_from = None
            self._live_cb_pending = False
        self._schedule_warm_close()

    # ---- keep the mic open a little while after use, then close it (mic privacy icon goes away)
    def _cancel_warm_timer(self):
        t, self._warm_timer = self._warm_timer, None
        if t:
            t.cancel()

    def _schedule_warm_close(self):
        self._cancel_warm_timer()
        warm = float(self.cfg.get("mic_keep_warm_seconds", 60) or 0)
        if warm < 0:          # -1 = keep the microphone open all the time
            return
        t = threading.Timer(warm, self._close_if_idle)
        t.daemon = True
        self._warm_timer = t
        t.start()

    def _close_if_idle(self):
        if self._cap_from is None and not self._opening:
            self._close()
            if self._stream is not None:      # was busy: try again shortly
                self._schedule_warm_close()

    def _close(self, force=False):
        with self._lock:
            if self._holds and not force:              # a dictation is still being collected: close later
                s = None
            else:
                s, self._stream = self._stream, None
                self._chunks, self._n, self._last_end = [], 0, 0
                self._gen += 1
        if s is not None:
            try:
                s.stop()
                s.close()
            except Exception:
                log.exception("closing stream")

    def shutdown(self):
        self._cancel_warm_timer()
        self._close(force=True)


def resample(audio, src, dst):
    """Anti-aliased resampling (windowed-sinc low-pass, then interpolation)."""
    if src == dst or len(audio) == 0:
        return audio.astype(np.float32)
    cutoff = 0.45 * dst / src                      # normalised to src Nyquist=0.5
    n = np.arange(-64, 65)
    h = 2 * cutoff * np.sinc(2 * cutoff * n) * np.blackman(len(n))
    filtered = np.convolve(audio, h / h.sum(), mode="same")
    m = int(len(audio) * dst / src)
    return np.interp(np.linspace(0, len(audio) - 1, m), np.arange(len(audio)), filtered).astype(np.float32)


def list_microphones():
    out = []
    try:
        apis = sd.query_hostapis()
        for i, d in enumerate(sd.query_devices()):
            if d["max_input_channels"] > 0 and apis[d["hostapi"]]["name"] == "MME":
                out.append((i, d["name"]))
    except Exception:
        log.exception("listing microphones")
    return out


# ---------------------------------------------------------------- sounds

SOUND_DIR = os.path.join(DATA, "sounds")


def _tone_file(path, notes, vol=0.18):
    rate = 44100
    chunks = []
    for freq, dur in notes:
        n = int(rate * dur)
        t = np.arange(n) / rate
        env = np.minimum(1, t / 0.006) * np.exp(-t * 18)
        chunks.append(np.sin(2 * math.pi * freq * t) * env)
    sig = (np.concatenate(chunks) * vol * 32767).astype(np.int16)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(sig.tobytes())


class Sounds:
    def __init__(self, cfg):
        self.cfg = cfg
        os.makedirs(SOUND_DIR, exist_ok=True)
        specs = {
            "start": [(880, 0.06), (1320, 0.09)],
            "stop": [(1320, 0.06), (880, 0.09)],
            "cancel": [(520, 0.08), (390, 0.1)],
            "error": [(300, 0.15), (220, 0.18)],
        }
        self.paths = {}
        for name, notes in specs.items():
            p = os.path.join(SOUND_DIR, name + ".wav")
            if not os.path.exists(p):
                _tone_file(p, notes)
            self.paths[name] = p

    def play(self, name):
        if not self.cfg.get("sounds", True):
            return
        p = self.paths.get(name)
        if p:
            try:
                winsound.PlaySound(p, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
            except Exception:
                pass
