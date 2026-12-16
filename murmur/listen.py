"""Audio memory (Full, its own switch, off by default): remembers what was SAID in what plays on this PC
(videos, online lessons, calls), as text in screen memory. "Murmur, what did the teacher say about the test?"

- Records the PC's sound output (WASAPI loopback of the default speakers/headphones), never the microphone.
- Cuts at pauses (max 30 s), keeps only parts with sound, transcribes them with the speech model that is
  already loaded for dictation, in the background: never while you dictate, never by loading the model, and
  not while your own AI models are on the GPU (chunks wait, the oldest are dropped past ~20 minutes).
- Only the text is stored (with the app and window it played in). The audio itself is never saved.
- Skipped while screen memory is paused, while the window in front is private/excluded, or when idle 10+ min.
"""
import collections
import logging
import threading
import time

import numpy as np

from . import winapi

log = logging.getLogger(__name__)
SR = 16000


class Chunker:
    """Joins sound into chunks that end at a pause (or at 30 s); drops chunks with under 3 s of sound."""
    def __init__(self, cfg, block=0.5, max_chunk=30.0, end_silence=1.5, min_sound=3.0):
        self.cfg, self.block = cfg, block
        self.max_chunk, self.end_silence, self.min_sound = max_chunk, end_silence, min_sound
        self.parts, self.sound, self.quiet, self.started, self.where = [], 0.0, 0.0, 0.0, None

    def feed(self, block, where=lambda: ("", "")):
        """Returns (start time, (app, title), audio) when a chunk is complete, else None."""
        loud = float(np.sqrt(np.mean(block ** 2))) > float(self.cfg.get("audio_memory_threshold", 0.004))
        if loud:
            if not self.parts:
                self.started, self.where = time.time(), where()
            self.sound += self.block
            self.quiet = 0.0
        elif self.parts:
            self.quiet += self.block
        if self.parts or loud:
            self.parts.append(block.astype(np.float32))
        out = None
        if self.parts and (self.quiet >= self.end_silence or len(self.parts) * self.block >= self.max_chunk):
            if self.sound >= self.min_sound and self.where is not None:
                out = (self.started, self.where, np.concatenate(self.parts))
            self.parts, self.sound, self.quiet = [], 0.0, 0.0
        return out


class AudioMemory:
    BLOCK = 0.5           # seconds per read
    MAX_CHUNK = 30.0
    END_SILENCE = 1.5
    MIN_SOUND = 3.0

    def __init__(self, cfg, memory, stt, busy=lambda: False, gpu_taken=lambda: False, quiet=lambda: False):
        self.cfg, self.memory, self.stt = cfg, memory, stt
        self.busy, self.gpu_taken, self.quiet = busy, gpu_taken, quiet    # quiet: Murmur itself is speaking
        self._queue = collections.deque(maxlen=40)
        self._stop = threading.Event()
        self.chunks = self.stored = 0

    @property
    def enabled(self):
        return bool(self.cfg.get("audio_memory", False)) and self.memory.enabled

    def start(self):
        threading.Thread(target=self._capture_loop, daemon=True, name="audio-memory").start()
        threading.Thread(target=self._transcribe_loop, daemon=True, name="audio-memory-stt").start()

    def stop(self):
        self._stop.set()

    # ------------------------------------------------------------------ capture
    def _capture_loop(self):
        while not self._stop.is_set():
            if not self.enabled:
                self._stop.wait(2.0)
                continue
            try:
                self._record()
            except Exception as e:
                log.warning("audio memory: %s", e)
                self._stop.wait(10.0)

    def _record(self):
        import soundcard as sc
        spk = sc.default_speaker()
        mic = sc.get_microphone(id=str(spk.name), include_loopback=True)
        n = int(SR * self.BLOCK)
        log.info("Audio memory: listening to what plays on this PC")
        cut = Chunker(self.cfg, self.BLOCK)
        with mic.recorder(samplerate=SR, channels=1, blocksize=n) as rec:
            while not self._stop.is_set() and self.enabled:
                if str(sc.default_speaker().name) != str(spk.name):
                    return                                     # output device changed: reopen on the new one
                block = rec.record(numframes=n)
                if self.quiet():                               # Murmur's own voice reply: not remembered
                    block = block * 0
                got = cut.feed(block[:, 0] if block.ndim > 1 else block, self._where)
                if got:
                    self._queue.append(got)
                    self.chunks += 1

    def _where(self):
        """(app, title) of the window in front when the sound started, or None if it must not be stored."""
        from .memory import idle_seconds
        fg = winapi.foreground()
        app, title = fg.get("app", ""), fg.get("title", "")
        if idle_seconds() > 600 or self.memory._excluded(app, title or "audio"):
            return None
        return app, title or app

    # ------------------------------------------------------------------ transcription
    def _transcribe_loop(self):
        last = {}                                   # (app, title) -> last text, to join a talk into one entry
        while not self._stop.wait(1.0):
            if not self._queue or self.busy() or self.gpu_taken():
                continue
            started, (app, title), audio = self._queue[0]
            try:
                text = self.stt.transcribe_background(audio)
            except Exception as e:
                log.debug("audio memory stt: %s", e)
                text = ""
            if text is None:                        # speech model resting: wait for the next dictation to load it
                if len(self._queue) == self._queue.maxlen:
                    self._queue.popleft()
                continue
            self._queue.popleft()
            text = (text or "").strip()
            if len(text) < 12:
                continue
            self.memory._store(app, "🔊 " + title, text, started)
            self.stored += 1
            last[(app, title)] = text
