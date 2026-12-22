"""The witness: uses an app the way a person would and reports what really happened.

An AI that wrote an app will say it works. This looks for itself, in a hidden browser, and never sees the code:
  1. plan     the person's own words -> a few things to try, each a short script
  2. try      on a fresh page: do one thing, write down what changed, take a picture, repeat
  3. facts    some things need no opinion: the page's code crashed, text nobody can see
  4. suspect  before looking at a result, say what a correct app would show, then compare. Saying it first keeps
              a small model from explaining a mistake away
  5. verify   think about each suspicious step alone; only what still looks wrong is reported

The program does the clicking and keeps the record; the model only decides what to try and what it means.
Measured in bench/witness (apps that work and the same apps with one hidden mistake).
"""
import difflib
import json
import logging
import re

import requests

log = logging.getLogger("murmur.witness")

MAX_STEPS = 12              # per thing to try
MAX_SUSPECTS = 3            # suspicious steps to think about, per thing

PLAN = """You prepare tests for a small app that an AI built for a person who can't read code.
From the person's request, list the separate things the app must do (2 to 4), each once. For each give:
- quote: the exact words of the request that ask for it, copied letter by letter. If you can't quote it, nobody asked for it: leave it out. No extra features and no odd input (empty, negative, letters, huge) unless the request is about that.
- steps: a short script of 2 to 7 single actions with simple values. For each: do (one action) and then (what a correct app shows right after it, numbers worked out exactly).
A good script EXPOSES a bad app: it first makes something happen, uses the feature, and then keeps using the app to see whether everything still agrees.
- A rule (never, only, can't, must, otherwise): break the rule; a correct app refuses.
- Remembering: change something, open the page again, look.
- Several directions, pages, turns or choices: go through all of them, up to and past the end.
Every test starts on a fresh page and knows nothing of the other tests. Typing always replaces everything in a field. Use only fields and buttons that exist on the page.

Example. Request: "A lamp page with a switch, and it counts how often I switched."
checks: quote "a lamp page with a switch": 1. click Switch -> the lamp is on. 2. click Switch -> the lamp is off again.
quote "it counts how often I switched": 1. click Switch -> count 1. 2. click Switch -> count 2. 3. click Switch -> count 3."""

TRY = """You test an app by using it like a person. You see the page as text; things you can use have a [number].
Reply with ONE next action (why: a few words):
  click (target)            a button, link, checkbox
  type (target, text)       replaces everything that is in the field
  choose (target, text)     pick an entry of a list
  enter                     press the Enter key
  wait                      wait 2 seconds
  reload                    close and open the page again
  done                      you have seen enough to know whether it works
Numbers can change after every action: always use those of the newest page. Follow the script step by step to its end, even if the app behaves differently than expected; fill in fields the script forgot if they are needed. Then choose done."""

PREDICT = """You know how a correct small app behaves. You get what a person asked for, everything done so far with what the page showed, and the NEXT action. Say what a correct app must show right after that action, as exactly as possible: exact numbers (calculate them from what was typed and from what the page shows now), which texts appear, change, stay or go. Only what follows from the request and common sense. One or two sentences."""

COMPARE = """You compare what a correct app should show after an action with what the app really showed. Differences in wording, rounding or looks don't matter, nor does anything the person never asked for. Wrong numbers, missing or extra results, a rule not enforced, or no reaction do matter.
  same       it fits, or the difference doesn't matter for what the person asked for
  different  the app did something wrong for what the person asked for"""

VERIFY = """A person who can't read code asked an AI for a small app. Someone tried it. One step looks suspicious. Decide whether the app really did something wrong there.
WRONG means: the person's own words, plain arithmetic or common sense clearly say the page should show something else. For example a wrong number, a rule from the request that isn't kept, a button that doesn't do its job, something lost that had to be remembered, text nobody can see.
FINE means everything else: a different wording, order or look; a normal habit of apps (forms empty themselves, a button's words change with its state, a result changes only when its button is pressed); something the request doesn't mention; a mistake of the person trying it; or you are not certain.
Calculate carefully when there are numbers. Keep your thinking short. Your answer must be one line: WRONG: <what the page should have shown instead, in a few plain words> or FINE: <why>"""

