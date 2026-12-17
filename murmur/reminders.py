"""Voice reminders and timers (Ask mode):

  "Murmur, remind me in 10 minutes to call mom"        "Мурмур, напомни через 20 минут выключить духовку"
  "Murmur, remind me at 18:30 to study physics"        "Мурмур, напомни в 7 вечера позвонить Борису"
  "Murmur, remind me tomorrow at 8 to take the charger" "Мурмур, поставь таймер на 5 минут"
  "Murmur, set a timer for 5 minutes"

When due, a card shows the reminder and stays until closed (no sound). Saved in data/agent/reminders.json,
so they survive a restart; ones that came due while Murmur was off are shown at the next start.
"""
import datetime
import json
import logging
import os
import re
import threading
import time

from .config import DATA

log = logging.getLogger(__name__)
PATH = os.path.join(DATA, "agent", "reminders.json")

NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
       "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40,
       "forty-five": 45, "fifty": 50, "sixty": 60, "ninety": 90, "couple of": 2, "few": 3,
       "одну": 1, "один": 1, "одна": 1, "две": 2, "два": 2, "три": 3, "четыре": 4, "пять": 5, "шесть": 6, "семь": 7,
       "восемь": 8, "девять": 9, "десять": 10, "пятнадцать": 15, "двадцать": 20, "тридцать": 30, "сорок": 40,
       "пятьдесят": 50, "пару": 2, "несколько": 3}
UNIT = [(r"sec|second|секунд", 1), (r"min|minute|минут", 60), (r"hour|hr|час", 3600), (r"day|дн|день|дня|дней", 86400)]
_N = r"(\d+(?:[.,]\d+)?|" + "|".join(sorted(map(re.escape, NUM), key=len, reverse=True)) + r")"

TRIGGER = re.compile(r"^(?:please\s+|can you\s+|could you\s+)?(?:remind me|set (?:a |an )?(?:reminder|timer|alarm)|"
                     r"timer|напомни(?: мне)?|поставь (?:таймер|напоминание|будильник)|таймер|разбуди меня)\b", re.I)


def _num(s):
    s = s.lower().replace(",", ".")
    return float(s) if re.match(r"^\d", s) else float(NUM.get(s, 0))


def _unit(s):
    for rx, sec in UNIT:
        if re.match(rx, s.lower()):
            return sec
    return 0


def parse(text, now=None):
    """(due datetime, what to say, is_timer) or None if the request has no time in it."""
    now = now or datetime.datetime.now()
    t = text.strip().rstrip(".!?")
    if not TRIGGER.match(t):
        return None
    is_timer = bool(re.search(r"(?i)timer|таймер", t))
    due, span = None, None
    # relative: "in 10 minutes", "for 5 min", "через 20 минут", "на 5 минут", "in half an hour", "через полчаса"
    m = re.search(r"(?i)\b(?:in|for|after|через|на)\s+(?:an?\s+)?(half an hour|полчаса|полтора часа|an hour and a half)\b", t)
    if m:
        sec = 1800 if m.group(1).lower() in ("half an hour", "полчаса") else 5400
        due, span = now + datetime.timedelta(seconds=sec), m.span()
    if due is None:
        m = re.search(r"(?i)\b(?:in|for|after|через|на)\s+" + _N + r"\s*([a-zа-я]+)", t)
        if not m:
            m = re.search(r"(?i)\b(?:in|for|after|через|на)\s+(час|минуту|секунду|an? hour|an? minute)\b()", t)
            if m:
                sec = _unit(m.group(1).split()[-1])
                due, span = now + datetime.timedelta(seconds=sec), m.span()
        elif _unit(m.group(2)) and _num(m.group(1)) > 0:
            due, span = now + datetime.timedelta(seconds=_num(m.group(1)) * _unit(m.group(2))), m.span()
    if due is None and is_timer:                     # "timer 30 seconds", "таймер 5 минут"
        m = re.search(r"(?i)\b" + _N + r"\s*([a-zа-я]+)", t)
        if m and _unit(m.group(2)) and _num(m.group(1)) > 0:
            due, span = now + datetime.timedelta(seconds=_num(m.group(1)) * _unit(m.group(2))), m.span()
    # absolute: "at 18:30", "at 7 pm", "в 18:30", "в 7 вечера", "tomorrow at 8", "завтра в 8"
    if due is None:
        m = re.search(r"(?i)\b(tomorrow|завтра)?\s*(?:at|в|к)\s+(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.|p\.m\.|"
                      r"утра|вечера|дня|ночи)?\s*(tomorrow|завтра)?", t)
        if m and int(m.group(2)) <= 23 and (m.group(3) is None or int(m.group(3)) <= 59):
            h, mi, ap = int(m.group(2)), int(m.group(3) or 0), (m.group(4) or "").lower().replace(".", "")
            if ap in ("pm", "вечера", "дня") and h < 12:
                h += 12
            if ap in ("am", "утра", "ночи") and h == 12:
                h = 0
            d = now.replace(hour=h, minute=mi, second=0, microsecond=0)
            tomorrow = bool(m.group(1) or m.group(5))
            if tomorrow:
                d += datetime.timedelta(days=1)
            elif d <= now:
                if not ap and h < 12 and d + datetime.timedelta(hours=12) > now:
                    d += datetime.timedelta(hours=12)       # "at 7" said at 15:00 -> 19:00
                else:
                    d += datetime.timedelta(days=1)
            due, span = d, m.span()
    if due is None:
        return None
    what = (t[:span[0]] + " " + t[span[1]:]).strip()
    what = TRIGGER.sub("", what).strip(" ,.")
    what = re.sub(r"(?i)^(?:me\s+)?(?:to|that|for|чтобы|что|мне)\s+", "", what).strip(" ,.")
    what = re.sub(r"(?i)^(?:a |an )?(?:timer|reminder|таймер|напоминание)\s*", "", what).strip(" ,.") if is_timer else what
    if not what:
        ru = bool(re.search(r"[а-яё]", t, re.I))
        secs = round((due - now).total_seconds())
        span_txt = (f"{secs // 60} мин" if ru else f"{secs // 60} min") if secs >= 60 else (f"{secs} с" if ru else f"{secs} s")
        what = (("Таймер" if ru else "Timer") + f" ({span_txt})") if is_timer else ("Напоминание" if ru else "Reminder")
    return due, what[:1].upper() + what[1:], is_timer


