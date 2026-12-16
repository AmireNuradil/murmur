"""Screenpipe as Murmur's memory: the Memory slot's second choice.

Screenpipe (https://screenpi.pe) records your screen and audio on your own PC and serves it on a local API
(http://localhost:3030 by default). If you already run it, Murmur can read from it instead of recording a
second copy: Ask Murmur, the agent, "open that page I saw" and the Timeline then search Screenpipe, and
Murmur's own screen recording pauses (nothing is captured twice).

This class answers the same calls as memory.ScreenMemory, in the same shapes, so callers don't care which
one they have. Only reading: Murmur never changes or deletes anything in Screenpipe.
"""
import datetime
import logging
import re
import threading
import time

import requests

log = logging.getLogger(__name__)

DEFAULT_URL = "http://localhost:3030"
HEADERS = {"X-Screenpipe-Client": "api", "X-Screenpipe-Agent": "murmur"}   # fixed values, as its docs ask
PAGE = 20                                                                    # Screenpipe's largest page


def _iso(ts):
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts(s):
    try:
        return datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _item(row):
    """One Screenpipe result -> Murmur's {ts, app, title, text, frame_id, url, kind}."""
    kind, c = row.get("type", ""), row.get("content") or {}
    if kind == "Audio":
        speaker = (c.get("speaker") or {}).get("name") or ""
        return {"ts": _ts(c.get("timestamp")), "app": "Audio", "kind": "audio", "frame_id": None, "url": "",
                "title": "🔊 " + (speaker or c.get("device_name") or "heard"), "text": c.get("transcription") or ""}
    return {"ts": _ts(c.get("timestamp")), "app": c.get("app_name") or "", "title": c.get("window_name") or "",
            "text": c.get("text") or "", "frame_id": c.get("frame_id"), "url": c.get("browser_url") or "",
            "kind": "screen"}