TEXT = {"type": "string"}


def form(**fields):
    return {"type": "object", "required": list(fields), "properties": fields}


PLAN_FORMAT = form(checks={"type": "array", "minItems": 1, "maxItems": 4, "items": form(
    quote=TEXT, steps={"type": "array", "minItems": 1, "maxItems": 8, "items": form(do=TEXT, then=TEXT)})})
TRY_FORMAT = form(why={"type": "string", "maxLength": 70}, target={"type": "integer"}, text={"type": "string", "maxLength": 200},
                  action={"type": "string", "enum": ["click", "type", "choose", "enter", "wait", "reload", "done"]})
COMPARE_FORMAT = form(reasoning=TEXT, answer={"type": "string", "enum": ["same", "different"]})


class Stopped(Exception):
    """The person pressed Stop."""


class Brain:
    """The model behind the witness: Murmur's own, any Ollama, or any server that speaks the OpenAI chat API."""

    def __init__(self, url="", model="", source=None, num_ctx=8192):
        self.url, self.model, self.num_ctx = url, model, num_ctx
        self.source = source if source is not None and source.kind == "openai" else None
        if source is not None and source.kind == "ollama":
            self.url, self.model = source.url, source.model
        self.calls = self.wrote = 0

    def _ollama(self, messages, tokens, fmt=None, think=False, temperature=0.0, timeout=600):
        body = {"model": self.model, "stream": False, "think": think, "keep_alive": "2m", "messages": messages,
                "options": {"temperature": temperature, "seed": 1, "num_ctx": self.num_ctx, "num_predict": tokens}}
        if fmt:
            body["format"] = fmt
        r = requests.post(self.url + "/api/chat", json=body, timeout=timeout)
        if r.status_code == 400 and "think" in body:           # a model that can't switch thinking on or off
            body.pop("think")
            r = requests.post(self.url + "/api/chat", json=body, timeout=timeout)
        r.raise_for_status()
        d = r.json()
        self.wrote += d.get("eval_count", 0)
        return re.sub(r"(?s)<think>.*?</think>", "", d["message"]["content"]).strip()

    def say(self, system, user, tokens=200):
        self.calls += 1
        m = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        return self.source.chat(m, max_tokens=tokens)["content"] if self.source else self._ollama(m, tokens)

    def think(self, system, user, tokens=3000):
        self.calls += 1
        m = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        if self.source:
            return self.source.chat(m, max_tokens=tokens, timeout=600)["content"]
        return self._ollama(m, tokens, think=True, temperature=0.6)

    def fill(self, messages, fmt, tokens=500):
        """An answer in the given form, or None if it was cut off or garbled."""
        self.calls += 1
        if self.source:
            messages = messages[:-1] + [dict(messages[-1], content=messages[-1]["content"] +
                                             "\n\nAnswer only with JSON that fits this schema:\n" + json.dumps(fmt))]
            text = self.source.chat(messages, max_tokens=tokens)["content"]
            text = text[text.find("{"):text.rfind("}") + 1]
        else:
            text = self._ollama(messages, tokens, fmt)
        try:
            d = json.loads(text)
            return d if all(k in d for k in fmt["required"]) else None
        except (ValueError, TypeError):
            return None


# ------------------------------------------------------------------ what a person sees
def show(page):
    lines, look, title = page.look()
    return f"PAGE \"{title}\", {look}:\n" + ("\n".join("  " + x for x in lines) or "  (the page is empty)"), lines, look


def plain(lines):
    return [re.sub(r"\[\d+\] ", "", x) for x in lines]


