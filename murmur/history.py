"""Append-only local history of everything you dictated (data/history.jsonl)."""
import json
import os
import threading
import time

from .config import HISTORY_PATH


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
