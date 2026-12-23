"""Ask mode (Murmur Light's agent): start a dictation with "Murmur, ..." and it answers instead of typing.

- Answers from your screen memory (what you saw, with times and apps), the window you are in,
  and data/agent/USER.md (things you told it about yourself).
- Runs your own local model (default qwen3.5:9b) on Murmur's PRIVATE Ollama server: never on your
  server, so it can never unload your models. The model file is hard-linked from your Ollama folder
  (no download, no extra disk). It only uses free VRAM and unloads ~30 s after answering.
- It can open sites, apps and links you saw (harmless, so it just happens), search the web, and write
  replies/drafts from what is on screen -- text only goes into an app when you press Insert.
"""
import datetime
import json
import logging
import os
import re
import time

import requests

from .config import DATA

log = logging.getLogger(__name__)

_NAME = r"(?:murmur|mur mur|murmer|mermer|murmor|murmurs|мурмур|мур мур|мурмор|мормор|мёрмер|мермер)"
_QWORD = (r"(?:what|what's|whats|when|where|who|how|why|which|did|do|does|is there|can you|could you|tell|remind|find|"
          r"show|summari[sz]e|что|где|когда|как|кто|какой|какая|какие|сколько|во сколько|почему|зачем|напомни|найди|"
          r"покажи|скажи|расскажи|open|launch|start|google|search|look up|write|draft|reply|respond|translate|rewrite|"
          r"compose|summari[sz]e|открой|запусти|включи|загугли|напиши|ответь|переведи|перепиши|составь)\b")
# "Murmur, ..." / "Hey Murmur ..." / "Murmur what ..." -- but not a sentence that merely starts with the name
WAKE = re.compile(r"^\s*(?:(?:hey|hi|ok|okay|эй|слушай|окей)[\s,]+" + _NAME + r"\b[\s,.:!?-]*"
                  r"|" + _NAME + r"\s*[,.:!?]+\s*|" + _NAME + r"\s+(?=" + _QWORD + r"))", re.I)

STOP = set("""a an the is are was were be been do does did i me my you your it its this that these those what which who
whom where when why how can could would should will to of in on at for from with about as by and or but so if then
than there here have has had not no yes please tell show find give remind say said saw see seen look looked
again some any just really thing something one ones get got me mine murmur hey okay ok
morning evening afternoon night hour hours ago minute minutes today yesterday week doing link page site
во утром вечером днём днем сегодня вчера час назад минут неделе
я ты мы вы он она оно они это этот эта эти тот та то что как где когда почему зачем кто какой какая какие
был была было были есть мне меня мой моя мои твой ли не да нет пожалуйста скажи покажи найди напомни
видел видела смотрел смотрела там тут вот ну и или а но в на с со по к у о об от до для из за про""".split())

SYSTEM = """You are Murmur's Ask mode, a private assistant that runs on the user's own PC.
The user asked a question out loud. Below you get, when available:
- SCREEN MEMORY: text the user saw on screen (time · app · window title, then the text). It is real and may be messy.
  A window title starting with 🔊 means the text was HEARD: speech in a video, lesson or call playing on the PC
  (say "you heard it in ..." / "it was said in ..."); it may contain speech-recognition mistakes.
- CURRENT WINDOW: what is on screen right now.
- ABOUT THE USER: notes the user asked you to remember, in their own words ("I" = the user). Follow them.
Rules:
- Answer the question directly in 1-4 short sentences (or a short list). No preamble.
- When the answer comes from screen memory, say when and where they saw it (e.g. "at 9:40 in Chrome, on the page '...'").
  Copy names, numbers, links and titles exactly.
- If the memory does not contain it, say so in one sentence; then help from general knowledge if the question is general.
- Never invent things the user saw.
- Answer in the language of the question."""


def _stem(w):
    """Prefix for a word: Russian endings vary (физика/физике/физику), so long words lose their ending."""
    w = w.lower()
    if re.search(r"[а-яё]", w) and len(w) > 5:
        return w[:-2]
    if len(w) > 6:
        return w[:-1]
    return w


