"""Full edition: an agent that chains Murmur's own tools with your local model (Hermes-style, but local and small).

"Murmur, open my physics homework and set a timer for 40 minutes"
"Murmur, what did Alice ask me today? reply to her that I'm in"
"Murmur, how much battery do I have, and pause the music"

Off by default (Hub > Settings > "Agent: chain actions"). The model only gets SAFE tools: opening things,
searching, timers, music/volume, finding files by name, reading the screen and screen memory, running your
skills. It cannot delete anything, send messages or type: text it writes goes on the card, and only goes
into an app when you press Insert. Files can only be opened if a file search in this same request found them.
"""
import datetime
import json
import logging
import os
import re
import time

import requests

log = logging.getLogger(__name__)

AGENT_SYSTEM = """You are Murmur, a voice assistant that runs on the user's own Windows PC.
You get the user's spoken request (it may have speech-recognition mistakes) plus, when available, what was on
their screen. Use the tools to do what they asked, then answer.
Rules:
- Do exactly what was asked, nothing more. Several requests in one sentence: do ALL of them, and answer EVERY
  question. When SCREEN MEMORY above already has the answer, use it; otherwise call search_memory.
- Facts about what the user saw or read come ONLY from SCREEN MEMORY / tool results. Never invent them.
  Titles starting with 🔊 are speech HEARD in a video, lesson or call playing on the PC.
- To open a file, call find_files first, then open_file with a path it returned.
- If the user asks you to write, reply, draft or translate something, call write_text with the finished text.
- Final answer: very short, in the user's language. Say what you did in a few words; no lists of tool names."""

TOOLS = [
    ("search_memory", "Search the text the user saw on screen (screen memory). Returns matching moments with time, app and text.",
     {"query": ("string", "a few keywords, any language"), "hours": ("number", "look back this many hours (optional)")}),
    ("read_screen", "Read the text of the window the user is looking at right now.", {}),
    ("open", "Open a website, an app, a folder, or a page the user saw before (e.g. 'YouTube', 'Telegram', 'downloads', "
             "'that Kubernetes page from this morning').", {"target": ("string", "what to open")}),
    ("web_search", "Open a Google search in the browser.", {"query": ("string", "search words")}),
    ("set_timer", "Set a reminder/timer that shows a card after some minutes.",
     {"minutes": ("number", "minutes from now"), "text": ("string", "what to remind about")}),
    ("list_reminders", "List the reminders that are set.", {}),
    ("media", "Control music/video and volume.",
     {"action": ("string", "one of: play_pause, next, previous, mute, volume_up, volume_down, set_volume"),
      "volume": ("number", "0-100, only for set_volume")}),
    ("find_files", "Find files and folders in the user's Desktop/Documents/Downloads/OneDrive by words in their NAME.",
     {"words": ("string", "words from the file name")}),
    ("open_file", "Open a file that find_files returned.", {"path": ("string", "full path from find_files")}),
    ("list_skills", "List the user's voice skills (their own shortcuts).", {}),
    ("run_skill", "Run one of the user's skills by name.", {"name": ("string", "skill name")}),
    ("system_status", "Current time and date, battery, free memory and disk space.", {}),
    ("write_text", "Give the user a text to insert (a reply, an email, a translation). It is shown on a card with an Insert button.",
     {"text": ("string", "the finished text")}),
]


def tool_schemas():
    out = []
    for name, desc, params in TOOLS:
        props = {k: {"type": t, "description": d} for k, (t, d) in params.items()}
        req = [k for k in params if "optional" not in params[k][1] and not (name == "media" and k == "volume")]
        out.append({"type": "function", "function": {"name": name, "description": desc,
                                                     "parameters": {"type": "object", "properties": props, "required": req}}})
    return out


