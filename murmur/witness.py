"""The witness: uses an app the way a person would and reports what really happened.

An AI that wrote an app will say it works. This looks for itself, in a hidden browser, and never sees the code:
  1. plan     the person's own words -> a few things to try, each a short script
  2. try      on a fresh page: do one thing, write down what changed, take a picture, repeat
  3. facts    some things need no opinion: the page's code crashed, text nobody can see
  4. judge    one small question per step, starting from what the page shows. A whole record at once is too much for
              a small model (it called "10 miles = 6.21 km" correct); one step at a time isn't
  5. confirm  what the app did against what it should have done, as A and B, without saying which is which. Only
              what loses that comparison most of the time is reported
  6. again    real faults are found again in a fresh look, false alarms mostly aren't: 3 of 5 looks make a problem,
              2 of 5 something for the person to look at

The program does the clicking and keeps the record; the model only decides what to try and what it means.
Measured in bench/witness (apps that work and the same apps with one hidden mistake).
"""
import concurrent.futures
import difflib
import json
import logging
import re

import requests

log = logging.getLogger("murmur.witness")

MAX_STEPS = 12              # per thing to try
VOTES = 3                   # for a step that looks wrong
LOOKS = 2                   # at every step; where something seems off, MORE in all
MORE = 5
AT_ONCE = 2                 # steps judged side by side
PATIENCE = 1.3              # seconds to wait before saying that nothing happened
SURE, MAYBE = 3, 2          # how many of those must come to the same end: "problem", "look at this"

PLAN = """You prepare tests for a small app that an AI built for a person who can't read code.
From the person's request, list the separate things the app must do (2 to 4), each once. For each give:
- quote: the exact words of the request that ask for it, copied letter by letter. If you can't quote it, nobody asked for it: leave it out. No extra features and no odd input (empty, negative, letters, huge) unless the request is about that.
- steps: a short script of 2 to 7 single actions with simple values. For each: do (one action) and then (what a correct app shows right after it, numbers worked out exactly).
A good script EXPOSES a bad app: it first makes something happen, uses the feature, and then keeps using the app to see whether everything still agrees.
- A rule (never, only, can't, must, otherwise): break the rule; a correct app refuses.
- Remembering: change something, open the page again, look.
- Several directions, pages, turns or choices: go through all of them, up to and past the end.
- Filtering, sorting, counting, adding up, winning: first put at least two different things in, one that belongs and one that doesn't, then look.
- On and off, with and without: try both, and look at the result each time.
Keep it short: small numbers, and never the same button more than three times in a row.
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

KEEP_USING = """The script is done. Now keep using the app, the way a person would after this: do this once more, on the page as it is now: %s
Then choose done."""

HABITS = """forms empty themselves, a button's words change with its state, a result changes only when its button is pressed, pressing the same button again closes what it opened, choosing something leads on to the next step or page, which then shows only the new choices and no longer the old ones, after the last one the first comes again, and the first can't go further up or the last further down."""

JUDGE = """A person who can't read code asked an AI for a small app. Someone tried it. You get one step of that. Compare what the app did in this step with what a correct app does.
Answer in this order:
now: copy the part of THE PAGE BEFORE THE STEP that this step is about (the number, the text, what is open or listed). The page is the truth; the story of earlier steps is only background.
should: starting from exactly that, what a correct app shows after this step. Work numbers out with what the page showed and what was really typed. One or two short sentences.
shows: copy the same part from THE PAGE AFTER THE STEP; if something is gone, say it is gone.
difference: compare should and shows:
  nothing          they agree, or the app does it in its own way, or you are not certain
  extra or look    more text than expected, other words, another order, colours, a tidier way to show it
  wrong result     a number, name or text that is false
  no effect        what was asked for didn't happen
  rule broken      the app allowed what the person said it must not allow
  forgotten        something is missing that had to stay, though nothing in this step removes it
Normal habits of apps are "nothing": """ + HABITS + """ So is everything the request doesn't mention.
instead: if there is a fault, what the page should show instead, for the person, in a few plain words without field names; else empty."""

CONFIRM = """You know how correct small apps behave. A person asked for an app and took one step in it. Two descriptions, A and B, say how things are after that step. Decide which one a correct app does.
now: copy the part of THE PAGE BEFORE THE STEP that this step is about. The page is the truth; the story of earlier steps is only background.
think: starting from exactly that, what this button or field does by its name; do the arithmetic with what the page showed and what was typed; which of the person's own words matter here. Two or three short sentences.
Correct apps have habits: """ + HABITS + """ An app that does this is right.
answer: A or B, whichever a correct app does. "same" if they say the same thing, don't contradict each other, or differ only in wording, looks or something the person never asked for."""