_TR = dict(zip("абвгдеёзийклмнопрстуфыэ", "abvgdeeziiklmnoprstufye"))
_TR.update({"ж": "zh", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch", "ъ": "", "ь": "", "ю": "yu", "я": "ya"})


def translit(word):
    """Russian spelling of a name -> Latin ('Алиса' -> 'alisa', 'Борис' -> 'boris'), for searching
    text that was written in English. Prefix of the result is enough: the search matches prefixes."""
    return "".join(_TR.get(c, c) for c in word.lower())


def keywords(question):
    words = re.findall(r"[\w.+#-]+", question)
    out = []
    for w in words:
        k = w.lower().strip(".-")
        if len(k) < 2 or k in STOP or k.isdigit() and len(k) < 3:
            continue
        out.append(_stem(k))
        if w[:1].isupper() and re.search(r"[а-яё]", k) and len(k) >= 3:
            out.append(translit(k)[:max(3, len(translit(k)) - 1)])       # a name: also its Latin spelling
    return list(dict.fromkeys(out))[:12]


def time_window(question, now=None):
    """(since, until, label) for time words in the question; (0, None, '') if there are none."""
    now = now or datetime.datetime.now()
    q = question.lower()
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    ts = lambda d: d.timestamp()
    yest = day - datetime.timedelta(days=1)
    if re.search(r"yesterday|вчера", q):
        if re.search(r"morning|утр", q):
            return ts(yest.replace(hour=5)), ts(yest.replace(hour=12)), "yesterday morning"
        if re.search(r"evening|night|вечер|ночь", q):
            return ts(yest.replace(hour=17)), ts(day), "yesterday evening"
        return ts(yest), ts(day), "yesterday"
    if re.search(r"this morning|сегодня утром|утром", q):
        return ts(day.replace(hour=5)), ts(day.replace(hour=12)), "this morning"
    if re.search(r"this afternoon|днём|днем", q):
        return ts(day.replace(hour=12)), ts(day.replace(hour=18)), "this afternoon"
    if re.search(r"(an|one|last|past) hour|час назад|за час|последний час", q):
        return ts(now - datetime.timedelta(hours=1)), None, "the last hour"
    if re.search(r"(few|couple of|\d+) minutes|minute ago|минут", q):
        return ts(now - datetime.timedelta(minutes=30)), None, "the last 30 minutes"
    if re.search(r"today|сегодня", q):
        return ts(day), None, "today"
    if re.search(r"last week|this week|на этой неделе|на прошлой неделе", q):
        return ts(day - datetime.timedelta(days=7)), None, "the last 7 days"
    return 0.0, None, ""


def _fmt_time(t, now=None):
    d = datetime.datetime.fromtimestamp(t)
    now = now or datetime.datetime.now()
    if d.date() == now.date():
        return d.strftime("today %H:%M")
    if d.date() == (now - datetime.timedelta(days=1)).date():
        return d.strftime("yesterday %H:%M")
    return d.strftime("%a %d %b %H:%M")


def build_context(question, memory, window=None, budget=7000):
    """Text the model reads: relevant memory, a timeline for the asked period, the current window."""
    parts = []
    since, until, label = time_window(question)
    if memory is not None:
        try:
            hits = memory.search_any(keywords(question), since, until, limit=10)
            if not hits and since:                       # nothing matched the words: what was on screen then
                hits = [{"ts": r["ts"], "app": r["app"], "title": r["title"], "snippet": r["text"][:500]}
                        for r in memory.recent(minutes=(time.time() - since) / 60, limit=400)
                        if not until or r["ts"] <= until][:10]
            if hits:
                mem = ["SCREEN MEMORY (best matches):"]
                for h in sorted(hits, key=lambda h: h["ts"]):
                    mem.append(f"[{_fmt_time(h['ts'])} · {h['app']} · {h['title'][:120]}]\n{h['snippet'].strip()}")
                parts.append("\n\n".join(mem))
            tl = memory.timeline(since or time.time() - 3 * 3600, until, limit=25)
            if tl:
                parts.append(f"WINDOWS OPEN ({label or 'last 3 hours'}):\n" +
                             "\n".join(f"{_fmt_time(t['ts'])} · {t['app']} · {t['title'][:100]}" for t in tl))
        except Exception as e:
            log.debug("memory lookup failed: %s", e)
    if window:
        txt = " ".join(x for x in (window.get("value", ""), window.get("visible", "")) if x).strip()
        if txt:
            parts.append("CURRENT WINDOW:\n" + txt[-2500:])
    notes = read_notes()
    if notes:
        parts.append("ABOUT THE USER:\n" + "\n".join("- " + n for n in notes)[-2000:])
    text = "\n\n".join(parts)
    if len(text) > budget:                               # keep the start (best matches) and the end (window)
        text = text[:budget - 1500] + "\n…\n" + text[-1500:]
    return text


NOTES_PATH = os.path.join(DATA, "agent", "USER.md")
NOTES_HEAD = ("# About me\n\nThings Murmur remembers about you (say \"Murmur, remember that ...\" or edit this file).\n"
              "Only you add notes; Murmur never adds them by itself. Stays on this PC.\n\n")
REMEMBER = re.compile(r"^(?:please\s+)?(?:remember|note|keep in mind|запомни|запиши|имей в виду)\b[\s,:]*(?:that|что|:)?\s*", re.I)
FORGET = re.compile(r"^(?:please\s+)?(?:forget|delete the note|забудь|удали заметку)\b[\s,:]*(?:that|что|about|про|о)?\s*", re.I)


OPEN = re.compile(r"^(?:please\s+|can you\s+|could you\s+)?(?:open( up)?|launch|start|run|go to|bring up|"
                  r"открой|запусти|включи|перейди на|зайди на)\b[\s:,]*(?:the\s+|my\s+)?(.+)$", re.I)
SEARCH = re.compile(r"^(?:please\s+)?(?:google|search(?: the web| online| google)?(?: for)?|look up|"
                    r"загугли|погугли|найди в интернете|поищи в интернете)\b[\s:,]*(.+)$", re.I)
WRITE = re.compile(r"^(?:please\s+|can you\s+|could you\s+)?(?:write|draft|reply|respond|answer (?:this|him|her|them)|"
                   r"translate|rewrite|compose|summari[sz]e (?:this|it)|напиши|ответь|переведи|перепиши|составь|"
                   r"сократи|перескажи)\b", re.I)

DRAFT_SYSTEM = """You write text that the user will insert into the app they are using (a chat, an email, a document).
You get the request, what the window shows (SCREEN, the newest part is usually at the end), the box they are
typing in, and notes about the user.
Rules:
- Output ONLY the text to insert. No quotes, no "Here is...", no explanations, no placeholders like [Name] unless
  the name is truly unknown.
- Write as the user (first person), in a natural tone that fits the conversation on screen.
- Messages on screen that ask or mention the user by name are written TO the user: never address the user by
  their own name. If the reply needs a name, use the name of the person who wrote the message being answered,
  or no name at all.
- Language: the language of the conversation on screen, unless the request names another language.
- Use the facts on screen (names, times, what the other person asked); never invent facts.
- Keep it as short as the request implies."""


def read_notes():
    try:
        with open(NOTES_PATH, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return []
    return [l[2:].strip() for l in lines if l.startswith("- ") and l[2:].strip()]


def write_notes(notes):
    os.makedirs(os.path.dirname(NOTES_PATH), exist_ok=True)
    with open(NOTES_PATH, "w", encoding="utf-8") as f:
        f.write(NOTES_HEAD + "".join(f"- {n}\n" for n in notes))


def remember(text):
    """Save a note in the user's own words. Returns the saved note ('' if nothing to save)."""
    note = re.sub(r"\s+", " ", text).strip().rstrip(".") 
    if len(note) < 3:
        return ""
    note = note[0].upper() + note[1:] + "."
    notes = [n for n in read_notes() if n.lower() != note.lower()]
    write_notes(notes + [note])
    return note


def forget(text):
    """Remove the note that clearly shares the request's words. Returns the removed note, or '' when
    it is not clear (then the model decides) -- deleting the wrong note is worse than asking."""
    notes = read_notes()
    want = [w for w in re.findall(r"\w{3,}", text.lower()) if w not in STOP and w not in ("thing", "one", "note", "заметку")]
    if not notes or not want:
        return ""
    same = lambda a, b: a[:5] == b[:5] if min(len(a), len(b)) >= 5 else a == b
    def score(n):
        words = re.findall(r"\w{3,}", n.lower())
        return sum(any(same(w, x) for x in words) for w in want) / len(want)
    ranked = sorted(notes, key=score, reverse=True)
    if score(ranked[0]) < 1.0 or (len(ranked) > 1 and score(ranked[1]) == score(ranked[0])):
        return ""
    write_notes([n for n in notes if n != ranked[0]])
    return ranked[0]


def user_ollama_models_dir():
    return os.environ.get("OLLAMA_MODELS") or os.path.join(os.path.expanduser("~"), ".ollama", "models")


def link_user_model(name, private_dir):
    """Make one of the user's Ollama models visible to Murmur's private server by hard-linking its files
    (same drive: no copy, no extra disk; the user's own files are never changed). True if available."""
    repo, _, tag = name.partition(":")
    tag = tag or "latest"
    rel = ("registry.ollama.ai", "library", repo) if "/" not in repo else ("registry.ollama.ai",) + tuple(repo.split("/"))
    src_man = os.path.join(user_ollama_models_dir(), "manifests", *rel, tag)
    dst_man = os.path.join(private_dir, "manifests", *rel, tag)
    if os.path.exists(dst_man):
        return True
    if not os.path.exists(src_man):
        return False
    with open(src_man, encoding="utf-8") as f:
        man = json.load(f)
    os.makedirs(os.path.join(private_dir, "blobs"), exist_ok=True)
    for layer in man.get("layers", []) + [man.get("config", {})]:
        d = layer.get("digest", "").replace(":", "-")
        if not d:
            continue
        src = os.path.join(user_ollama_models_dir(), "blobs", d)
        dst = os.path.join(private_dir, "blobs", d)
        if not os.path.exists(dst):
            os.link(src, dst)                     # raises if not possible: never fall back to a 6 GB copy
    os.makedirs(os.path.dirname(dst_man), exist_ok=True)
    with open(dst_man, "w", encoding="utf-8") as f:
        json.dump(man, f)
    log.info("Ask mode: linked %s into Murmur's private model folder (no copy)", name)
    return True


SAVE_POINT = re.compile(r"(?i)^(?:please\s+)?(?:(?:make|create|set|add|take)\s+(?:me\s+)?(?:a\s+|new\s+)*)?save\s?point(?:\s+(?:called|named)\s+(.+)|\s+(before\s+.+))?[\s.!]*$"
                        r"|^(?:сделай|создай|поставь)\s+(?:точку\s+сохранения|сохранение)(?:\s+(перед\s+.+))?[\s.!]*$")
GO_BACK = re.compile(r"(?i)^(?:go|take me|bring me|roll)\s+back\s+to\s+(?:the\s+|my\s+)?(?:last\s+)?save\s?point[\s.!]*$"
                     r"|^undo\s+(?:what|everything|all)\s+(?:that\s+)?(?:the|my)\s+ai\s+(?:did|changed|broke|made)[\s.!]*$"
                     r"|^(?:верни|вернись\s+к)\s+(?:последн\w+\s+)?(?:точк\w+\s+сохранения|сохранени\w+)[\s.!]*$|^отмени\s+вс[её],?\s+что\s+сделал\s+(?:ии|искусственный интеллект)[\s.!]*$")
CHECK_APP = re.compile(r"(?i)^(?:please\s+)?(?:check|test)\s+(?:my|the)\s+(?:app|website|site|page)[\s.!]*$|^проверь\s+(?:мо[её]\s+)?(?:приложение|сайт)[\s.!]*$")


def text_only(name, private_dir):
    """The same model without its picture-reading part, which Murmur never uses: a second entry in Murmur's own store,
    nothing copied, the answers are the same. Measured with qwen3.5 9B on 8 GB: 879 MB less, so all of it fits on the
    graphics card next to the speech model, and 87 instead of 60 tokens a second. Returns the name to use."""
    repo, _, tag = name.partition(":")
    lib = os.path.join(private_dir, "manifests", "registry.ollama.ai", "library")
    if "/" in repo:
        return name
    twin = f"murmur-text-{repo}"
    try:
        with open(os.path.join(lib, repo, tag or "latest"), encoding="utf-8") as f:
            man = json.load(f)
        layers = [x for x in man.get("layers", []) if not str(x.get("mediaType", "")).endswith(".projector")]
        if len(layers) == len(man.get("layers", [])):
            return name                               # it can't read pictures anyway
        path, new = os.path.join(lib, twin, tag or "latest"), json.dumps(man | {"layers": layers})
        old = ""
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                old = f.read()
        if old != new:                                # new, or the model was updated
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                f.write(new)
            os.replace(path + ".tmp", path)
        return f"{twin}:{tag or 'latest'}"
    except (OSError, ValueError):
        return name


class Asker:
    def __init__(self, cfg, llm, memory, reminders=None):
        from .skills import Skills
        self.cfg, self.llm, self.memory = cfg, llm, memory
        self.reminders = reminders
        self.skills = Skills(reminders)
        self.savepoints = None        # set by the app: save points of your projects
        self.open_page = None         # set by the app: shows a page of the app window

    @staticmethod
    def wake(text):
        """The question if the dictation starts with the wake word ("Murmur, ..."), else None."""
        m = WAKE.match(text or "")
        if not m:
            return None
        q = text[m.end():].strip()
        return q if len(q) >= 3 else None

    @property
    def model(self):
        return self.cfg.get("ask_model", "qwen3.5:9b-q4_K_M")

    @property
    def runs(self):
        """The model as it is really run (without what Murmur doesn't need)."""
        return text_only(self.model, self.llm.models_dir)

    def ready(self):
        from . import sources
        if sources.external(self.cfg, "ask"):
            return True
        self.llm.ensure_server()
        return link_user_model(self.model, self.llm.models_dir)

    def handle(self, question, window=None, whole_window=None):
        """Everything said after the wake word: remember / forget a note, open / search, write a draft,
        or answer a question. `whole_window()` returns the text of the whole window (for replies).
        Returns text for the card, or {"text", "action"} / {"text", "flash"}."""
        ru = bool(re.search(r"[а-яё]", question, re.I))
        for step in (self._project, self._timeline, self._skill, self._reminder, self._media, self._find_files):
            done = step(question, ru)
            if done:
                return done
        done = self._several(question, ru)
        if done:
            return done
        m = OPEN.match(question)
        if m:
            done = self.open(m.group(2).strip(" .!?"), ru)
            if done:
                return done
        m = SEARCH.match(question)
        if m and len(m.group(1).strip()) >= 2:
            from . import actions
            q = m.group(1).strip(" .!?")
            actions.open_target(actions.search_url(q))
            return {"text": ("Ищу: " if ru else "Searching: ") + q, "flash": True}
        if WRITE.match(question):
            return self.draft(question, window, whole_window)
        m = REMEMBER.match(question)
        if m and len(question) - m.end() >= 3:
            note = remember(question[m.end():])
            ru = bool(re.search(r"[а-яё]", question, re.I))
            return ("Запомнил: " if ru else "Remembered: ") + note
        m = FORGET.match(question)
        if m and len(question) - m.end() >= 3:
            what = question[m.end():]
            ru = bool(re.search(r"[а-яё]", question, re.I))
            gone = forget(what)
            if gone:
                return ("Забыл: " if ru else "Forgot: ") + gone
            guess = self._guess_note(what)          # a guess never deletes: you confirm with a click
            if not guess:
                return "Не нашёл такую заметку." if ru else "I couldn't find a note like that."

            def confirm(note=guess):
                write_notes([n for n in read_notes() if n != note])
                return ("Забыл: " if ru else "Forgot: ") + note
            return {"text": ("Забыть эту заметку?\n" if ru else "Forget this note?\n") + guess,
                    "action": ("Забыть" if ru else "Forget", confirm)}
        if self.cfg.get("agent_tools", False):          # Full: let the model chain the safe tools
            from .agent import Agent
            return Agent(self).run(question, window, whole_window)
        return self.ask(question, window)

    def _several(self, q, ru):
        """'open YouTube and Telegram and set a timer for 10 minutes': several known steps, no model needed."""
        from . import skills as S
        if not re.search(r"(?i)\b(?:and|then|и|затем|потом)\b|,", q):
            return None
        steps = S.plan_steps(q.strip().rstrip(".!?"))
        if len(steps) < 2 or any(s["kind"] == "unknown" for s in steps):
            return None
        done = self.skills.run({"name": "", "steps": steps})
        return {"text": ", ".join(S.describe(s, ru) for s in done), "flash": True}

    def _skill(self, q, ru):
        """Teach ('when I say X, open Y and Z'), list, delete or run one of your skills."""
        from . import skills as S
        if not self.cfg.get("skills_enabled", True):
            return None
        taught = S.parse_teach(q)
        if taught:
            name, raw = taught
            steps = S.plan_steps(raw)
            good = [s for s in steps if s["kind"] != "unknown"]
            lines = "\n".join(f"{i}. {S.describe(s, ru)}" for i, s in enumerate(steps, 1))
            if not good:
                return (f"Не понял шаги для «{name}»:\n" if ru else f"I couldn't understand the steps for \"{name}\":\n") + lines + \
                    ("\nМогу: открыть сайт/приложение/папку, искать, таймер, музыка и громкость." if ru else
                     "\nI can: open a site/app/folder, search, set a timer, music and volume.")
            head = (f"Новый навык «{name}»:\n" if ru else f"New skill \"{name}\":\n")
            tail = (f"\nСкажите «Мурмур, {name}», чтобы запустить." if ru else f"\nSay \"Murmur, {name}\" to run it.")

            def save():
                self.skills.add(name, good, q)
                return ("Сохранил навык «%s»." if ru else "Saved the skill \"%s\".") % name
            return {"text": head + lines + tail, "action": ("Сохранить" if ru else "Save", save)}
        if S.LIST.match(q):
            items = self.skills.load()
            if not items:
                return ("Навыков пока нет. Скажите: «Мурмур, когда я скажу учёба, открой Notion и YouTube»." if ru else
                        "No skills yet. Say: \"Murmur, when I say study mode, open Notion and YouTube\".")
            return "\n".join(f"{s['name']}: " + ", ".join(S.describe(x, ru) for x in s["steps"]) for s in items)
        m = S.DELETE.match(q.rstrip(".!?"))
        if m:
            gone = self.skills.delete(m.group(1) or m.group(2))
            if not gone:
                return "Нет такого навыка." if ru else "There's no skill with that name."
            return {"text": (f"Удалил навык «{gone['name']}»." if ru else f"Deleted the skill \"{gone['name']}\"."), "flash": True}
        skill = self.skills.find(q)
        if skill:
            done = self.skills.run(skill)
            return {"text": skill["name"] + ": " + ", ".join(S.describe(s, ru) for s in done), "flash": True}
        return None

    def _project(self, q, ru):
        """Save points and checking your app, by voice. Going back always asks first."""
        if not self.cfg.get("check_enabled") or self.savepoints is None:
            return None
        if CHECK_APP.match(q) and self.open_page:
            self.open_page("check")
            return {"text": "Открываю проверку" if ru else "Opening Check", "flash": True}
        save = SAVE_POINT.match(q)
        if not save and not GO_BACK.match(q):
            return None
        from .savepoints import Refused
        p = next((p for p in self.savepoints.projects() if p["exists"]), None)
        if not p:
            if self.open_page:
                self.open_page("check")
            return "Сначала выберите папку проекта на странице Check." if ru else "Choose your project's folder on the Check page first."
        try:
            if save:
                label = next((g for g in save.groups() if g), "").strip(" .!")
                new = self.savepoints.create(p["folder"], label[:1].upper() + label[1:])
                return {"text": f"Сохранено: {p['name']}, файлов: {new['count']}" if ru else f"Saved {p['name']}, {new['count']} files", "flash": True}
            points = self.savepoints.list(p["folder"])
            last, diff = next(((x, d) for x in points for d in [self.savepoints.compare(p["folder"], x["id"])] if any(d.values())), (None, None))
            if not last:
                return "С последнего сохранения ничего не изменилось." if ru else "Nothing has changed since the last save point."
        except Refused as e:
            return str(e)

        def go(folder=p["folder"], pid=last["id"]):
            r = self.savepoints.restore(folder, pid)
            if r["failed"]:
                return (f"Не удалось вернуть файлов: {len(r['failed'])}" if ru else f"Went back, but {len(r['failed'])} files couldn't be changed.")
            return "Готово. Как было до этого, тоже сохранено." if ru else "Done. How it was before going back is saved too."
        when = datetime.datetime.fromtimestamp(last["ts"]).strftime("%d %b %H:%M")
        n = {k: len(v) for k, v in diff.items()}
        return {"text": (f"Вернуть {p['name']} к {when}?\nИзменится обратно: {n['changed']}, вернётся: {n['deleted']}, исчезнет новых: {n['new']}" if ru else
                         f"Take {p['name']} back to {when}?\n{n['changed']} changed back, {n['deleted']} deleted come back, {n['new']} new go away"),
                "action": ("Вернуть" if ru else "Go back", go)}

    def _timeline(self, q, ru):
        """'show my timeline', 'what was I doing at 3 pm', 'что я делал вчера в 9' -> open the Timeline there."""
        t = q.strip().rstrip(".!?")
        if not re.match(r"(?i)^(?:show (?:me )?|open (?:my |the )?)?(?:my |the )?(?:timeline|screen history|rewind)\b|"
                        r"^(?:show (?:me )?)?what (?:was i|i was|have i been) (?:doing|looking at|working on|watching)|"
                        r"^(?:покажи|открой)\s+(?:мой |мою |мне )?(?:таймлайн|ленту|историю экрана)|"
                        r"^(?:покажи,? )?(?:что|чем) я (?:делал|делала|смотрел|смотрела|занимал(?:ся|ась))", t):
            return None
        now = datetime.datetime.now()
        at = None
        m = re.search(r"(?i)(\d+|an?|one|two|three|five|ten|twenty|thirty|полчаса|час|\w+)\s*"
                      r"(minutes?|mins?|hours?|минут\w*|час\w*)\s+(?:ago|назад)", t)
        if m:
            from .reminders import _num, _unit
            n = 30 if m.group(1).lower() == "полчаса" else (_num(m.group(1)) or 1)
            at = now - datetime.timedelta(seconds=n * (_unit(m.group(2)) or 60))
        m = re.search(r"(?i)\b(?:at|around|в|около)\s+(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|утра|вечера|дня|ночи)?", t)
        if at is None and m and int(m.group(1)) <= 23:
            h, mi, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower()
            if ap in ("pm", "вечера", "дня") and h < 12:
                h += 12
            at = now.replace(hour=h, minute=mi, second=0, microsecond=0)
            if not ap and at > now and h < 12:
                at -= datetime.timedelta(hours=12) if at - datetime.timedelta(hours=12) <= now else datetime.timedelta(0)
            if at > now:
                at -= datetime.timedelta(days=1)
        if re.search(r"(?i)\byesterday\b|вчера", t):
            at = (at or now.replace(hour=12, minute=0)) - (datetime.timedelta(days=1) if (at or now).date() == now.date() else datetime.timedelta(0))
        when = at.strftime("%d %b %H:%M") if at else ""
        return {"text": ("Таймлайн " if ru else "Timeline ") + when, "flash": True, "timeline": at.timestamp() if at else time.time()}

    def _media(self, q, ru):
        from . import actions
        mc = actions.media_command(q)
        if not mc:
            return None
        actions.run_media(*mc)
        labels = {"play_pause": "⏯", "next": "⏭", "previous": "⏮", "mute": "🔇", "volume_up": "🔊 +10%", "volume_down": "🔉 −10%"}
        return {"text": labels.get(mc[0], f"🔊 {mc[1]}%"), "flash": True}

    def _find_files(self, q, ru):
        """'find my physics homework' / 'найди презентацию по истории': files by NAME in your user folders."""
        from . import actions
        m = actions.FIND.match(q.strip().rstrip(".!?"))
        if not m:
            return None
        wants_file = bool(actions.FILE_WORDS.search(q))
        words = [w for w in re.findall(r"\w+", m.group(1).lower())
                 if w not in STOP and not actions.FILE_WORDS.fullmatch(w) and len(w) >= 2]
        found = actions.find_files(words) if words else []
        if not found:
            if wants_file:
                return "Не нашёл такой файл в ваших папках." if ru else "I couldn't find a file like that in your folders."
            return None                          # "where is Alice going?" is a question for the memory
        home = os.path.expanduser("~")
        lines = "\n".join(f"{i}. {os.path.basename(p)}  ·  {os.path.dirname(p).replace(home, '~')}" for i, p in enumerate(found[:6], 1))
        top = found[0]

        def open_it():
            actions.open_target(top)
            return None

        def show():
            actions.show_in_folder(top)
            return None
        return {"text": lines, "action": [("Открыть" if ru else "Open", open_it), ("Показать в папке" if ru else "Show in folder", show)]}

    def _reminder(self, q, ru):
        """Set / list / cancel reminders and timers. None when the request is about something else."""
        from . import reminders as R
        if self.reminders is None:
            return None
        if re.search(r"(?i)^(?:what|which|show|list|any)\b.*\b(?:reminders|timers)\b|^(?:какие|покажи|список)\b.*(?:напоминани|таймер)", q):
            items = self.reminders.pending()
            if not items:
                return "Напоминаний нет." if ru else "No reminders set."
            fmt = lambda i: datetime.datetime.fromtimestamp(i["due"]).strftime("%d %b %H:%M") + " · " + i["what"]
            return "\n".join(fmt(i) for i in items)
        m = re.search(r"(?i)^(?:cancel|delete|remove|stop|отмени|удали|выключи)\s+(?:the\s+|my\s+)?(last\s+|all\s+|все\s+|последн\w*\s+)?"
                      r"(?:reminders?|timers?|alarms?|напоминани\w*|таймер\w*|будильник\w*)", q)
        if m:
            items = self.reminders.pending()
            if not items:
                return "Напоминаний нет." if ru else "No reminders set."
            which = (m.group(1) or "").strip().lower()
            gone = items if which in ("all", "все") else [max(items, key=lambda i: float(i["id"]))]
            for i in gone:
                self.reminders.cancel(i["id"])
            names = ", ".join(i["what"] for i in gone)
            return {"text": ("Отменил: " if ru else "Cancelled: ") + names, "flash": True}
        if not R.TRIGGER.match(q):
            return None
        got = R.parse(q)
        if got is None:
            if re.search(r"(?i)^remind me (?:what|who|where|when|how|which|about what)|^напомни,? (?:что|кто|где|когда|как|какой|какая)", q) \
                    and not re.search(r"(?i)\b(?:in|at|через|в)\s+\d", q):
                return None                       # "remind me what Alice said" is a memory question
            return ("Скажите когда, например: «напомни через 10 минут позвонить маме»." if ru else
                    "Say when, e.g. \"remind me in 10 minutes to call mom\".")
        due, what, is_timer = got
        self.reminders.add(due, what)
        today = due.date() == datetime.date.today()
        when = due.strftime("%H:%M") if today else due.strftime("%d %b %H:%M")
        return {"text": (f"Напомню в {when}: {what}" if ru else f"I'll remind you at {when}: {what}"), "flash": True}

    def open(self, target, ru=False):
        """Open a site, a remembered link or an app. None if nothing matched (then it is answered as a question)."""
        from . import actions
        said = lambda what: {"text": ("Открываю " if ru else "Opening ") + what, "flash": True}
        site = actions.find_site(target)
        if site:
            actions.open_target(site)
            return said(re.sub(r"^https://(www\.)?", "", site))
        remembered = re.search(r"(?i)\b(?:page|link|site|article|video|tab|that|from|i saw|i was|i read|recipe)\b|"
                               r"(?:страниц|ссылк|сайт|стать|видео|которую|который|утром|вчера|рецепт)", target)
        if remembered and self.cfg.get("screen_memory"):
            hit = actions.find_remembered_link(target, self.memory, keywords, time_window) or self._guess_link(target)
            if hit:
                actions.open_target(hit["url"])
                return {"text": ("Открываю: " if ru else "Opening: ") + hit["title"][:80] + "\n" + hit["url"],
                        "flash": False}
        app = actions.find_app(target) or actions.WEB_APPS.get(actions._norm(target))
        if app:
            actions.open_target(app)
            return said(os.path.splitext(os.path.basename(app))[0] if os.path.isabs(app) else target)
        if remembered:
            return ("Не нашёл эту страницу в памяти экрана." if ru else "I couldn't find that page in your screen memory.") + \
                ("" if self.cfg.get("screen_memory") else (" (Память экрана выключена.)" if ru else " (Screen memory is off.)"))
        return None

    def _guess_link(self, target):
        """Words did not match (e.g. a Russian request, an English page title): let the model pick one of the
        pages seen in the asked period (or the last 3 days). Opening is harmless; the card shows which page."""
        since, until, _ = time_window(target)
        pages, seen = [], set()
        for r in self.memory.recent(minutes=(time.time() - (since or time.time() - 3 * 86400)) / 60, limit=2000):
            mt = re.match(r"URL: (https?://\S+)", r["text"])
            if not mt or (until and r["ts"] > until) or mt.group(1) in seen:
                continue
            seen.add(mt.group(1))
            pages.append({"ts": r["ts"], "app": r["app"], "title": r["title"], "url": mt.group(1)})
            if len(pages) >= 40:
                break
        if not pages or not self.ready():
            return None
        listing = "\n".join(f"{i}. {_fmt_time(p['ts'])} · {p['title'][:100]} · {p['url'][:80]}" for i, p in enumerate(pages, 1))
        try:
            out = self._chat([{"role": "user", "content":
                               f"Pages the user saw:\n{listing}\n\nThe user wants to open: \"{target}\".\n"
                               "The request and the titles may be in different languages: compare meanings. "
                               "Reply with only the number of the matching page, or 0 if none matches."}], 8)
        except Exception:
            return None
        mm = re.search(r"\d+", out)
        i = int(mm.group()) if mm else 0
        return pages[i - 1] if 1 <= i <= len(pages) else None

    def draft(self, request, window=None, whole_window=None):
        """Write a reply/draft from what is on screen. Shown on the card; goes in only when you press Insert."""
        if not self.ready():
            return f"Ask mode needs the model {self.model} in your Ollama."
        screen = ""
        try:
            got = whole_window() if whole_window else None
            screen = (got or {}).get("text", "") if isinstance(got, dict) else (got or "")
        except Exception as e:
            log.debug("whole window text: %s", e)
        box = (window or {}).get("value", "") if window else ""
        parts = []
        if screen.strip():
            parts.append("SCREEN:\n" + screen.strip()[-5000:])
        if box.strip() and box.strip() not in screen:
            parts.append("THE BOX THEY ARE TYPING IN:\n" + box.strip()[-1500:])
        notes = read_notes()
        if notes:
            parts.append("ABOUT THE USER:\n" + "\n".join("- " + n for n in notes)[-1500:])
        parts.append("REQUEST: " + request)
        t = time.time()
        out = self._chat([{"role": "system", "content": DRAFT_SYSTEM}, {"role": "user", "content": "\n\n".join(parts)}],
                         num_predict=700)
        out = re.sub(r'^(?:sure|okay|here(?:\'s| is)[^\n]*?:)\s*', "", out, flags=re.I).strip().strip('"“”')
        log.info("Ask mode: draft in %.1fs (%d chars of screen)", time.time() - t, len(screen))
        return {"text": out, "draft": True}

    def _guess_note(self, what):
        """Which note the request most likely means (notes may be in another language). Never deletes."""
        notes = read_notes()
        if not notes or not self.ready():
            return ""
        listing = "\n".join(f"{i}. {n}" for i, n in enumerate(notes, 1))
        try:
            out = self._chat([{"role": "user", "content":
                               f"Notes:\n{listing}\n\nThe user wants to delete the note about: \"{what}\".\n"
                               "The request and the notes may be in different languages (English/Russian): compare "
                               "meanings, not words. Reply with only the number of that note, or 0 if none is about it."}], 8)
        except Exception:
            return ""
        m = re.search(r"\d+", out)
        i = int(m.group()) if m else 0
        return notes[i - 1] if 1 <= i <= len(notes) else ""

    def _chat(self, messages, num_predict=400, num_ctx=8192):
        from . import sources
        if sources.external(self.cfg, "ask"):
            src = sources.Source(sources.spec(self.cfg, "ask"))
            return src.chat(messages, max_tokens=num_predict, temperature=0.2, num_ctx=num_ctx, timeout=180)["content"]
        if self.llm.warmup.running != self.runs:
            self.llm.warmup.cancel()                 # your question goes before background work
        body = {"model": self.runs, "stream": False, "think": False,
                "keep_alive": self.cfg.get("ask_keep_alive", "30s"), "messages": messages,
                "options": {"temperature": 0.2, "num_ctx": num_ctx, "num_predict": num_predict}}
        if self.llm.user_models_on_gpu() and self.cfg.get("ask_cpu_when_user_models", False):
            body["options"]["num_gpu"] = 0
        r = requests.post(self.llm.url + "/api/chat", json=body, timeout=180)
        if r.status_code == 400:
            body.pop("think")
            r = requests.post(self.llm.url + "/api/chat", json=body, timeout=180)
        r.raise_for_status()
        return re.sub(r"(?s)<think>.*?</think>", "", r.json()["message"]["content"]).strip()

    def ask(self, question, window=None):
        if not self.ready():
            return (f"Ask mode needs the model {self.model} in your Ollama "
                    f"(or set ask_model in data/config.json to one you have).")
        ctx = build_context(question, self.memory if self.cfg.get("screen_memory") else None, window)
        now = datetime.datetime.now().strftime("%A %d %B %Y, %H:%M")
        user = (ctx + "\n\n" if ctx else "(Screen memory is off or empty.)\n\n") + f"NOW: {now}\nQUESTION: {question}"
        users_on_gpu = self.llm.user_models_on_gpu()
        t = time.time()
        out = self._chat([{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}])
        log.info("Ask mode: answered in %.1fs (%d chars of context%s)", time.time() - t, len(ctx),
                 f", guest: {', '.join(users_on_gpu)}" if users_on_gpu else "")
        return out
