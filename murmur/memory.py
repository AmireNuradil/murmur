"""Screen memory (Murmur Light): remembers the TEXT you saw, so you can search it later.

How it stays light and private:
- Event-driven: reads a window only when you switch to it / its title changes, and at most every
  `memory_active_seconds` while you keep working in it. Nothing while you are idle. No screenshots.
- Text comes from Windows UI Automation (what apps expose to screen readers); password fields are never
  read; private/incognito windows, password managers and excluded apps are skipped.
- Only new lines are stored (a page you scroll is not stored again and again).
- Local SQLite full-text index in data/memory, a folder encrypted by Windows for your account (EFS),
  deleted after `memory_days` days. Nothing is ever sent anywhere.
"""
import ctypes
import logging
import os
import re
import sqlite3
import threading
import time
from ctypes import wintypes

from . import winapi
from .config import DATA

log = logging.getLogger(__name__)
user32 = ctypes.windll.user32

DEFAULT_EXCLUDE_APPS = ["1password.exe", "keepass.exe", "keepassxc.exe", "bitwarden.exe", "dashlane.exe",
                        "lastpass.exe", "credentialuibroker.exe", "lockapp.exe", "logonui.exe", "consent.exe"]
BROWSERS = {"chrome.exe", "msedge.exe", "brave.exe", "opera.exe", "opera_gx.exe", "vivaldi.exe", "firefox.exe",
            "browser.exe", "arc.exe", "yandex.exe", "chromium.exe"}
PRIVATE_TITLE = re.compile(r"(?i)incognito|inprivate|private browsing|приватн|инкогнито|password|пароль|"
                           r"sign in|log ?in|войти|вход в|online banking|интернет-банк")


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def idle_seconds():
    li = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
    if not user32.GetLastInputInfo(ctypes.byref(li)):
        return 0.0
    return (ctypes.windll.kernel32.GetTickCount() - li.dwTime) / 1000.0