def _snippet(text, words, width=360):
    low = text.lower()
    hits = [low.find(w.lower()) for w in words if w and low.find(w.lower()) >= 0]
    start = max(0, min(hits) - width // 3) if hits else 0
    return ("… " if start else "") + re.sub(r"\s+", " ", text[start:start + width]).strip()


class ScreenpipeMemory:
    def __init__(self, url=DEFAULT_URL, key=""):
        self.url = (url or DEFAULT_URL).rstrip("/")
        if "://" not in self.url:
            self.url = "http://" + self.url
        self.key = key or ""
        self.paused_until = 0.0
        self._days = (0.0, [])
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ talking to it
    def _get(self, path, timeout=15, **params):
        h = dict(HEADERS)
        if self.key:
            h["Authorization"] = "Bearer " + self.key
        r = requests.get(self.url + path, params={k: v for k, v in params.items() if v not in (None, "")},
                         headers=h, timeout=timeout)
        r.raise_for_status()
        return r

    def query(self, q="", since=None, until=None, content_type="all", limit=PAGE, app=None):
        """Up to `limit` results, newest first, paging 20 at a time."""
        out, offset = [], 0
        start = since if since else time.time() - 30 * 86400
        while len(out) < limit:
            data = self._get("/search", q=q, content_type=content_type, limit=min(PAGE, limit - len(out)),
                             offset=offset, start_time=_iso(start), end_time=_iso(until) if until else None,
                             app_name=app).json().get("data") or []
            out += [_item(d) for d in data]
            if len(data) < PAGE:
                break
            offset += PAGE
        return out

    def health(self):
        """{ok, error} for the app's Test button: reachable, and the key works."""
        try:
            self._get("/health", timeout=4)
        except Exception:
            return {"ok": False, "error": f"Screenpipe isn't answering at {self.url}. Is it running?"}
        try:
            self.query(since=time.time() - 3600, limit=1)
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code in (401, 403):
                return {"ok": False, "error": "Screenpipe wants its key. Run `screenpipe auth token` and paste it here."}
            return {"ok": False, "error": f"Screenpipe answered with an error: {e}"[:200]}
        except Exception as e:
            return {"ok": False, "error": f"Screenpipe didn't answer a search: {type(e).__name__}"}
        return {"ok": True}

    # ------------------------------------------------------------------ the calls Murmur makes
    @property
    def enabled(self):
        return True

    def search(self, query, limit=50):
        words = re.findall(r"\w+", query)
        if not words:
            return []
        return [{"ts": i["ts"], "app": i["app"], "title": i["title"], "snippet": _snippet(i["text"], words)}
                for i in self.query(q=query, limit=limit)]

    def search_any(self, words, since=0.0, until=None, limit=12):
        words = [w for w in words if w][:5]
        seen, out = set(), []
        for w in words:                                  # one search per word: matches ANY of them
            for i in self.query(q=w, since=since or None, until=until, limit=limit):
                key = (round(i["ts"]), i["app"], i["title"])
                if key not in seen:
                    seen.add(key)
                    out.append({"ts": i["ts"], "app": i["app"], "title": i["title"], "snippet": _snippet(i["text"], words, 600)})
        return sorted(out, key=lambda h: -h["ts"])[:limit]

    def recent(self, minutes=60, limit=200):
        items = self.query(since=time.time() - minutes * 60, limit=min(limit, 200))
        return [{"ts": i["ts"], "app": i["app"], "title": i["title"],
                 "text": (f"URL: {i['url']}\n" if i["url"] else "") + i["text"]} for i in items]

    def timeline(self, since=0.0, until=None, limit=40):
        items = sorted(self.query(since=since or None, until=until, content_type="ocr", limit=200), key=lambda i: i["ts"])
        out, last = [], None
        for i in items:
            if (i["app"], i["title"]) != last:
                out.append({"ts": i["ts"], "app": i["app"], "title": i["title"]})
                last = (i["app"], i["title"])
        return out[-limit:]

    def find_links(self, words, since=0.0, until=None, limit=5):
        out, seen = [], set()
        for w in [w for w in words if w][:5]:
            for i in self.query(q=w, since=since or None, until=until, content_type="ocr", limit=20):
                url = i["url"] or (re.search(r"https?://\S+", i["text"]) or [None])[0]
                if url and url not in seen:
                    seen.add(url)
                    out.append({"ts": i["ts"], "app": i["app"], "title": i["title"], "url": url})
        return sorted(out, key=lambda h: -h["ts"])[:limit]

    def stats(self):
        return {"entries": 0, "since": None, "mb": 0, "frames": 0, "source": "screenpipe"}

    def days_with_data(self, back=30):
        """Days that have anything, newest first (one tiny search per day, remembered for 5 minutes)."""
        if time.time() - self._days[0] < 300:
            return self._days[1]
        days, today = [], datetime.date.today()
        for n in range(back):
            d = today - datetime.timedelta(days=n)
            start = time.mktime(d.timetuple())
            try:
                if self.query(since=start, until=start + 86400, limit=1):
                    days.append(d.isoformat())
            except Exception:
                break
        self._days = (time.time(), days)
        return days

    # ------------------------------------------------------------------ Timeline
    def frames(self, since, until, limit=5000):
        """Screenshots in a period, sampled up to 20 per hour (Screenpipe keeps far more)."""
        out, t = [], since
        while t < until and len(out) < limit:
            for i in self.query(since=t, until=min(until, t + 3600), content_type="ocr", limit=PAGE):
                if i["frame_id"] is not None:
                    out.append({"id": i["frame_id"], "ts": i["ts"], "app": i["app"], "title": i["title"]})
            t += 3600
        seen = set()
        return sorted((f for f in out if not (f["id"] in seen or seen.add(f["id"]))), key=lambda f: f["ts"])

    def entries(self, start, end):
        """What was heard (Screenpipe's audio), as Timeline text entries."""
        return [{"id": -k - 1, "ts": i["ts"], "app": i["app"], "title": i["title"], "text": i["text"]}
                for k, i in enumerate(self.query(since=start, until=end, content_type="audio", limit=100))]

    def frame_image(self, frame_id):
        r = self._get(f"/frames/{int(frame_id)}", timeout=20)
        return r.content, r.headers.get("Content-Type", "image/png")

    def frame_text(self, frame_id):
        try:
            data = self._get(f"/frames/{int(frame_id)}/context", timeout=10).json()
            return data.get("text") or "\n".join(str(n.get("text", "")) for n in data.get("nodes") or [] if n.get("text"))
        except Exception:
            return ""


_cache = {}


def reader(cfg, builtin):
    """The memory Murmur reads from now: Screenpipe if chosen, Murmur's own if it is on, else None."""
    s = cfg.get("memory_source") or {}
    if s.get("kind") == "screenpipe":
        key = (s.get("url") or DEFAULT_URL, s.get("key") or "")
        if key not in _cache:
            _cache.clear()
            _cache[key] = ScreenpipeMemory(*key)
        return _cache[key]
    return builtin if cfg.get("screen_memory") else None


def chosen(cfg):
    return (cfg.get("memory_source") or {}).get("kind") == "screenpipe"