ALREADY = """You get a page before and after a step, and a statement about how the page should be after the step. Read carefully: is the statement already true for the page after the step?
found: the lines of the page after the step that the statement is about, copied; or "none" if it is about something that should not be there and isn't.
already: "yes" if everything the statement asks for is so on the page after the step, "no" if anything it asks for is missing or different."""

TEXT = {"type": "string"}


def form(**fields):
    return {"type": "object", "required": list(fields), "properties": fields}


PLAN_FORMAT = form(checks={"type": "array", "minItems": 1, "maxItems": 4, "items": form(
    quote=TEXT, steps={"type": "array", "minItems": 1, "maxItems": 8, "items": form(do=TEXT, then=TEXT)})})
TRY_FORMAT = form(why={"type": "string", "maxLength": 70}, target={"type": "integer"}, text={"type": "string", "maxLength": 200},
                  action={"type": "string", "enum": ["click", "type", "choose", "enter", "wait", "reload", "done"]})
FAULTS = ("wrong result", "no effect", "rule broken", "forgotten")
JUDGE_FORMAT = form(now=TEXT, should=TEXT, shows=TEXT, difference={"type": "string", "enum": ["nothing", "extra or look", *FAULTS]}, instead=TEXT)


ALREADY_FORMAT = form(found=TEXT, already={"type": "string", "enum": ["yes", "no"]})
CONFIRM_FORMAT = form(now=TEXT, think=TEXT, answer={"type": "string", "enum": ["A", "B", "same"]})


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
        self.before = lambda: None              # called before every question; may raise Stopped

    def _ollama(self, messages, tokens, fmt=None, seed=0, timeout=300):
        body = {"model": self.model, "stream": False, "think": False, "keep_alive": "2m", "messages": messages,
                "options": {"temperature": 0.7 if seed else 0, "seed": seed, "num_ctx": self.num_ctx, "num_predict": tokens}}
        if fmt:
            body["format"] = fmt
        r = requests.post(self.url + "/api/chat", json=body, timeout=timeout)
        if r.status_code == 400 and "think" in body:           # a model that can't switch thinking on or off
            body.pop("think")
            r = requests.post(self.url + "/api/chat", json=body, timeout=timeout)
        if r.status_code >= 500:                               # the model server hiccuped: once more
            r = requests.post(self.url + "/api/chat", json=body, timeout=timeout)
        r.raise_for_status()
        d = r.json()
        self.wrote += d.get("eval_count", 0)
        return re.sub(r"(?s)<think>.*?</think>", "", d["message"]["content"]).strip()

    def fill(self, messages, fmt, tokens=500, seed=0):
        """An answer in the given form, or None if it was cut off or garbled. Another seed gives another opinion."""
        self.before()
        self.calls += 1
        if self.source:
            messages = messages[:-1] + [dict(messages[-1], content=messages[-1]["content"] +
                                             "\n\nAnswer only with JSON that fits this schema:\n" + json.dumps(fmt))]
            text = self.source.chat(messages, max_tokens=tokens, temperature=0.7 if seed else 0)["content"]
            text = text[text.find("{"):text.rfind("}") + 1]
        else:
            text = self._ollama(messages, tokens, fmt, seed)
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


def _alike(x, y):
    """How much two lines look like the same line with another value: "Total: 8" and "Total: 33" do, "Mug 8" and "Total: 8" don't."""
    plain_x, plain_y = re.sub(r"\d+(?:[.,]\d+)*", "#", x), re.sub(r"\d+(?:[.,]\d+)*", "#", y)
    if plain_x == plain_y:
        return 1.0
    return difflib.SequenceMatcher(None, plain_x, plain_y, autojunk=False).ratio()