def changes(before, after, look_before, look_after):
    """What a person would notice, in the order of the page: which line became what, what is new, what is gone."""
    a, b, out = plain(before), plain(after), []
    for op, i, j, k, m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        n = min(j - i, m - k)
        out += [f"  the line '{x}' now says '{y}'" for x, y in zip(a[i:i + n], b[k:k + n])]
        out += [f"  new line: '{y}'" for y in b[k + n:m]] + [f"  this line is gone: '{x}'" for x in a[i + n:j]]
    if look_before != look_after:
        out.append(f"  the whole page changed from {look_before} to {look_after}")
    return "\n".join(out[:24]) or "  nothing on the page changed"


def name_of(lines, n):
    m = next((m for m in (re.search(r"\[%d\] ([^\[|]*)" % n, x) for x in lines) if m), None)
    return m.group(1).strip()[:80] if m else "something that isn't there"


def value_of(lines, n):
    m = next((m for m in (re.search(r'\[%d\] [^\[]*? containing "([^"]*)"' % n, x) for x in lines) if m), None)
    return m.group(1) if m else ""


def before(rec, i):
    return rec["steps"][i - 1] if i else {"page": rec["start"], "look": rec["look"]}


def result(rec, i):
    s, b = rec["steps"][i], before(rec, i)
    out = f"  it wasn't possible: {s['problem']}" if s["problem"] else changes(b["page"], s["page"], b["look"], s["look"])
    return "\n".join([out] + ["  " + n for n in s["notes"]])


def history(rec, upto):
    return "\n".join(f"  {k + 1}. the tester {s['did']}. {result(rec, k).strip()}" for k, s in enumerate(rec["steps"][:upto])) or "  nothing yet"


def listed(lines):
    return "\n".join("  " + x for x in plain(lines)) or "  (an empty page)"


# ------------------------------------------------------------------ the jobs
def words(text):
    return re.findall(r"\w+", text.lower())


def script(check):
    return "\n".join(f"  {i}. {x['do']} -> {x['then']}" for i, x in enumerate(check["steps"], 1))


def plan(brain, request, page_text):
    p = brain.fill([{"role": "system", "content": PLAN}, {"role": "user", "content": f"The person asked for: {request}\n\n{page_text}"}],
                   PLAN_FORMAT, 1100)
    asked = " ".join(words(request))
    checks, seen = [], set()
    for c in (p or {}).get("checks") or []:
        q = " ".join(words(c.get("quote") or ""))
        if q and q in asked and c.get("steps") and (q, script(c)) not in seen:       # only what was really asked for
            seen.add((q, script(c)))
            checks.append({"quote": c["quote"].strip(" .,;"), "steps": c["steps"]})
    return checks or [{"quote": request, "steps": [{"do": "use every feature, one after the other", "then": "it does what was asked"}]}]


def beside(lines, n):
    """The words around a button when other lines have the same one: 'Star' is not enough, 'Star' next to Paris is."""
    me = name_of(lines, n)
    if sum(me in x for x in plain(lines)) < 2 and sum(x.count(me) for x in plain(lines)) < 2:
        return ""
    line = next((x for x in lines if f"[{n}] " in x), "")
    words = re.sub(r"\s+", " ", re.sub(r'\[\d+\] [a-z ]+"[^"]*"(?: \([^)]*\))*|\[\d+\] (?:checkbox|radio) *(?:"[^"]*")? \(\w+\)', " ", line)).strip(" |")
    return f" in the line '{words[:60]}'" if words else ""


def describe(a, lines):
    """The action in words, for the record."""
    x, old = name_of(lines, a["target"]), value_of(lines, a["target"])
    field = x.split(" containing ")[0]
    return {"click": f"clicked {x}{beside(lines, a['target'])}", "choose": f"chose \"{a['text']}\" in {x.split(' set to ')[0]}", "enter": "pressed Enter",
            "type": f"cleared {field} (it said \"{old}\") and typed \"{a['text']}\"" if old else f"typed \"{a['text']}\" into {field}",
            "wait": "waited 2 seconds", "reload": "closed the page and opened it again"}[a["action"]]