class Reminders:
    def __init__(self, on_due):
        self.on_due = on_due                       # called with the reminder text (from a timer thread)
        self._lock = threading.Lock()
        self._items = []
        self._timers = {}
        self._load()

    def _load(self):
        try:
            with open(PATH, encoding="utf-8") as f:
                self._items = json.load(f)
        except (OSError, ValueError):
            self._items = []

    def _save(self):
        os.makedirs(os.path.dirname(PATH), exist_ok=True)
        tmp = PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._items, f, ensure_ascii=False, indent=1)
        os.replace(tmp, PATH)

    def start(self):
        """Schedule saved reminders; ones that came due while Murmur was off fire now."""
        with self._lock:
            items = list(self._items)
        for it in items:
            self._schedule(it)

    def add(self, due, what):
        with self._lock:
            # the id is when it was set (so "the last reminder" is the newest); never the same as another's,
            # even for two set within the same clock tick
            newest = max((float(i["id"]) for i in self._items), default=0.0)
            it = {"id": f"{max(time.time(), newest + 1e-6):.6f}", "due": due.timestamp(), "what": what}
            self._items.append(it)
            self._save()
        self._schedule(it)
        log.info("Reminder set for %s", due.strftime("%d %b %H:%M"))
        return it

    def pending(self):
        with self._lock:
            return sorted(self._items, key=lambda i: i["due"])

    def cancel(self, rid):
        with self._lock:
            self._items = [i for i in self._items if i["id"] != rid]
            self._save()
        t = self._timers.pop(rid, None)
        if t:
            t.cancel()

    def _schedule(self, it):
        delay = max(0.5, it["due"] - time.time())
        if delay > 2 ** 31 / 1000:                   # threading.Timer limit (~24 days)
            delay = 2 ** 31 / 1000
        t = threading.Timer(delay, self._fire, args=(it["id"],))
        t.daemon = True
        self._timers[it["id"]] = t
        t.start()

    def _fire(self, rid):
        with self._lock:
            it = next((i for i in self._items if i["id"] == rid), None)
        if it is None:
            return
        if it["due"] - time.time() > 1:              # very long reminders are re-armed in steps
            self._schedule(it)
            return
        late = time.time() - it["due"]
        self.cancel(rid)
        text = it["what"]
        if late > 120:
            text += f"\n(due {datetime.datetime.fromtimestamp(it['due']).strftime('%d %b %H:%M')}, Murmur was off)"
        try:
            self.on_due(text)
        except Exception:
            log.exception("reminder")

    def stop(self):
        for t in self._timers.values():
            t.cancel()