def changes(before, after, look_before, look_after, did=""):
    """What a person would notice, in the order of the page: what became what, what is new, gone, or only moved. When
    two lines change places, the one that was clicked is the one that moved."""
    a, b, out, new, gone = plain(before), plain(after), [], [], []
    for op, i, j, k, m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        left, right = a[i:j], b[k:m]
        for x in [x for x in left if x in right]:              # the same lines in another order: moved, see below
            left.remove(x)
            right.remove(x)
            gone.append(x)
            new.append(x)
        pairs = sorted(((_alike(x, y), -abs(p - q), p, q) for p, x in enumerate(left) for q, y in enumerate(right)), reverse=True)
        used_x, used_y, same = set(), set(), {}
        for score, _, p, q in pairs:                           # what a line became: the one most like it, not the one in its place
            if score >= 0.5 and p not in used_x and q not in used_y:
                used_x.add(p)
                used_y.add(q)
                same[q] = p
        if len(left) == len(right) == 1:
            same = {0: 0}
        out += [f"  the line '{left[p]}' now says '{right[q]}'" for q, p in sorted(same.items())]
        new += [y for q, y in enumerate(right) if q not in same]
        gone += [x for p, x in enumerate(left) if p not in same.values()]
    moved = [x for x in new if x in gone]
    for x in moved:
        new.remove(x)
        gone.remove(x)
    clicked = re.search(r"in the line '(.+?)'", did)
    mine = [x for x in a if clicked and clicked.group(1) in x and x in b and a.index(x) != b.index(x)]
    for x in (mine[:1] if len(moved) == 1 and mine else moved):
        at = b.index(x)
        out.append(f"  the line '{x}' moved {'up' if at < a.index(x) else 'down'}: now {'under ' + repr(b[at - 1]) if at else 'at the top'}")
    out += [f"  new line: '{y}'" for y in new] + [f"  this line is gone: '{x}'" for x in gone]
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
    out = f"  it wasn't possible: {s['problem']}" if s["problem"] else changes(b["page"], s["page"], b["look"], s["look"], s["did"])
    return "\n".join([out] + ["  " + n for n in s["notes"]])


def history(rec, upto):
    return "\n".join(f"  {k + 1}. the tester {s['did']}. {result(rec, k).strip()}" for k, s in enumerate(rec["steps"][:upto])) or "  nothing yet"


def listed(lines, look=""):
    """The page for a judge: its words, and whether it is light or dark, which the words don't tell."""
    return (f"  ({look})\n" if look else "") + ("\n".join("  " + x for x in plain(lines)) or "  (an empty page)")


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
    at = next((k for k, x in enumerate(lines) if f"[{n}] " in x), 0)
    said = lambda k: re.sub(r"\s+", " ", re.sub(r'\[\d+\] [a-z ]+"[^"]*"(?: \([^)]*\))*|\[\d+\] (?:checkbox|radio) *(?:"[^"]*")? \(\w+\)', " ", lines[k])).strip(" |") if k >= 0 else ""
    how, words = "in the line", said(at)
    if not words:                                    # its own line has no words: what stands above it, up to the next button
        above = []
        for k in range(at - 1, max(-1, at - 4), -1):
            if "[" in lines[k] and re.search(r"\[\d+\] ", lines[k]):
                break
            above.insert(0, said(k))
        how, words = "under", ", ".join(x for x in above[-2:] if x)
    if not words:
        return ""
    like = [x for x in lines if me in plain([x])[0]]
    place = like.index(lines[at]) if len(like) > 1 and lines[at] in like else -1
    return f" {how} '{words[:60]}'" + (f" (the {'first' if place == 0 else 'last'} of {len(like)} lines like this)" if place in (0, len(like) - 1) and place >= 0 else "")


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
    done, more = {}, False
    for _ in range(min(MAX_STEPS, len(check["steps"]) + 6)):
        a = brain.fill(msgs, TRY_FORMAT, 220)
        if a and a["action"] == "done" and rec["steps"] and not more:
            more = True                      # mistakes often show only when somebody goes on using the app
            msgs += [{"role": "assistant", "content": json.dumps(a, ensure_ascii=False)}, {"role": "user", "content": KEEP_USING % check["steps"][0]["do"] + "\n\n" + text}]
            continue
        if not a or a["action"] == "done":
            break
        a = {"action": a["action"], "target": int(a.get("target") or 0), "text": str(a.get("text") or ""), "why": a.get("why", "")}
        key = (a["action"], a["target"], a["text"], tuple(lines))
        done[key] = done.get(key, 0) + 1
        if done[key] > 2:                    # going round in circles
            break
        did = describe(a, lines)
        problem = page.act(a["action"], a["target"], a["text"])
        old = lines, look
        text, lines, look = show(page)
        if (lines, look) == old and not problem and a["action"] in ("click", "enter"):
            page.b.idle(PATIENCE)            # a clock needs a second for its first tick, a server a moment to answer
            text, lines, look = show(page)
        step = {"did": did, "action": [a["action"], handle(old[0], a["target"]), a["text"]], "problem": problem, "notes": page.take_notes(), "page": lines, "look": look, "point": getattr(page, "point", None)}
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