def try_it(brain, page, request, check, seen=lambda **k: None):
    """Use the app for one check. seen(step, page) is called after every action (pictures, progress)."""
    text, lines, look = show(page)
    rec = {"start": lines, "look": look, "notes": page.take_notes(), "steps": []}
    seen(step=None, page=page, rec=rec)
    msgs = [{"role": "system", "content": TRY},
            {"role": "user", "content": f"The person asked for: {request}\n\nTEST: {check['quote']}\nScript (action -> what a correct app shows):\n{script(check)}\n\n{text}"}]
    done = {}
    for _ in range(min(MAX_STEPS, len(check["steps"]) + 4)):
        a = brain.fill(msgs, TRY_FORMAT, 220)
        if not a or a["action"] == "done":
            break
        a = {"action": a["action"], "target": int(a.get("target") or 0), "text": str(a.get("text") or ""), "why": a.get("why", "")}
        key = (a["action"], a["target"], a["text"], tuple(lines))
        done[key] = done.get(key, 0) + 1
        if done[key] > 2:                    # going round in circles
            break
        did = describe(a, lines)
        problem = page.act(a["action"], a["target"], a["text"])
        text, lines, look = show(page)
        step = {"did": did, "problem": problem, "notes": page.take_notes(), "page": lines, "look": look, "point": getattr(page, "point", None)}
        rec["steps"].append(step)
        seen(step=step, page=page, rec=rec)
        msgs += [{"role": "assistant", "content": json.dumps(a, ensure_ascii=False)},
                 {"role": "user", "content": f"Result of that:\n{result(rec, len(rec['steps']) - 1)}\n\nNow: {text}"}]
    return rec


INVISIBLE = "(INVISIBLE to a person"


def facts(rec):
    """Faults that need no opinion. [(step index or -1 for the first page, what is wrong, what should be)]"""
    out = []
    for i, s in [(-1, {"notes": rec["notes"], "page": rec["start"]})] + list(enumerate(rec["steps"])):
        crash = next((n for n in s["notes"] if n.startswith("the page's code crashed")), None)
        if crash:
            out.append((i, "The page's code crashed: " + crash.split(": ", 1)[-1], "no error"))
        hidden = next((x for x in s["page"] if INVISIBLE in x), None)
        if hidden and not any("same colour" in w for _, w, _ in out):
            what = plain([hidden.split(INVISIBLE)[0]])[0].strip()
            out.append((i, f"There is text nobody can see, because it has the same colour as its background: “{what[:80]}”", "text you can read"))
    return out


def suspects(brain, request, rec):
    """Steps where the page didn't show what a correct app would, by a guess made before looking."""
    out, done = [], ""
    for i, s in enumerate(rec["steps"]):
        if s["problem"]:
            continue
        now, after = listed(before(rec, i)["page"]), result(rec, i)
        should = brain.say(PREDICT, f"The person asked for: {request}\n\nDone so far:\n{done or '  nothing'}\n\nThe page now:\n{now}\n\nNEXT ACTION: the tester {s['did']}.")
        j = brain.fill([{"role": "system", "content": COMPARE}, {"role": "user", "content":
                        f"The person asked for: {request}\n\nThe page before:\n{now}\n\nACTION: the tester {s['did']}.\n\nA CORRECT APP SHOWS: {should}\n\nTHE APP REALLY SHOWED:\n{after}"}],
                       COMPARE_FORMAT, 350)
        if j and j["answer"] == "different":
            out.append(i)
            if len(out) >= MAX_SUSPECTS:
                break
        done += f"  the tester {s['did']}:\n{after}\n"
    return out