class ScreenMemory:
    def __init__(self, cfg):
        self.cfg = cfg
        self.dir = os.path.join(DATA, "memory")
        self.path = os.path.join(self.dir, "memory.db")
        self.paused_until = 0.0
        self._uia = None
        self._seen = {}                   # (app, title) -> set of line hashes already stored (bounded)
        self._last = {}                   # (app, title) -> time of last capture
        self._lock = threading.Lock()
        self._db = None
        self.captures = 0
        self._slow = {}                   # app -> seconds its accessibility text took (slow apps get read less)
        self._stop = threading.Event()

    # ---------------------------------------------------------------- storage
    def _open(self):
        if self._db:
            return self._db
        os.makedirs(self.dir, exist_ok=True)
        try:   # Windows EFS: the folder (and files created in it) readable only by this Windows account
            ctypes.windll.advapi32.EncryptFileW(self.dir)
        except Exception:
            pass
        db = sqlite3.connect(self.path, check_same_thread=False)
        db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS snaps(id INTEGER PRIMARY KEY, ts REAL, app TEXT, title TEXT, text TEXT);
            CREATE INDEX IF NOT EXISTS snaps_ts ON snaps(ts);
            CREATE VIRTUAL TABLE IF NOT EXISTS snaps_fts USING fts5(app, title, text, content='snaps',
                content_rowid='id', tokenize='unicode61 remove_diacritics 2');
            CREATE TRIGGER IF NOT EXISTS snaps_ai AFTER INSERT ON snaps BEGIN
                INSERT INTO snaps_fts(rowid, app, title, text) VALUES (new.id, new.app, new.title, new.text); END;
            CREATE TRIGGER IF NOT EXISTS snaps_ad AFTER DELETE ON snaps BEGIN
                INSERT INTO snaps_fts(snaps_fts, rowid, app, title, text)
                VALUES ('delete', old.id, old.app, old.title, old.text); END;
        """)
        self._db = db
        return db

    def _store(self, app, title, text):
        with self._lock:
            db = self._open()
            db.execute("INSERT INTO snaps(ts, app, title, text) VALUES (?,?,?,?)", (time.time(), app, title, text))
            db.commit()

    def prune(self):
        days = float(self.cfg.get("memory_days", 14))
        with self._lock:
            db = self._open()
            n = db.execute("DELETE FROM snaps WHERE ts < ?", (time.time() - days * 86400,)).rowcount
            db.commit()
        if n:
            log.info("Screen memory: deleted %d entries older than %g days", n, days)

    def forget_all(self):
        with self._lock:
            if self._db:
                self._db.close()
                self._db = None
            for f in os.listdir(self.dir) if os.path.isdir(self.dir) else []:
                if f.startswith("memory.db"):
                    os.remove(os.path.join(self.dir, f))
        self._seen.clear()
        log.info("Screen memory: everything deleted")

    def stats(self):
        with self._lock:
            db = self._open()
            n, first = db.execute("SELECT count(*), min(ts) FROM snaps").fetchone()
        size = sum(os.path.getsize(os.path.join(self.dir, f)) for f in os.listdir(self.dir)) if os.path.isdir(self.dir) else 0
        return {"entries": n, "since": first, "mb": round(size / 1e6, 1)}

    def search(self, query, limit=50):
        """Full-text search. Words are matched as prefixes: 'kub err' finds 'Kubernetes ... KeyError'."""
        words = re.findall(r"\w+", query)
        if not words:
            return []
        q = " ".join(f'"{w}"*' for w in words)
        with self._lock:
            db = self._open()
            rows = db.execute(
                "SELECT s.ts, s.app, s.title, snippet(snaps_fts, 2, '[', ']', ' … ', 24) "
                "FROM snaps_fts JOIN snaps s ON s.id = snaps_fts.rowid WHERE snaps_fts MATCH ? "
                "ORDER BY bm25(snaps_fts) LIMIT ?", (q, limit)).fetchall()
        return [{"ts": r[0], "app": r[1], "title": r[2], "snippet": r[3]} for r in rows]

    def search_any(self, words, since=0.0, until=None, limit=12):
        """Entries matching ANY of the words (prefix match), best first, inside a time window."""
        words = [w for w in words if w]
        if not words:
            return []
        q = " OR ".join(f'"{w}"*' for w in words)
        with self._lock:
            db = self._open()
            rows = db.execute(
                "SELECT s.ts, s.app, s.title, snippet(snaps_fts, 2, '', '', ' … ', 60) "
                "FROM snaps_fts JOIN snaps s ON s.id = snaps_fts.rowid WHERE snaps_fts MATCH ? "
                "AND s.ts >= ? AND s.ts <= ? ORDER BY bm25(snaps_fts) LIMIT ?",
                (q, since, until or time.time() + 60, limit)).fetchall()
        return [{"ts": r[0], "app": r[1], "title": r[2], "snippet": r[3]} for r in rows]

    def find_links(self, words, since=0.0, until=None, limit=5):
        """Pages you saw that match the words (title or text), newest best first: {ts, app, title, url}."""
        words = [w for w in words if w]
        if not words:
            return []
        q = " OR ".join(f'"{w}"*' for w in words)
        with self._lock:
            db = self._open()
            rows = db.execute(
                "SELECT s.ts, s.app, s.title, substr(s.text, 1, 600) FROM snaps_fts JOIN snaps s ON s.id = snaps_fts.rowid "
                "WHERE snaps_fts MATCH ? AND s.text LIKE 'URL: %' AND s.ts >= ? AND s.ts <= ? "
                "ORDER BY bm25(snaps_fts, 0.0, 3.0, 1.0) LIMIT ?",
                (q, since, until or time.time() + 60, limit)).fetchall()
        out = []
        for ts, app, title, text in rows:
            m = re.match(r"URL: (\S+)", text)
            if m and m.group(1).startswith(("http://", "https://")):
                out.append({"ts": ts, "app": app, "title": title, "url": m.group(1)})
        return out

    def timeline(self, since=0.0, until=None, limit=40):
        """What you had open, oldest first: one line per window visit (time, app, title)."""
        with self._lock:
            db = self._open()
            rows = db.execute("SELECT ts, app, title FROM snaps WHERE ts >= ? AND ts <= ? ORDER BY ts DESC LIMIT ?",
                              (since, until or time.time() + 60, limit * 3)).fetchall()
        out, last = [], None
        for ts, app, title in reversed(rows):
            if (app, title) != last:
                out.append({"ts": ts, "app": app, "title": title})
                last = (app, title)
        return out[-limit:]

    def recent(self, minutes=60, limit=200):
        with self._lock:
            db = self._open()
            rows = db.execute("SELECT ts, app, title, text FROM snaps WHERE ts > ? ORDER BY ts DESC LIMIT ?",
                              (time.time() - minutes * 60, limit)).fetchall()
        return [{"ts": r[0], "app": r[1], "title": r[2], "text": r[3]} for r in rows]

    # ---------------------------------------------------------------- capture
    @property
    def enabled(self):
        return bool(self.cfg.get("screen_memory", False)) and time.time() >= self.paused_until

    def pause(self, minutes):
        self.paused_until = time.time() + minutes * 60 if minutes else 0.0
        log.info("Screen memory: %s", f"paused for {minutes} min" if minutes else "resumed")

    def _excluded(self, app, title):
        apps = set(a.lower() for a in (self.cfg.get("memory_exclude_apps") or DEFAULT_EXCLUDE_APPS))
        apps |= {"pythonw.exe", "python.exe"} if not self.cfg.get("memory_include_python") else set()
        if app in apps or not title:
            return True
        if PRIVATE_TITLE.search(title):
            return True
        words = self.cfg.get("memory_exclude_titles") or []
        return any(w.lower() in title.lower() for w in words if w)

    def _capture(self, hwnd, app, title):
        if self._uia is None:
            self._uia = winapi._UIA()          # own UI Automation thread: never delays dictation
        ocr_on = self.cfg.get("read_hidden_text", False)
        if ocr_on and self._slow.get(app, 0) > 0.8 and app not in BROWSERS:
            got = {}                                       # slow app: its pixels are cheaper than asking it
        else:
            t = time.time()
            got = self._uia.window_text(hwnd, browser=app in BROWSERS, timeout=2.0) or {}
            self._slow[app] = time.time() - t
        if PRIVATE_TITLE.search(got.get("name", "")):     # incognito/InPrivate shows in the accessible name
            return
        text = got.get("text", "")
        if len(text.strip()) < 40 and self.cfg.get("read_hidden_text", False):
            from .ocr import read_hidden                      # apps that hide their text: read the pixels
            text = read_hidden(hwnd, app)
        if got.get("url"):
            text = "URL: " + got["url"] + "\n" + text
        lines, new = [], []
        key = (app, title)
        seen = self._seen.setdefault(key, set())
        for line in (title + "\n" + text).splitlines():
            line = re.sub(r"\s+", " ", line).strip()
            if len(line) < 3:
                continue
            h = hash(line)
            lines.append(line)
            if h not in seen:
                seen.add(h)
                new.append(line)
        if len(seen) > 5000:                   # bounded: forget the oldest window's line set
            seen.clear()
            seen.update(hash(x) for x in lines)
        body = "\n".join(new)
        if len(body) < 40 or len(new) < 2:
            return
        self._store(app, title, body[:20000])
        self.captures += 1

    def _loop(self):
        last_key, changed_at, last_prune = None, 0.0, 0.0
        while not self._stop.wait(1.0):
            try:
                if not self.enabled:
                    continue
                now = time.time()
                if now - last_prune > 6 * 3600:
                    self.prune()
                    last_prune = now
                fg = winapi.foreground()
                hwnd, app, title = fg.get("hwnd"), fg.get("app", ""), fg.get("title", "")
                if not hwnd or self._excluded(app, title):
                    last_key = None
                    continue
                key = (app, title)
                if key != last_key:                # switched window / page: capture once it settles
                    last_key, changed_at = key, now
                    continue
                settled = now - changed_at >= 1.5
                every = float(self.cfg.get("memory_active_seconds", 45))
                if self._slow.get(app, 0) > 0.8 and not self.cfg.get("read_hidden_text", False):
                    every = max(every, 180)                # an app that answers slowly is asked less often
                due = now - self._last.get(key, 0) >= every
                if settled and due and idle_seconds() < 30:
                    self._last[key] = now
                    self._capture(hwnd, app, title)
            except Exception as e:
                log.debug("screen memory: %s", e)

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="screen-memory").start()

    def stop(self):
        self._stop.set()