def only_preparing(rec, i):
    """A field was filled in, nothing else happened, and something was pressed afterwards: what counts is what came then.
    Typing what was already there says nothing either."""
    s = rec["steps"][i]
    same = re.match(r'cleared .* \(it said "(.*)"\) and typed "(.*)"$', s["did"])
    if same and (same.group(1) == same.group(2) or set(same.group(1)) == {"*"} and len(same.group(1)) == len(same.group(2))):
        return True                                  # (a password shows only dots)
    if re.match(r'clicked (?:text area|[a-z]+ box|list) "', s["did"]) and result(rec, i).strip() == "nothing on the page changed":
        return True                                  # clicking into a field shows nothing, and shouldn't
    if i + 1 >= len(rec["steps"]) or s["notes"] or not re.match(r"typed|cleared|chose", s["did"]):
        return False
    return len(changes(before(rec, i)["page"], s["page"], before(rec, i)["look"], s["look"]).split("\n")) <= 1


def the_step(request, rec, i):
    """One step with everything a judge needs. The page itself comes last and in full: a small model otherwise trusts
    the story of the earlier steps more than what the page really shows."""
    s = rec["steps"][i]
    return (f"THE PERSON ASKED FOR: {request}\n\nEARLIER STEPS (background):\n{history(rec, i)}\n\nTHE PAGE BEFORE THE STEP:\n{listed(before(rec, i)['page'], before(rec, i)['look'])}\n\n"
            f"THE STEP: the tester {s['did']}.\n\nTHE PAGE AFTER THE STEP:\n{listed(s['page'], s['look'])}\n\nWhat changed:\n{result(rec, i)}")


GONE = re.compile(r"(?i)\b(disappear\w*|hide|hides|hidden|gone|vanish\w*|removed?|no longer|closed?|closes)\b")
THERE = re.compile(r"(?i)\b(appears?|show|shows|shown|displays?|visible|reappears?)\b")


def plainly_so(rec, i, wish):
    """The part of already_so that needs no model: the wish names a text in quotes that should be gone, or be there,
    and after this step it is."""
    old, new = before(rec, i)["page"], rec["steps"][i]["page"]
    labels = {x.lower() for line in old + new for x in re.findall(r'\[\d+\] [a-z ]+"([^"]*)"', line)}
    text = lambda lines: re.sub(r'\[\d+\] [a-z ]+"[^"]*"', " ", "\n".join(lines)).lower()
    named = [q.strip(" .").lower() for q in re.findall(r"['‘“\"]([^'’”\"]{3,})['’”\"]", wish)]
    named = [q for q in named if q not in labels and q + "?" not in labels]
    if not named:
        return False
    was, now = [q in text(old) for q in named], [q in text(new) for q in named]
    if GONE.search(wish) and not re.search(r"(?i)\b(still|stay|remain|instead|not|only)\b|n't", wish):
        return all(was) and not any(now)
    if GONE.search(wish) or re.search(r"(?i)\b(not|no|never|only|instead|without)\b|n't", wish):
        return False
    if re.search(r"(?i)\b(still|stays?|remains?|keeps?)\b", wish):
        return all(was) and all(now)
    return bool(THERE.search(wish)) and all(now) and not any(was)


def already_so(brain, rec, i, should, seed=0):
    """Many mistaken complaints ask for exactly what the page shows."""
    a = brain.fill([{"role": "system", "content": ALREADY}, {"role": "user", "content":
                    f"The page before the step:\n{listed(before(rec, i)['page'], before(rec, i)['look'])}\n\nThe page after the step:\n{listed(rec['steps'][i]['page'], rec['steps'][i]['look'])}\n\nSTATEMENT: {should}"}],
                   ALREADY_FORMAT, 300, seed)
    return bool(a and a["already"] == "yes")


