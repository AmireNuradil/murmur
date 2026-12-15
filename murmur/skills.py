"""Skills: your own voice shortcuts, taught by voice (Hermes-style "learned skills", but only what you say).

  "Murmur, when I say study mode, open Notion and YouTube and set a timer for 25 minutes"
  "Мурмур, когда я скажу «игровой режим», открой Steam и Discord"
  "Murmur, create a skill called morning: open Gmail, calendar and the weather"
-> a card lists the steps it understood; nothing is saved until you press Save.
Then "Murmur, study mode" (or "Мурмур, игровой режим") runs the steps.
"Murmur, delete the skill study mode" / Hub > Skills to remove one.

Steps are only things Murmur already does safely: open a site / app / folder, web search, timer or
reminder, media and volume keys. Skills are never downloaded or shared; data/agent/skills.json.
"""
import difflib
import json
import logging
import os
import re
import time

from .config import DATA

log = logging.getLogger(__name__)
PATH = os.path.join(DATA, "agent", "skills.json")

_Q = r"[\"'«»“”„]?"
TEACH = [
    re.compile(r"(?i)^(?:when(?:ever)?|if|each time|every time)\s+i\s+say\s+" + _Q + r"(.+?)" + _Q +
               r"\s*[,:\-–—]\s*(?:you should |please |then )?(.+)$"),
    re.compile(r"(?i)^(?:when(?:ever)?|if)\s+i\s+say\s+" + _Q + r"(.+?)" + _Q +
               r"\s+(?:you should |please |then )?((?:open|launch|start|go to|google|search|set|play|pause|mute|turn|remind)\b.+)$"),
    re.compile(r"(?i)^(?:create|make|add|teach (?:you )?|save)\s+(?:a |an |new )?(?:skill|shortcut|routine|command)\s+"
               r"(?:called |named )?" + _Q + r"(.+?)" + _Q + r"\s*(?:[:,\-–—]|that|which|to)\s*(?:will |should )?(.+)$"),
    re.compile(r"(?i)^(?:когда|если)\s+я\s+(?:скажу|говорю)\s+" + _Q + r"(.+?)" + _Q + r"\s*[,:\-–—]\s*(?:то\s+)?(.+)$"),
    re.compile(r"(?i)^(?:когда|если)\s+я\s+(?:скажу|говорю)\s+" + _Q + r"(.+?)" + _Q +
               r"\s+(?:то\s+)?((?:открой|запусти|включи|загугли|поставь|напомни|найди|сделай)\b.+)$"),
    re.compile(r"(?i)^(?:создай|сделай|добавь|запомни)\s+(?:новый\s+|новую\s+)?(?:навык|команду|сценарий|ярлык)\s+"
               r"(?:под названием\s+|с названием\s+)?" + _Q + r"(.+?)" + _Q + r"\s*(?:[:,\-–—]|который|которая|чтобы)\s*(.+)$"),
]
DELETE = re.compile(r"(?i)^(?:delete|remove|forget)\s+(?:the\s+|my\s+)?(?:skill|shortcut|routine|command)\s+(.+)$|"
                    r"^(?:удали|забудь)\s+(?:навык|команду|сценарий|ярлык)\s+(.+)$")
LIST = re.compile(r"(?i)^(?:what|which|show|list)\b.*\b(?:skills|shortcuts|routines)\b|^(?:какие|покажи|список)\b.*(?:навык|команд|сценари)")

SPLIT = re.compile(r"(?i)\s*(?:[,;]|\band then\b|\bthen\b|\band\b|\bзатем\b|\bпотом\b|\bа также\b|\bи\b)\s*")
VERB = re.compile(r"(?i)^(?:open(?: up)?|launch|start|run|go to|bring up|открой|запусти|включи|перейди на|зайди на)\b\s*"
                  r"(?:the\s+|my\s+)?")


def _norm(name):
    name = re.sub(r"[\"'«»“”„.!?,:;]+", " ", name.lower()).replace("ё", "е")
    name = re.sub(r"^(?:run|do|start|activate|запусти|включи|сделай|режим)\s+(?=\w)", "", name.strip())
    return re.sub(r"\s+", " ", name).strip()


def parse_teach(text):
    """(name, raw steps text) if this is a 'when I say X, do Y' request, else None."""
    t = text.strip().rstrip(".!?")
    for rx in TEACH:
        m = rx.match(t)
        if m and len(m.group(1).strip()) >= 2 and len(m.group(2).strip()) >= 3:
            return m.group(1).strip(" ,.\"'«»“”"), m.group(2).strip()
    return None


