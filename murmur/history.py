"""Local history of what you dictated (data/history.jsonl) and the recordings (data/audio).

Privacy: both are encrypted with Windows EFS (readable only by your Windows account, like screen memory).
The text of a dictation is deleted after `history_days` (7 by default); only its numbers stay (when, how
long, how many words, which app), for your stats. Recordings are deleted after `audio_keep_days`.
"""
import json
import os
import threading
import time

from .config import HISTORY_PATH


AUDIO_DIR = os.path.join(os.path.dirname(HISTORY_PATH), "audio")
TEXT_KEYS = ("text", "raw")              # what a dictation said; everything else is numbers and app names


def protect(path):
    """Encrypt a file or folder with Windows EFS (only this Windows account can read it; new files in an
    encrypted folder are encrypted too). Best effort: Windows Home has no EFS. True if it is encrypted."""
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.GetFileAttributesW.restype = ctypes.c_uint32
        attrs = k32.GetFileAttributesW(path)
        if attrs != 0xFFFFFFFF and attrs & 0x4000:          # FILE_ATTRIBUTE_ENCRYPTED
            return True
        return bool(ctypes.windll.advapi32.EncryptFileW(path))
    except Exception:
        return False


def save_audio(audio, ts, rate=16000):
    """Keep a dictation's recording (16 kHz mono WAV, ~32 KB per second) for the review screen.
    Returns the file name, or '' if it could not be saved."""
    import wave
    import numpy as np
    try:
        os.makedirs(AUDIO_DIR, exist_ok=True)
        protect(AUDIO_DIR)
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
        with self._lock:
            new = not os.path.exists(HISTORY_PATH)
            with open(HISTORY_PATH, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            if new:
                protect(HISTORY_PATH)

    def protect_all(self):
        """Encrypt the history and every recording (done at start; new ones are encrypted as they're made)."""
        with self._lock:
            ok = protect(HISTORY_PATH) if os.path.exists(HISTORY_PATH) else True
        if os.path.isdir(AUDIO_DIR):
            ok = protect(AUDIO_DIR) and ok
            for f in os.listdir(AUDIO_DIR):
                ok = protect(os.path.join(AUDIO_DIR, f)) and ok
        return ok

    def forget_old_text(self, days):
        """Delete what old dictations said; keep their numbers for stats. Returns how many were cleared."""
        if not days or days <= 0:
            return 0
        cutoff = time.time() - float(days) * 86400
        items, n = self.all(), 0
        for e in items:
            if e.get("ts", 0) < cutoff and any(e.get(k) for k in TEXT_KEYS):
                for k in TEXT_KEYS:
                    e.pop(k, None)
                e["text_deleted"] = True
                n += 1
        if n:
            self.rewrite(items)
        return n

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
            open(tmp, "w").close()
            protect(tmp)                          # encrypted before any text goes in
            with open(tmp, "w", encoding="utf-8") as f:
                for e in entries:
                    f.write(json.dumps(e, ensure_ascii=False) + "\n")
            os.replace(tmp, HISTORY_PATH)
            protect(HISTORY_PATH)                 # the replaced file is a new file: encrypt it again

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


_COMMON_CAPS = set("""I I'm I'll I've I'd OK Okay Hi Hello Hey Yes No So And But The This That It We You They He She My
Monday Tuesday Wednesday Thursday Friday Saturday Sunday January February March April May June July August September
October November December English Russian Google YouTube Chrome Windows Murmur AI Mr Mrs Ms Dr""".split())


def suggest_terms(entries, dictionary=(), replacements=None, min_count=3, limit=12):
    """Names and terms you dictate often that aren't in your dictionary yet (to suggest; never added by itself).
    A word counts when it is a name or term (capitalised mid-sentence somewhere, or like OllamaClient / CS2),
    appears in at least `min_count` different dictations, and you never wrote it all-lowercase."""
    import collections
    import re as _re
    known = {w.lower() for w in dictionary or []} | {v.lower() for v in (replacements or {}).values()}
    count, proper, lower = collections.Counter(), set(), set()
    for e in entries:
        words = set()
        for sent in _re.split(r"(?<=[.!?\n])\s+", e.get("text") or ""):
            for i, w in enumerate(_re.findall(r"[\w'+#-]+", sent)):
                w = w.strip("'-")
                if not w or w in _COMMON_CAPS:
                    continue
                if w.islower():
                    lower.add(w)
                    continue
                special = bool(_re.search(r"\d", w) and _re.search(r"[^\W\d_]", w) or _re.search(r"[a-zа-яё][A-ZА-ЯЁ]", w))
                if special or i > 0:
                    proper.add(w)
                words.add(w)
        count.update(words)
    out = []
    for w, n in count.most_common():
        if n < min_count or w not in proper or w.lower() in known or w.lower() in lower:
            continue
        if len(w) < 3 and not _re.search(r"\d", w):
            continue
        if w.isupper() and not _re.search(r"\d", w) and len(w) <= 3:      # "OK", "AI", "PDF": leave alone
            continue
        out.append(w)
    return out[:limit]