def confirm(brain, request, rec, i, should, first=0):
    """The last hurdle before a person hears about it: what the app did against what the complaint wants, without
    saying which is which. The order changes with every vote."""
    s, did, yes = rec["steps"][i], "\n".join(x.strip() for x in result(rec, i).split("\n")), 0
    for n in range(VOTES):
        seed = first + n
        a, b = (did, should) if seed % 2 else (should, did)
        r = brain.fill([{"role": "system", "content": CONFIRM}, {"role": "user", "content":
                        f"THE PERSON ASKED FOR: {request}\n\nEARLIER STEPS (background):\n{history(rec, i)}\n\nTHE PAGE BEFORE THE STEP:\n{listed(before(rec, i)['page'], before(rec, i)['look'])}\n\n"
                        f"THE STEP: the tester {s['did']}.\n\nA: {a}\n\nB: {b}"}], CONFIRM_FORMAT, 600, seed)
        yes += bool(r and r["answer"] == ("B" if seed % 2 else "A"))
        if yes * 2 > VOTES or (n + 1 - yes) * 2 > VOTES:
            break
    return yes * 2 > VOTES


def look_once(brain, request, rec, i, seed):
    """One fresh look at a step: '' if the app did what a correct one does, else what the page should have shown."""
    a = brain.fill([{"role": "system", "content": JUDGE}, {"role": "user", "content": the_step(request, rec, i)}], JUDGE_FORMAT, 800, seed)
    if not a or a["difference"] not in FAULTS:      # what it noticed counts; asked for a verdict, a small model often
        return ""                                   # describes the fault exactly and then calls it fine
    should, instead = a["should"].strip()[:400], a["instead"].strip()[:300]
    if plainly_so(rec, i, should) or plainly_so(rec, i, instead):
        return ""
    if all(already_so(brain, rec, i, should, seed + k) for k in range(2)) or (instead and already_so(brain, rec, i, instead, seed)):
        return ""
    return (instead or should) if confirm(brain, request, rec, i, instead or should, seed) else ""


def judge(brain, request, rec, i):
    """(what the page should have shown, how many of MORE looks say so)."""
    hits = []
    for n in range(MORE):
        r = look_once(brain, request, rec, i, n * 10)
        if r:
            hits.append(r)
        left = MORE - 1 - n
        if (n + 1 >= LOOKS and not hits) or len(hits) >= SURE or len(hits) + left < MAYBE:
            break
    return (hits[0] if hits else ""), len(hits)


REMEMBER = re.compile(r"(?i)\b(remember\w*|sav(?:e|es|ed|ing)|stor(?:e|es|ed|ing)|keeps?|kept|persist\w*|again later|next time|come\w* back|"
                      r"still (?:be )?there|clos(?:e|es|ing)|re-?open\w*|reload\w*|refresh\w*)\b|when I open|запом\w*|помни\w*|сохран\w*|снова откро\w*")


def not_asked(request, step):
    """Opening the page again is only a test if the person wanted something to be kept."""
    return step["did"].startswith("closed the page") and not REMEMBER.search(request)


def look_into(brain, request, check, rec, known=None, at=lambda i, n: None):
    """What to say about one check: {"state": problem / look / fine / unsure, "step", "saw", "should"}."""
    for i, wrong, should in facts(rec):
        return {"state": "problem", "sure": True, "step": i, "saw": wrong, "should": should}
    if not any(not s["problem"] for s in rec["steps"]):
        return {"state": "unsure", "step": None, "saw": "I couldn't find a way to try this.", "should": ""}
    maybe, known = None, {} if known is None else known
    todo = [i for i, s in enumerate(rec["steps"]) if not (s["problem"] or only_preparing(rec, i) or not_asked(request, s))]
    # the same action on the same page with the same result, in any of the tests: one judgment is enough (15% of all)
    key = lambda i: (tuple(plain(before(rec, i)["page"])), before(rec, i)["look"], rec["steps"][i]["did"],
                     tuple(plain(rec["steps"][i]["page"])), rec["steps"][i]["look"], tuple(rec["steps"][i]["notes"]))
    pool = concurrent.futures.ThreadPoolExecutor(AT_ONCE)
    try:
        jobs, asked = {}, set()
        for i in todo:
            if key(i) not in known and key(i) not in asked:
                asked.add(key(i))
                jobs[i] = pool.submit(judge, brain, request, rec, i)
        for i in todo:
            at(i + 1, len(rec["steps"]))
            if i in jobs:
                known[key(i)] = jobs[i].result()
            should, times = known[key(i)]
            if times >= MAYBE:
                found = {"state": "problem" if times >= SURE else "look", "sure": False, "step": i, "saw": saw(rec, i, should), "should": should}
                if times >= SURE:
                    return found
                maybe = maybe or found
    finally:
        pool.shutdown(wait=True, cancel_futures=True)          # a later step's judgment isn't needed any more
    return maybe or {"state": "fine", "step": None, "saw": "", "should": ""}