def verify(brain, request, rec, i):
    """Think about one step alone. What the page should have shown, or '' if the step is fine."""
    s = rec["steps"][i]
    t = brain.think(VERIFY, f"THE PERSON ASKED FOR: {request}\n\nWhat happened before:\n{history(rec, i)}\n\nTHE STEP: the tester {s['did']}.\n"
                            f"The page before it:\n{listed(before(rec, i)['page'])}\nWhat the app did:\n{result(rec, i)}\nThe page after it:\n{listed(s['page'])}")
    m = re.search(r"\bWRONG\b\W*(.*)", t, re.S)
    return re.sub(r"[*`]+", "", m.group(1)).strip().split("\n")[0][:300] if m else ""


def look_into(brain, request, check, rec):
    """What to say about one check: {"state": problem / fine / unsure, "step", "saw", "should"}."""
    for i, wrong, should in facts(rec):
        return {"state": "problem", "sure": True, "step": i, "saw": wrong, "should": should}
    if not any(not s["problem"] for s in rec["steps"]):
        return {"state": "unsure", "step": None, "saw": "I couldn't find a way to try this.", "should": ""}
    for i in suspects(brain, request, rec):
        should = verify(brain, request, rec, i)
        if should:
            return {"state": "problem", "sure": False, "step": i, "saw": saw(rec, i), "should": should}
    return {"state": "fine", "step": None, "saw": "", "should": ""}


def saw(rec, i):
    """The result of a step for a person: short, without the names of fields around it."""
    out = []
    for x in result(rec, i).split("\n"):
        x = x.strip()
        m = re.fullmatch(r"the line '(.*)' now says '(.*)'", x)
        if m:
            out.append(f"“{short(m.group(1))}” became “{short(m.group(2))}”")
        elif x.startswith("new line: "):
            out.append(f"“{short(x[11:-1])}” appeared")
        elif x.startswith("this line is gone: "):
            out.append(f"“{short(x[20:-1])}” disappeared")
        elif x:
            out.append(x)
    return "; ".join(out[:3])


def short(line):
    line = re.sub(r'(?:button|link|clickable) "([^"]*)"', r"[\1]", line)
    return line if len(line) <= 90 else line[:88] + "…"


def overall(checks):
    states = [c["state"] for c in checks]
    return "problem" if "problem" in states else "unsure" if "unsure" in states or not states else "fine"


def witness(brain, open_page, request, tell=lambda **k: None):
    """The whole look. open_page() gives a fresh page; tell(...) hears about progress and may raise Stopped."""
    p = open_page()
    text = show(p)[0]
    p.close()
    tell(stage="plan")
    checks = plan(brain, request, text)
    tell(stage="planned", checks=checks)
    for n, c in enumerate(checks):
        p = open_page()
        try:
            tell(stage="try", check=n)
            c["record"] = try_it(brain, p, request, c, lambda **k: tell(stage="step", check=n, **k))
        finally:
            p.close()
        tell(stage="judge", check=n)
        c.update(look_into(brain, request, c, c["record"]))
        tell(stage="judged", check=n, result=c)
    return overall(checks), checks


def for_your_ai(request, check):
    """A bug report to paste to the AI that wrote the app: exact steps, what happened, what should have."""
    rec, i = check["record"], check["step"]
    steps = [s for s in rec["steps"][:(i + 1) if i is not None else None]]
    did = "\n".join(f"{k}. {s['did'][0].upper() + s['did'][1:]}" for k, s in enumerate(steps, 1)) or "1. Open the page"
    errors = [n for s in steps for n in s["notes"]] + rec["notes"]
    return (f"I asked for: {request}\n\nThis part doesn't work: “{check['quote']}”\n\nHow to see it, on a freshly opened page:\n{did}\n\n"
            f"What happens: {check['saw']}\nWhat should happen: {check['should']}\n"
            + (("\nMessages from the page:\n" + "\n".join("- " + e for e in errors[:5]) + "\n") if errors else "")
            + "\nFirst find out why this happens and tell me the cause. Then fix only this, without changing anything that already works. "
              "Before you say it's fixed, do these exact steps yourself and tell me what you saw.")
