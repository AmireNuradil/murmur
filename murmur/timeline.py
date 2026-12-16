"""Timeline helpers: what a day in screen memory holds, and a calm colour and a readable name per app.
The Timeline itself is a page in the app window (murmur/ui); these are used by its API (api.py)."""
import colorsys
import hashlib
import time


def app_color(app):
    """A stable, calm colour per app."""
    h = int(hashlib.md5((app or "?").encode()).hexdigest()[:6], 16) / 0xFFFFFF
    r, g, b = colorsys.hls_to_rgb(h, 0.58, 0.45)
    return "#%02x%02x%02x" % (int(r * 255), int(g * 255), int(b * 255))


def nice_app(app):
    a = (app or "").lower().replace(".exe", "").replace(".root", "")
    return {"chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox", "whatsapp": "WhatsApp", "telegram": "Telegram",
            "code": "VS Code", "explorer": "Explorer", "winword": "Word", "excel": "Excel", "powerpnt": "PowerPoint",
            "claude": "Claude", "discord": "Discord", "steam": "Steam", "windowsterminal": "Terminal"}.get(a, a.capitalize())


def day_items(memory, day):
    """Everything stored on a day (datetime.date), oldest first. Screenshots, plus text entries that have no
    screenshot near them (Light edition, or apps read without one)."""
    start = time.mktime(day.timetuple())
    end = start + 86400
    frames = memory.frames(start, end)
    items = [dict(f, kind="frame") for f in frames]
    fts = [f["ts"] for f in frames]
    import bisect
    for e in memory.entries(start, end):
        i = bisect.bisect_left(fts, e["ts"])
        near = any(0 <= j < len(fts) and abs(fts[j] - e["ts"]) < 60 for j in (i - 1, i))   # a screenshot shows it
        if not near or (e["title"] or "").startswith("🔊"):     # what was heard always gets its own entry
            items.append(dict(e, kind="text"))
    items.sort(key=lambda x: x["ts"])
    return items