def saw(rec, i, should=""):
    """The result of a step for a person: short, in plain words. With what should have happened: also the line that
    was meant to change and didn't."""
    out = []
    for x in result(rec, i).split("\n"):
        x = x.strip()
        m = re.fullmatch(r"the line '(.*)' now says '(.*)'", x)
        if m:
            a, b = short(m.group(1)), short(m.group(2))
            if a != b:
                out.append((f"“{a}” became “{b}”", bool(re.search(FIELD, m.group(2)))))
        elif re.match(r"the line '.*' moved (up|down)", x):
            m = re.match(r"the line '(.*)' moved (up|down)", x)
            out.append((f"“{short(m.group(1))}” moved {m.group(2)}", False))
        elif x.startswith("new line: "):
            out.append((f"“{short(x[11:-1])}” appeared", False))
        elif x.startswith("this line is gone: "):
            out.append((f"“{short(x[20:-1])}” disappeared", False))
        elif x:
            out.append((x[0].upper() + x[1:], False))
    say = [t for t, field in out if not field] or [t for t, _ in out]       # what was typed isn't news
    say = [t for t in say if not re.fullmatch(r"“(?:\[[^\]]*\] ?)+” (?:appeared|disappeared)", t)] or say     # nor a lone button
    if should and i >= 0:
        old, new = plain(before(rec, i)["page"]), plain(rec["steps"][i]["page"])
        about = re.findall(r"[^\W\d_]{4,}", should.lower())
        same = [(min(about.index(w) for w in set(re.findall(r"[^\W\d_]{4,}", x.lower())) & set(about)), x) for x in new
                if x in old and re.search(r"\d", x) and '"' not in x and set(about) & set(re.findall(r"[^\W\d_]{4,}", x.lower()))]
        same = [x for _, x in sorted(same)]              # what the sentence names first is what it is about
        if same:
            say = say[:2] + [f"“{short(same[0])}” stayed the same"] if say != ["Nothing on the page changed"] else [f"“{short(same[0])}” stayed the same"]
    return "; ".join(say[:3]) or "Nothing on the page changed"


FIELD = r'(?:text box|text area|[a-z]+ box) "([^"]*)" containing "([^"]*)"'


def short(line):
    line = re.sub(FIELD, lambda m: f"{m.group(1)}: {m.group(2) or '(empty)'}", line)
    line = re.sub(r'list "([^"]*)" set to "([^"]*)", choices: .*?(?= (?:button|link|text|list|checkbox|radio|\w+ box) |$)', r"\1: \2", line)
    line = re.sub(r'(checkbox|radio) *(?:"([^"]*)")? \((on|off)\)', lambda m: f"{'☑' if m.group(3) == 'on' else '☐'} {m.group(2) or ''}".strip(), line)
    line = re.sub(r'(?:button|link|clickable) "([^"]*)"', r"[\1]", line)
    return line if len(line) <= 90 else line[:88] + "…"


# ------------------------------------------------------------------ "is it fixed now?"
def handle(lines, n):
    """A button or field by its name and which one of that name it is: numbers change when the page does."""
    names = [(int(k), re.sub(r' (?:containing|set to) .*| *\((?:on|off)\).*| \((?:disabled|covered[^)]*)\)', "", x).strip())
             for line in lines for k, x in re.findall(r"\[(\d+)\] ([^\[|]*)", line)]
    mine = next((x for k, x in names if k == n), None)
    return [mine, [k for k, x in names if x == mine].index(n)] if mine else [None, 0]


def by_handle(lines, h):
    """Its number on the page as it is now, or None."""
    name, nth = h
    found = [int(k) for line in lines for k, _ in re.findall(r"\[(\d+)\] ([^\[|]*)", line) if handle(lines, int(k))[0] == name]
    return found[nth] if name and len(found) > nth else None