class Agent:
    MAX_ROUNDS = 6

    def __init__(self, asker):
        self.asker = asker

    # ------------------------------------------------------------------ tools
    def _tools(self, whole_window):
        from . import actions
        a = self.asker
        st = self.state

        def search_memory(query="", hours=None):
            st["info"] = True
            if not a.cfg.get("screen_memory") or a.memory is None:
                return "Screen memory is off."
            since = time.time() - float(hours) * 3600 if hours else None
            from .ask import translit
            words = re.findall(r"\w+", query)
            words += [translit(w)[:max(3, len(translit(w)) - 1)] for w in words if re.search(r"[а-яё]", w, re.I)]
            hits = [h for h in a.memory.search(query, limit=8) if not since or h["ts"] >= since] or \
                a.memory.search_any(words, since or 0.0, limit=8)
            if not hits:
                return "Nothing found."
            from .ask import _fmt_time
            return "\n".join(f"[{_fmt_time(h['ts'])} · {h['app']} · {h['title'][:60]}] {h['snippet'][:400]}" for h in hits)

        def read_screen():
            st["info"] = True
            got = whole_window() if whole_window else ""
            text = got.get("text", "") if isinstance(got, dict) else (got or "")
            return (text or "No text readable in this window.")[-6000:]

        def open_(target=""):
            got = a.open(target, bool(re.search(r"[а-яё]", target, re.I)))
            if not got:
                return f"Couldn't find '{target}' to open."
            st["done"].append(("open", target))
            return got["text"] if isinstance(got, dict) else got

        def web_search(query=""):
            actions.open_target(actions.search_url(query))
            st["done"].append(("search", query))
            return "Opened the search."

        def set_timer(minutes=0, text=""):
            if a.reminders is None or not minutes:
                return "Reminders are unavailable."
            due = datetime.datetime.now() + datetime.timedelta(minutes=float(minutes))
            a.reminders.add(due, (text or "Timer").strip()[:200])
            st["done"].append(("timer", f"{due:%H:%M}"))
            return f"Reminder set for {due:%H:%M}."

        def list_reminders():
            st["info"] = True
            items = a.reminders.pending() if a.reminders else []
            return "\n".join(datetime.datetime.fromtimestamp(i["due"]).strftime("%d %b %H:%M") + " · " + i["what"]
                             for i in items) or "No reminders."

        def media(action="", volume=None):
            if action not in actions.VK and action != "set_volume":
                return "Unknown media action."
            actions.run_media(action, int(volume or 0) if action == "set_volume" else None)
            st["done"].append(("media", action))
            return "Done."

        def find_files(words=""):
            from .ask import STOP
            ws = [w for w in re.findall(r"\w+", words.lower()) if w not in STOP and len(w) >= 2]
            found = actions.find_files(ws)
            st["files"].update(found)
            return "\n".join(found) or "No files found."

        def open_file(path=""):
            if path not in st["files"]:
                return "Only files returned by find_files can be opened."
            actions.open_target(path)
            st["done"].append(("file", os.path.basename(path)))
            return "Opened."

        def list_skills():
            st["info"] = True
            from .skills import describe
            return "\n".join(f"{s['name']}: " + ", ".join(describe(x) for x in s["steps"]) for s in a.skills.load()) or "No skills."

        def run_skill(name=""):
            s = a.skills.find(name, cutoff=0.75)
            if not s:
                return "No skill with that name."
            a.skills.run(s)
            st["done"].append(("skill", s["name"]))
            return "Ran " + s["name"]

        def system_status():
            st["info"] = True
            import psutil
            out = [datetime.datetime.now().strftime("Now: %A %d %B %Y, %H:%M")]
            b = psutil.sensors_battery()
            if b:
                out.append(f"Battery: {b.percent:.0f}% ({'charging' if b.power_plugged else 'on battery'})")
            vm = psutil.virtual_memory()
            out.append(f"Free RAM: {vm.available / 1e9:.1f} of {vm.total / 1e9:.0f} GB")
            du = psutil.disk_usage(os.path.expanduser("~"))
            out.append(f"Free disk: {du.free / 1e9:.0f} GB")
            return "\n".join(out)

        def write_text(text=""):
            st["draft"] = text.strip()
            return "Shown to the user with an Insert button."

        return {"search_memory": search_memory, "read_screen": read_screen, "open": open_, "web_search": web_search,
                "set_timer": set_timer, "list_reminders": list_reminders, "media": media, "find_files": find_files,
                "open_file": open_file, "list_skills": list_skills, "run_skill": run_skill,
                "system_status": system_status, "write_text": write_text}

    # ------------------------------------------------------------------ loop
    def _call(self, messages):
        from . import sources
        a = self.asker
        if sources.external(a.cfg, "ask"):
            src = sources.Source(sources.spec(a.cfg, "ask"))
            return src.chat(messages, max_tokens=500, temperature=0.1, tools=tool_schemas(), num_ctx=8192, timeout=180)
        body = {"model": a.model, "stream": False, "think": False, "keep_alive": a.cfg.get("ask_keep_alive", "30s"),
                "messages": messages, "tools": tool_schemas(),
                "options": {"temperature": 0.1, "num_ctx": 8192, "num_predict": 500}}
        r = requests.post(a.llm.url + "/api/chat", json=body, timeout=180)
        if r.status_code == 400:
            body.pop("think")
            r = requests.post(a.llm.url + "/api/chat", json=body, timeout=180)
        r.raise_for_status()
        return r.json()["message"]

    def run(self, question, window=None, whole_window=None):
        from .ask import build_context
        a = self.asker
        if not a.ready():
            return f"The agent needs the model {a.model} in your Ollama (or set ask_model in data/config.json)."
        self.state = {"done": [], "files": set(), "draft": None, "info": False}
        tools = self._tools(whole_window)
        ctx = build_context(question, a.memory if a.cfg.get("screen_memory") else None, window, budget=5000)
        now = datetime.datetime.now().strftime("%A %d %B %Y, %H:%M")
        messages = [{"role": "system", "content": AGENT_SYSTEM},
                    {"role": "user", "content": (ctx + "\n\n" if ctx else "") + f"NOW: {now}\nREQUEST: {question}\n"
                                                    "(Do every action in the request AND answer every question in it.)"}]
        t, final, calls_made = time.time(), "", 0
        for _ in range(self.MAX_ROUNDS):
            msg = self._call(messages)
            messages.append({k: v for k, v in msg.items() if k in ("role", "content", "tool_calls")})
            calls = msg.get("tool_calls") or []
            if not calls:
                final = re.sub(r"(?s)<think>.*?</think>", "", msg.get("content") or "").strip()
                break
            for c in calls:
                fn = c.get("function", {})
                name, args = fn.get("name", ""), fn.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        args = {}
                calls_made += 1
                try:
                    impl = tools.get(name)
                    out = impl(**{k: v for k, v in args.items() if k in impl.__code__.co_varnames}) if impl else "Unknown tool."
                except Exception as e:
                    out = f"Tool failed: {e}"
                log.info("Agent tool: %s", name)
                messages.append({"role": "tool", "content": str(out)[:4000], "tool_name": name})
        asked = re.search(r"\?|\b(?:what|who|where|when|why|how|which|is|are|did|does|что|кто|где|когда|почему|как|какой|"
                          r"какая|сколько|ли|скажи|tell)\b", question, re.I)
        if asked and self.state["done"] and not self.state["info"] and len(final) < 70 and not self.state["draft"]:
            # small models often do the action and forget the question in the same sentence: ask once more
            messages.append({"role": "user", "content": "You did the actions. Now answer the QUESTION part of the request in "
                                                        "one or two sentences, in the request's language, using SCREEN MEMORY above "
                                                        "or search_memory. Do not repeat the actions."})
            for _ in range(2):
                msg = self._call(messages)
                calls = msg.get("tool_calls") or []
                if not calls:
                    extra = re.sub(r"(?s)<think>.*?</think>", "", msg.get("content") or "").strip()
                    final = (extra + "\n" + final).strip()
                    self.state["info"] = True
                    break
                messages.append({k: v for k, v in msg.items() if k in ("role", "content", "tool_calls")})
                for c in calls:
                    fn = c.get("function", {})
                    if fn.get("name") in ("search_memory", "read_screen", "system_status", "list_reminders", "list_skills"):
                        args = fn.get("arguments") or {}
                        args = json.loads(args) if isinstance(args, str) else args
                        impl = tools[fn["name"]]
                        out = impl(**{k: v for k, v in args.items() if k in impl.__code__.co_varnames})
                    else:
                        out = "Not now: only answer the question."
                    messages.append({"role": "tool", "content": str(out)[:4000], "tool_name": fn.get("name", "")})
        log.info("Agent: %d tool calls in %.1fs", calls_made, time.time() - t)
        if self.state["draft"]:
            return {"text": self.state["draft"], "draft": True}
        if not final:
            final = "Готово." if re.search(r"[а-яё]", question, re.I) else "Done."
        only_actions = self.state["done"] and not self.state["info"] and not asked and len(final) < 80
        return {"text": final, "flash": True} if only_actions else final