def plan_steps(text):
    """Turn 'open Notion and YouTube and set a timer for 25 minutes' into steps.
    A bare name after an 'open' step is opened too ('open Notion and YouTube'). Unknown parts are returned
    as {'kind': 'unknown'} so the card can say what wasn't understood."""
    from . import actions, reminders
    parts = [p for p in SPLIT.split(text) if p and p.strip(" .")]
    steps, last_open = [], False
    i = 0
    while i < len(parts):
        p = parts[i].strip(" .")
        # a timer / reminder phrase may have been cut at "and"/"и": glue the rest back on
        if re.match(r"(?i)^(?:set|start|поставь|запусти)?\s*(?:a |an )?(?:timer|reminder|таймер|напоминание)|^remind|^напомни", p):
            rest = " ".join(x.strip() for x in parts[i:])
            phrase = re.sub(r"(?i)^(?:start|запусти)\s+", "set ", p if " ".join(parts[i:]) == p else rest)
            got = reminders.parse(phrase) or reminders.parse(p) or reminders.parse("set " + p)
            if got:
                due, what, is_timer = got
                steps.append({"kind": "reminder", "seconds": max(1, round(due.timestamp() - time.time())),
                              "what": what, "label": what if not is_timer else what})
                break                                  # the reminder text took the rest of the sentence
        mc = actions.media_command(p)
        if mc:
            steps.append({"kind": "media", "action": mc[0], "value": mc[1], "label": p})
            last_open = False
            i += 1
            continue
        ms = re.match(r"(?i)^(?:google|search(?: the web| online| google)?(?: for)?|look up|загугли|погугли|"
                      r"найди в интернете)\s+(.+)$", p)
        if ms:
            steps.append({"kind": "search", "query": ms.group(1), "label": p})
            last_open = False
            i += 1
            continue
        verb = VERB.match(p)
        if verb or last_open:
            target = p[verb.end():] if verb else p
            where = actions.find_anything(target)
            if where:
                steps.append({"kind": "open", "target": where, "label": target})
                last_open = True
                i += 1
                continue
        steps.append({"kind": "unknown", "label": p})
        i += 1
    return steps


def describe(step, ru=False):
    k = step["kind"]
    if k == "open":
        return ("Открыть " if ru else "Open ") + step["label"]
    if k == "search":
        return ("Поиск: " if ru else "Search: ") + step["query"]
    if k == "reminder":
        mins = step["seconds"] / 60
        span = f"{round(mins)} min" if mins >= 1 else f"{step['seconds']} s"
        head = (f"Таймер {span}" if ru else f"Timer {span}")
        return head if re.match(r"(?i)^(?:timer|таймер)\b", step["what"]) else head + ": " + step["what"]
    if k == "media":
        return {"play_pause": "Play / pause", "next": "Next track", "previous": "Previous track", "mute": "Mute / unmute",
                "volume_up": "Volume up", "volume_down": "Volume down"}.get(step["action"], f"Volume {step['value']}%")
    return ("Не понял: " if ru else "Not understood: ") + step["label"]


class Skills:
    def __init__(self, reminders=None):
        self.reminders = reminders

    def load(self):
        try:
            with open(PATH, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return []

    def _save(self, items):
        os.makedirs(os.path.dirname(PATH), exist_ok=True)
        tmp = PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=1)
        os.replace(tmp, PATH)

    def add(self, name, steps, said=""):
        items = [s for s in self.load() if _norm(s["name"]) != _norm(name)]
        items.append({"name": name, "steps": steps, "said": said, "created": time.time()})
        self._save(items)
        log.info("Skill saved (%d steps)", len(steps))

    def delete(self, name):
        hit = self.find(name, cutoff=0.75)
        if hit:
            self._save([s for s in self.load() if s["name"] != hit["name"]])
        return hit

    def find(self, said, cutoff=0.86):
        """The skill whose name was said ('study mode', 'run study mode', 'режим учёбы'), else None."""
        n = _norm(said)
        if not n:
            return None
        items = self.load()
        for s in items:
            if _norm(s["name"]) == n:
                return s
        names = {_norm(s["name"]): s for s in items}
        close = difflib.get_close_matches(n, list(names), n=1, cutoff=cutoff)
        return names[close[0]] if close else None

    def run(self, skill):
        from . import actions
        done = []
        for st in skill["steps"]:
            try:
                if st["kind"] == "open":
                    actions.open_target(st["target"])
                elif st["kind"] == "search":
                    actions.open_target(actions.search_url(st["query"]))
                elif st["kind"] == "media":
                    actions.run_media(st["action"], st.get("value"))
                elif st["kind"] == "reminder" and self.reminders is not None:
                    import datetime
                    self.reminders.add(datetime.datetime.now() + datetime.timedelta(seconds=st["seconds"]), st["what"])
                else:
                    continue
                done.append(st)
                time.sleep(0.3)                    # let each window open in order
            except Exception as e:
                log.warning("skill step failed: %s", e)
        log.info("Skill run: %d/%d steps", len(done), len(skill["steps"]))
        return done