def replay(page, old, upto, seen=lambda **k: None):
    """Do exactly the steps of an earlier record again. (new record, '') or (what there is, why it isn't possible)."""
    _, lines, look = show(page)
    rec = {"start": lines, "look": look, "notes": page.take_notes(), "steps": []}
    seen(step=None, page=page, rec=rec)
    for s in old["steps"][:upto + 1]:
        if s["problem"]:
            continue
        action, h, text = s["action"]
        n = by_handle(lines, h) if h[0] else 0
        if h[0] and n is None:
            return rec, f"I can't find {h[0]} any more"
        before_it = lines, look
        problem = page.act(action, n, text)
        _, lines, look = show(page)
        if (lines, look) == before_it and action in ("click", "enter"):
            page.b.idle(PATIENCE)
            _, lines, look = show(page)
        step = {"did": s["did"], "action": s["action"], "problem": problem, "notes": page.take_notes(), "page": lines, "look": look, "point": page.point}
        rec["steps"].append(step)
        seen(step=step, page=page, rec=rec)
        if problem:
            return rec, f"I couldn't do it: {problem}"
    return rec, ""


def is_it_fixed(brain, open_page, request, check, seen=lambda **k: None):
    """After the AI's fix: the same steps again. {"state": same / fixed / other / unsure, "saw", "record"}. brain() gives
    the model; it is only needed when something changed."""
    old, i = check["record"], check["step"]
    p = open_page()
    try:
        rec, why = replay(p, old, i, seen)
    finally:
        p.close()
    if why:
        return {"state": "unsure", "saw": why + ". The page has changed a lot, so do a full check again.", "record": rec}
    j = len(rec["steps"]) - 1
    then, now = (old["steps"][i] if i >= 0 else old | {"page": old["start"]}), (rec["steps"][j] if i >= 0 else rec | {"page": rec["start"]})
    if check.get("sure"):                                # a crash or unreadable text: a fact, then as now
        again = [f for f in facts(rec) if f[0] == (j if i >= 0 else -1)]
        return {"state": "same" if again else "fixed", "saw": again[0][1] if again else "That doesn't happen any more.", "record": rec}
    if plain(then["page"]) == plain(now["page"]) and then["look"] == now["look"]:
        return {"state": "same", "saw": saw(rec, j, check["should"]), "record": rec}
    should, times = judge(brain(), request, rec, j)
    return {"state": "other" if times >= MAYBE else "fixed", "saw": saw(rec, j, check["should"]), "should": should if times >= MAYBE else "", "record": rec}


def overall(checks):
    states = [c["state"] for c in checks]
    return "problem" if "problem" in states else "look" if "look" in states else "unsure" if "unsure" in states or not states else "fine"


def witness(brain, open_page, request, tell=lambda **k: None):
    """The whole look. open_page() gives a fresh page; tell(...) hears about progress and may raise Stopped."""
    p = open_page()
    text = show(p)[0]
    p.close()
    tell(stage="plan")
    checks = plan(brain, request, text)
    tell(stage="planned", checks=checks)
    known = {}
    for n, c in enumerate(checks):
        p = open_page()
        try:
            tell(stage="try", check=n)
            c["record"] = try_it(brain, p, request, c, lambda **k: tell(stage="step", check=n, **k))
        finally:
            p.close()
        tell(stage="judge", check=n)
        c.update(look_into(brain, request, c, c["record"], known, lambda i, of: tell(stage="judge", check=n, at=i, of=of)))
        tell(stage="judged", check=n, result=c)
    return overall(checks), checks


def for_people(did):
    """A step without the hints that are only for the model."""
    did = re.sub(r" \(the (?:first|last) of \d+ lines like this\)", "", did)
    return did[0].upper() + did[1:]


def for_your_ai(request, check):
    """A bug report to paste to the AI that wrote the app: exact steps, what happened, what should have."""
    rec, i = check["record"], check["step"]
    steps = [s for s in rec["steps"][:(i + 1) if i is not None else None]]
    did = "\n".join(f"{k}. {for_people(s['did'])}" for k, s in enumerate(steps, 1)) or "1. Open the page"
    errors = [n for s in steps for n in s["notes"]] + rec["notes"]
    return (f"I asked for: {request}\n\nThis part doesn't work: “{check['quote']}”\n\nHow to see it, on a freshly opened page:\n{did}\n\n"
            f"What happens: {check['saw']}\nWhat should happen: {check['should']}\n"
            + (("\nMessages from the page:\n" + "\n".join("- " + e for e in errors[:5]) + "\n") if errors else "")
            + "\nFirst find out why this happens and tell me the cause. Then fix only this, without changing anything that already works. "
              "Before you say it's fixed, do these exact steps yourself and tell me what you saw.")
