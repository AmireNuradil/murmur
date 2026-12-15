"""Append-only local history of everything you dictated (data/history.jsonl)."""
import json
import os
import threading
import time

from .config import HISTORY_PATH


AUDIO_DIR = os.path.join(os.path.dirname(HISTORY_PATH), "audio")


def save_audio(audio, ts, rate=16000):
    """Keep a dictation's recording (16 kHz mono WAV, ~32 KB per second) for the review screen.
    Returns the file name, or '' if it could not be saved."""
    import wave
    import numpy as np
    try:
        os.makedirs(AUDIO_DIR, exist_ok=True)
        name = time.strftime("%Y%m%d-%H%M%S", time.localtime(ts)) + f"-{int(ts * 1000) % 1000:03d}.wav"
        pcm = (np.clip(np.asarray(audio, dtype=np.float32), -1, 1) * 32767).astype("<i2")
        with wave.open(os.path.join(AUDIO_DIR, name), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(pcm.tobytes())
        return name
    except Exception:
        return ""


def audio_path(name):
    p = os.path.join(AUDIO_DIR, name or "")
    return p if name and os.path.isfile(p) else ""


def prune_audio(days, max_mb):
    """Delete recordings older than `days`, then the oldest ones until the folder is under `max_mb`."""
    if not os.path.isdir(AUDIO_DIR):
        return
    files = sorted((os.path.getmtime(p), os.path.getsize(p), p)
                   for p in (os.path.join(AUDIO_DIR, f) for f in os.listdir(AUDIO_DIR)) if p.endswith(".wav"))
    cutoff, total = time.time() - days * 86400, sum(f[1] for f in files)
    for mtime, size, p in files:
        if mtime < cutoff or total > max_mb * 1e6:
            try:
                os.remove(p)
                total -= size
            except OSError:
                pass


class History:
    def __init__(self, cfg):
        self.cfg = cfg
        self._lock = threading.Lock()

    def add(self, **entry):
        if not self.cfg.get("keep_history", True):
            return
        entry.setdefault("ts", time.time())
        with self._lock, open(HISTORY_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def all(self):
        if not os.path.exists(HISTORY_PATH):
            return []
        out = []
        with self._lock, open(HISTORY_PATH, "r", encoding="utf-8") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except Exception:
                    pass
        return out

    def rewrite(self, entries):
        keep = {e.get("audio") for e in entries}
        if os.path.isdir(AUDIO_DIR):                 # deleted history -> its recordings go too
            for f in os.listdir(AUDIO_DIR):
                if f.endswith(".wav") and f not in keep:
                    try:
                        os.remove(os.path.join(AUDIO_DIR, f))
                    except OSError:
                        pass
        with self._lock:
            tmp = HISTORY_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                for e in entries:
                    f.write(json.dumps(e, ensure_ascii=False) + "\n")
            os.replace(tmp, HISTORY_PATH)

    def stats(self):
        items = [e for e in self.all() if e.get("mode") != "command"]
        words = sum(e.get("words", 0) for e in items)
        secs = sum(e.get("duration", 0) for e in items)
        typing_minutes = words / 40.0           # average typing speed ~40 wpm
        speaking_minutes = secs / 60.0
        return {
            "sessions": len(items),
            "words": words,
            "wpm": round(words / speaking_minutes) if speaking_minutes > 0.05 else 0,
            "saved_minutes": max(0, round(typing_minutes - speaking_minutes)),
        }
