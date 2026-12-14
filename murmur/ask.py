"""Ask mode (Murmur Light's agent): start a dictation with "Murmur, ..." and it answers instead of typing.

- Answers from your screen memory (what you saw, with times and apps), the window you are in,
  and data/agent/USER.md (things you told it about yourself).
- Runs your own local model (default qwen3.5:9b) on Murmur's PRIVATE Ollama server: never on your
  server, so it can never unload your models. The model file is hard-linked from your Ollama folder
  (no download, no extra disk). It only uses free VRAM and unloads ~30 s after answering.
- Read-only: it answers. Anything it could do (open a link, insert text) is a button you click.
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
          r"покажи|скажи|расскажи)\b")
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
- CURRENT WINDOW: what is on screen right now.
- ABOUT THE USER: notes the user approved.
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


def keywords(question):
    words = re.findall(r"[\w.+#-]+", question)
    out = []
    for w in words:
        k = w.lower().strip(".-")
        if len(k) < 2 or k in STOP or k.isdigit() and len(k) < 3:
            continue
        out.append(_stem(k))
    return list(dict.fromkeys(out))[:10]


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
    about = os.path.join(DATA, "agent", "USER.md")
    if os.path.exists(about):
        try:
            parts.append("ABOUT THE USER:\n" + open(about, encoding="utf-8").read()[:1500])
        except Exception:
            pass
    text = "\n\n".join(parts)
    if len(text) > budget:                               # keep the start (best matches) and the end (window)
        text = text[:budget - 1500] + "\n…\n" + text[-1500:]
    return text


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
    man = json.load(open(src_man, encoding="utf-8"))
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


class Asker:
    def __init__(self, cfg, llm, memory):
        self.cfg, self.llm, self.memory = cfg, llm, memory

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

    def ready(self):
        self.llm.ensure_server()
        return link_user_model(self.model, self.llm.models_dir)

    def ask(self, question, window=None):
        if not self.ready():
            return (f"Ask mode needs the model {self.model} in your Ollama "
                    f"(or set ask_model in data/config.json to one you have).")
        ctx = build_context(question, self.memory if self.cfg.get("screen_memory") else None, window)
        now = datetime.datetime.now().strftime("%A %d %B %Y, %H:%M")
        user = (ctx + "\n\n" if ctx else "(Screen memory is off or empty.)\n\n") + f"NOW: {now}\nQUESTION: {question}"
        users_on_gpu = self.llm.user_models_on_gpu()
        body = {"model": self.model, "stream": False, "think": False,
                "keep_alive": self.cfg.get("ask_keep_alive", "30s"),
                "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
                "options": {"temperature": 0.2, "num_ctx": 8192, "num_predict": 400}}
        if users_on_gpu and self.cfg.get("ask_cpu_when_user_models", False):
            body["options"]["num_gpu"] = 0
        t = time.time()
        r = requests.post(self.llm.url + "/api/chat", json=body, timeout=180)
        if r.status_code == 400:
            body.pop("think")
            r = requests.post(self.llm.url + "/api/chat", json=body, timeout=180)
        r.raise_for_status()
        out = re.sub(r"(?s)<think>.*?</think>", "", r.json()["message"]["content"]).strip()
        log.info("Ask mode: answered in %.1fs (%d chars of context%s)", time.time() - t, len(ctx),
                 f", guest: {', '.join(users_on_gpu)}" if users_on_gpu else "")
        return out
