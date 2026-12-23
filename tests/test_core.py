"""Murmur's regression tests. Run:  .venv\\Scripts\\python.exe -m unittest discover -s tests -v

Fast and offline (no microphone, no GPU, nothing opened on screen, nothing written to data/), except
`EditorLive`, which uses Murmur's private model server when it is running and is skipped otherwise.
"""
import copy
import datetime
import importlib
import json
import os
import pkgutil
import shutil
import sys
import tempfile
import threading
import time
import unittest
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import murmur  # noqa: E402
from murmur.config import DEFAULTS, Config  # noqa: E402


def offline_config(**over):
    """The default settings, never your own: tests don't read or write data/config.json."""
    c = Config.__new__(Config)
    c._lock = threading.RLock()
    c.data = copy.deepcopy(DEFAULTS)
    c.data.update(llm_enabled=False, screen_memory=False, keep_history=True)
    c.data.update(over)
    c.update = lambda **kw: c.data.update(kw)          # never write data/config.json from tests
    return c


class TempDir(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="murmur-test-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class Imports(unittest.TestCase):
    def test_every_module_imports(self):
        for m in pkgutil.iter_modules(murmur.__path__):
            if m.name == "__main__":                       # that one starts Murmur
                continue
            with self.subTest(module=m.name):
                importlib.import_module("murmur." + m.name)


class Cleanup(unittest.TestCase):
    def setUp(self):
        from murmur.cleanup import Cleaner, LLM
        self.cfg = offline_config(dictation_mode="everyday")
        self.cl = Cleaner(self.cfg, LLM(self.cfg))

    def test_dictation_after_dictation_with_window_context(self):
        """The 2026-12-14 bug: hotwords() crashed after a dictation that had window context."""
        ctx = {"app": "claude.exe", "title": "", "context": {"value": "Fix saveSettings in user_config.json"}}
        self.cl.hotwords()
        out1, _ = self.cl.process("um so the save settings function is broken", ctx)
        hw = self.cl.hotwords()
        out2, _ = self.cl.process("and then we test it again", ctx)
        self.assertTrue(out1 and out2)
        self.assertIn("Murmur", hw or "")

    def test_fillers_removed_offline(self):
        out, info = self.cl.process("um so I think uh we should meet at five", {"app": "x.exe", "title": ""})
        self.assertNotIn("um ", out.lower() + " ")
        self.assertIn("meet", out)

    def test_no_trailing_space_default(self):
        self.assertFalse(Config.__module__ and __import__("murmur.config", fromlist=["DEFAULTS"]).DEFAULTS
                         .get("add_trailing_space"))

    def test_kept_share(self):
        from murmur.cleanup import kept_share
        said = "please make the indicator smaller and move it to the top right corner of the screen"
        self.assertGreaterEqual(kept_share("Make the indicator smaller and move it to the top-right corner of the screen.", said), 0.67)
        self.assertLess(kept_share("Decide whether to use Linux.", said), 0.5)

    def test_context_terms_and_sound_alike(self):
        from murmur.cleanup import context_terms, relevant_terms
        terms = context_terms({"value": "Bug in saveSettings(): KeyError from user_config.json when Kubernetes restarts"})
        for t in ("saveSettings", "KeyError", "user_config.json", "Kubernetes"):
            self.assertIn(t, terms)
        self.assertIn("Kubernetes", relevant_terms(terms, "when cuba netties restarts the pod"))
        self.assertEqual(relevant_terms(terms, "we went to the market and bought some bread"), [])


class WakeWord(unittest.TestCase):
    def test_asks(self):
        from murmur.ask import Asker
        for t in ["Murmur, what was the link I saw?", "Hey Murmur what time is it", "Мурмур, во сколько контрольная?",
                  "Murmur what was I doing", "Murmur open YouTube", "Мурмур открой телеграм", "Murmur. Summarize this page",
                  "Murmur, reply that I'll be late", "murmur, google weather"]:
            with self.subTest(t=t):
                self.assertTrue(Asker.wake(t))

    def test_normal_sentences_are_typed(self):
        from murmur.ask import Asker
        for t in ["Murmur is a great app", "I was murmuring something", "Murmur team is great", "Мурмур работает отлично",
                  "okay murmur.", "The murmur of the river was loud"]:
            with self.subTest(t=t):
                self.assertIsNone(Asker.wake(t))


class AskParsing(unittest.TestCase):
    def test_keywords_skip_question_and_time_words(self):
        from murmur.ask import keywords
        self.assertEqual(keywords("what was that Kubernetes page I saw this morning?"), ["kubernete"])
        self.assertIn("контрольн", keywords("когда контрольная по физике"))

    def test_time_windows(self):
        from murmur.ask import time_window
        now = datetime.datetime(2026, 12, 15, 15, 0)
        s, u, label = time_window("what did I see this morning", now)
        self.assertEqual((datetime.datetime.fromtimestamp(s).hour, datetime.datetime.fromtimestamp(u).hour), (5, 12))
        s, u, label = time_window("что я смотрел вчера вечером", now)
        self.assertEqual(label, "yesterday evening")
        self.assertEqual(time_window("what is the capital of France", now), (0.0, None, ""))

    def test_intents(self):
        from murmur.ask import OPEN, SEARCH, WRITE
        self.assertEqual(OPEN.match("open YouTube").group(2), "YouTube")
        self.assertEqual(OPEN.match("открой телеграм").group(2), "телеграм")
        self.assertEqual(SEARCH.match("google how to center a div").group(1), "how to center a div")
        self.assertTrue(WRITE.match("reply that I'll be late"))
        self.assertTrue(WRITE.match("ответь что я не смогу"))
        self.assertFalse(WRITE.match("what did she write"))


class Notes(TempDir):
    def setUp(self):
        super().setUp()
        from murmur import ask
        self.ask = ask
        self.old = ask.NOTES_PATH
        ask.NOTES_PATH = os.path.join(self.tmp, "USER.md")

    def tearDown(self):
        self.ask.NOTES_PATH = self.old
        super().tearDown()

    def test_remember_and_forget(self):
        a = self.ask
        a.remember("I call Counter-Strike 2 just CS2")
        a.remember("I prefer short answers without emojis")
        self.assertEqual(len(a.read_notes()), 2)
        self.assertEqual(a.forget("the emoji one"), "I prefer short answers without emojis.")
        self.assertEqual(a.forget("my cat"), "")                   # unclear -> nothing deleted
        self.assertEqual(a.read_notes(), ["I call Counter-Strike 2 just CS2."])

    def test_unclear_forget_needs_a_click(self):
        a = self.ask
        a.write_notes(["Моя контрольная по физике каждую пятницу.", "My friend's name is Alice."])
        asker = a.Asker(offline_config(), None, None)
        asker._guess_note = lambda what: "My friend's name is Alice."
        r = asker.handle("забудь про подругу")
        self.assertIsInstance(r, dict)                              # a card with a Forget button
        self.assertEqual(len(a.read_notes()), 2)                    # nothing deleted yet
        r["action"][1]()
        self.assertEqual(a.read_notes(), ["Моя контрольная по физике каждую пятницу."])


class ScreenMemory(TempDir):
    def setUp(self):
        super().setUp()
        from murmur import memory
        self.memory = memory
        self.m = memory.ScreenMemory(offline_config(screen_memory=True))
        self.m.dir, self.m.path = self.tmp, os.path.join(self.tmp, "memory.db")

    def tearDown(self):
        if self.m._db:
            self.m._db.close()
        super().tearDown()

    def test_store_search_links_prune(self):
        m = self.m
        m._store("chrome.exe", "Kubernetes probes - Google Chrome", "URL: https://kubernetes.io/docs/x\nliveness probes restart pods")
        m._store("telegram.exe", "Класс 10Б", "Завтра контрольная по физике в 9:00")
        self.assertEqual(len(m.search("kube probe")), 1)
        self.assertEqual(len(m.search("физике")), 1)
        self.assertEqual(m.find_links(["kubernet"])[0]["url"], "https://kubernetes.io/docs/x")
        self.assertEqual(m.find_links(["физик"]), [])               # no URL line -> not a link
        m.cfg.data["memory_days"] = 0.00001
        time.sleep(1.1)
        m.prune()
        self.assertEqual(m.stats()["entries"], 0)

    def test_private_windows_skipped(self):
        ex = self.m._excluded
        self.assertTrue(ex("chrome.exe", "New Incognito Tab - Google Chrome"))
        self.assertTrue(ex("msedge.exe", "InPrivate - Microsoft Edge"))
        self.assertTrue(ex("bitwarden.exe", "Vault"))
        self.assertTrue(ex("chrome.exe", "Вход в Сбербанк Онлайн"))
        self.assertFalse(ex("chrome.exe", "YouTube - Google Chrome"))


class Actions(unittest.TestCase):
    def test_sites(self):
        from murmur.actions import find_site
        self.assertEqual(find_site("YouTube"), "https://www.youtube.com")
        self.assertEqual(find_site("ютуб"), "https://www.youtube.com")
        self.assertEqual(find_site("github dot com"), "https://github.com")
        self.assertIsNone(find_site("my homework folder"))

    def test_apps(self):
        from murmur.actions import find_app
        self.assertEqual(find_app("calculator"), "calc.exe")
        self.assertEqual(find_app("калькулятор"), "calc.exe")
        self.assertTrue(find_app("downloads").endswith("Downloads"))
        self.assertIsNone(find_app("zzqx unknown app"))


class OcrFixes(unittest.TestCase):
    def test_lookalikes_and_digits(self):
        from murmur.ocr import fix_lookalikes as f
        cases = {"Murmur 0CR test": "Murmur OCR test",
                 "Alice: are yoи coming to the physics olympiad tomorrow?": "Alice: are you coming to the physics olympiad tomorrow?",
                 "Bob: l'm in. Bring the 011amaClient notes too.": "Bob: I'm in. Bring the OllamaClient notes too.",
                 "RTX 5060 vs 4060: 22% faster at 1440р": "RTX 5060 vs 4060: 22% faster at 1440p",
                 "CS2 and Qwen2.5 v10 on the 1st day, 10x faster, 144hz": "CS2 and Qwen2.5 v10 on the 1st day, 10x faster, 144hz",
                 "Начало в 9:00, кабинет 214. Не забудь калькулятор!": "Начало в 9:00, кабинет 214. Не забудь калькулятор!",
                 "Скачай Ollama и запусти qwen3.5": "Скачай Ollama и запусти qwen3.5"}
        for raw, want in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(f(raw), want)


class Reminders(TempDir):
    def setUp(self):
        super().setUp()
        import murmur.reminders as R
        self.R = R
        self.old = R.PATH
        R.PATH = os.path.join(self.tmp, "reminders.json")
        self.fired = []

    def tearDown(self):
        self.R.PATH = self.old
        super().tearDown()

    def test_parse(self):
        now = datetime.datetime(2026, 12, 15, 15, 0)
        cases = {"remind me in 10 minutes to call mom": ("15:10", "Call mom"),
                 "remind me at 7 to feed the cat": ("19:00", "Feed the cat"),
                 "remind me tomorrow at 8 to take the charger": ("16 08:00", "Take the charger"),
                 "set a timer for 5 minutes": ("15:05", "Timer (5 min)"),
                 "timer 30 seconds": ("15:00:30", "Timer (30 s)"),
                 "напомни через 20 минут выключить духовку": ("15:20", "Выключить духовку"),
                 "напомни в 7 вечера позвонить Борису": ("19:00", "Позвонить Борису"),
                 "поставь таймер на 5 минут": ("15:05", "Таймер (5 мин)")}
        for said, (when, what) in cases.items():
            with self.subTest(said=said):
                due, got, _ = self.R.parse(said, now)
                fmt = "%d %H:%M" if " " in when else ("%H:%M:%S" if when.count(":") == 2 else "%H:%M")
                self.assertEqual((due.strftime(fmt), got), (when, what))
        self.assertIsNone(self.R.parse("remind me what Alice said", now))

    def test_fires_and_survives_restart(self):
        r = self.R.Reminders(self.fired.append)
        r.add(datetime.datetime.now() + datetime.timedelta(seconds=1), "Stretch")
        time.sleep(1.8)
        self.assertEqual(self.fired, ["Stretch"])
        self.assertEqual(r.pending(), [])
        r.add(datetime.datetime.now() - datetime.timedelta(minutes=10), "Missed one")   # came due while off
        r.stop()
        r2 = self.R.Reminders(self.fired.append)
        r2.start()
        time.sleep(1.0)
        self.assertTrue(self.fired[-1].startswith("Missed one") and "Murmur was off" in self.fired[-1])

    def test_ask_set_list_cancel(self):
        from murmur.ask import Asker
        r = self.R.Reminders(self.fired.append)
        a = Asker(offline_config(), None, None, r)
        self.assertIn("Call mom", a.handle("remind me in 10 minutes to call mom")["text"])
        self.assertIn("Позвонить маме", a.handle("напомни через час позвонить маме")["text"])
        self.assertEqual(len(r.pending()), 2)
        self.assertIn("Call mom", a.handle("what reminders do I have"))
        self.assertIn("Позвонить маме", a.handle("cancel the last reminder")["text"])
        self.assertEqual(len(r.pending()), 1)
        self.assertIn("Say when", a.handle("remind me to call mom"))
        self.assertIsNone(a._reminder("remind me what Alice said", False))
        r.stop()

    def test_ids_never_repeat(self):                     # two set in the same clock tick
        r = self.R.Reminders(self.fired.append)
        later = datetime.datetime.now() + datetime.timedelta(hours=1)
        orig = self.R.time.time
        self.R.time.time = lambda: 1000.0
        try:
            ids = [r.add(later, f"Reminder {n}")["id"] for n in range(3)]
        finally:
            self.R.time.time = orig
            r.stop()
        self.assertEqual(len(set(ids)), 3)
        self.assertEqual(ids, sorted(ids, key=float))


class SkillsAndActions(TempDir):
    def setUp(self):
        super().setUp()
        import murmur.skills as S
        import murmur.reminders as R
        import murmur.actions as A
        self.S, self.R, self.A = S, R, A
        self.old = (S.PATH, R.PATH, A.open_target, A.run_media, A.find_app)
        self.roots = list(A.FILE_ROOTS)
        S.PATH = os.path.join(self.tmp, "skills.json")
        R.PATH = os.path.join(self.tmp, "reminders.json")
        self.opened, self.media = [], []
        A.open_target = self.opened.append                       # nothing opens on screen in tests
        A.run_media = lambda a, v=None: self.media.append((a, v))
        A.find_app = lambda t: {"steam": "steam.lnk", "telegram": "telegram.lnk"}.get(t.lower())

    def tearDown(self):
        self.S.PATH, self.R.PATH, self.A.open_target, self.A.run_media, self.A.find_app = self.old
        self.A.FILE_ROOTS[:] = self.roots
        super().tearDown()

    def test_media_phrases(self):
        m = self.A.media_command
        self.assertEqual(m("pause the music"), ("play_pause", None))
        self.assertEqual(m("следующая песня"), ("next", None))
        self.assertEqual(m("громкость на 40"), ("set_volume", 40))
        self.assertEqual(m("turn the volume to 30"), ("set_volume", 30))
        for not_media in ("play despacito", "next week plans", "turn down for what"):
            self.assertIsNone(m(not_media))

    def test_teach_save_run_delete(self):
        from murmur.ask import Asker
        r = self.R.Reminders(lambda t: None)
        a = Asker(offline_config(), None, None, r)
        card = a.handle("When I say study mode, open Notion and YouTube and set a timer for 25 minutes.")
        self.assertIn("1. Open Notion", card["text"])
        self.assertIn("Timer 25 min", card["text"])
        self.assertEqual(self.S.Skills().load(), [])             # nothing saved before Save is pressed
        card["action"][1]()
        out = a.handle("study mode")
        self.assertEqual(self.opened, ["https://www.notion.so", "https://www.youtube.com"])
        self.assertEqual(len(r.pending()), 1)
        self.assertTrue(out["flash"])
        card = a.handle("Когда я скажу «игровой режим», открой Steam и Discord")
        card["action"][1]()
        a.handle("игровой режим.")
        self.assertEqual(self.opened[-2:], ["steam.lnk", "https://discord.com/app"])
        self.assertIn("study mode", a.handle("what skills do I have"))
        a.handle("delete the skill study mode")
        self.assertEqual([s["name"] for s in self.S.Skills().load()], ["игровой режим"])
        self.assertIsNone(a._skill("what time is my exam", False))
        r.stop()

    def test_media_and_files_in_ask(self):
        from murmur.ask import Asker
        a = Asker(offline_config(), None, None, None)
        self.assertTrue(a.handle("pause the music")["flash"])
        self.assertEqual(self.media, [("play_pause", None)])
        os.makedirs(os.path.join(self.tmp, "school"))
        for n in ("Physics homework 3.docx", "history_presentation.pptx", "notes.txt"):
            open(os.path.join(self.tmp, "school", n), "w").close()
        self.A.FILE_ROOTS[:] = [self.tmp]
        card = a.handle("find my physics homework")
        self.assertIn("Physics homework 3.docx", card["text"])
        card["action"][0][1]()
        self.assertTrue(self.opened[-1].endswith("Physics homework 3.docx"))
        self.assertIn("history_presentation", a.handle("найди презентацию history")["text"])
        self.assertIsNone(a._find_files("where is Alice going", False))


class AgentLoop(SkillsAndActions):
    """The tool loop with a scripted stand-in for the model (no Ollama needed)."""
    def agent(self, script):
        from murmur.agent import Agent
        from murmur.ask import Asker
        cfg = offline_config()
        asker = Asker(cfg, None, None, None)
        asker.ready = lambda: True
        ag = Agent(asker)
        replies = iter(script)
        self.sent = []

        def fake_call(messages):
            self.sent.append([dict(m) for m in messages])
            return next(replies)
        ag._call = fake_call
        return ag

    @staticmethod
    def call(name, **args):
        return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": args}}]}

    def test_files_only_from_search(self):
        os.makedirs(os.path.join(self.tmp, "school"))
        path = os.path.join(self.tmp, "school", "Physics homework.docx")
        open(path, "w").close()
        self.A.FILE_ROOTS[:] = [self.tmp]
        ag = self.agent([self.call("open_file", path=r"C:\Windows\System32\cmd.exe"),
                         self.call("find_files", words="physics homework"),
                         self.call("open_file", path=path),
                         {"role": "assistant", "content": "Opened your homework."}])
        out = ag.run("open my physics homework")
        self.assertEqual(self.opened, [path])                         # cmd.exe was refused
        tool_msgs = [m["content"] for m in self.sent[-1] if m["role"] == "tool"]
        self.assertIn("Only files returned by find_files", tool_msgs[0])
        self.assertEqual(out, {"text": "Opened your homework.", "flash": True})

    def test_draft_goes_to_card(self):
        ag = self.agent([self.call("write_text", text="I'll send it tonight."),
                         {"role": "assistant", "content": "Done."}])
        self.assertEqual(ag.run("reply that I'll send it tonight"), {"text": "I'll send it tonight.", "draft": True})

    def test_forgotten_question_gets_answered(self):
        ag = self.agent([self.call("media", action="next"),
                         {"role": "assistant", "content": "Включил следующую песню."},
                         {"role": "assistant", "content": "Алиса спросила про олимпиаду."}])
        out = ag.run("что спросила Алиса? и включи следующую песню")
        self.assertEqual(self.media, [("next", None)])
        self.assertTrue(isinstance(out, str) and out.startswith("Алиса спросила") and "песню" in out)

    def test_unknown_tool_and_bad_args(self):
        ag = self.agent([self.call("delete_everything"), self.call("media", action="explode"),
                         {"role": "assistant", "content": "Sorry."}])
        self.assertEqual(ag.run("do something weird"), "Sorry.")
        self.assertEqual(self.media, [])


class FullEdition(TempDir):
    def setUp(self):
        super().setUp()
        from murmur import memory
        self.cfg = offline_config()
        self.cfg.data.update(screen_memory=True, memory_screenshots=True, frames_ocr=False)
        self.m = memory.ScreenMemory(self.cfg)
        self.m.dir, self.m.path = self.tmp, os.path.join(self.tmp, "m.db")

    def tearDown(self):
        if self.m._db:
            self.m._db.close()
        super().tearDown()

    def test_frames_timeline_delete(self):
        from PIL import Image
        from murmur import timeline
        base = time.time() - 3600
        for k in range(5):
            self.m._save_frame(Image.new("RGB", (800, 450), (k * 40, 30, 30)), "chrome.exe", f"page {k}", base + k * 60)
        self.m._store("chrome.exe", "page 2", "the physics olympiad is on friday", base + 121)
        self.m._store("chrome.exe", "🔊 Lesson", "the test is moved to thursday", base + 200)
        day = datetime.date.fromtimestamp(base)
        items = timeline.day_items(self.m, day) if day == datetime.date.fromtimestamp(base + 300) else []
        if items:
            self.assertEqual(sum(1 for x in items if x["kind"] == "frame"), 5)
            self.assertEqual([x["title"] for x in items if x["kind"] == "text"], ["🔊 Lesson"])   # the rest is on screenshots
        self.assertTrue(all(os.path.exists(f["path"]) for f in self.m.frames(base - 1, base + 400)))
        self.assertEqual(self.m.stats()["frames"], 5)
        self.m.delete_range(base + 50, base + 130)                  # frames 1 and 2 + the text entry
        left = self.m.frames(base - 1, base + 400)
        self.assertEqual([f["title"] for f in left], ["page 0", "page 3", "page 4"])
        self.assertEqual(len(os.listdir(os.path.join(self.tmp, "frames", day.isoformat()))), 3)
        self.assertEqual(self.m.search("olympiad"), [])

    def test_frames_size_cap(self):
        from PIL import Image
        import random
        self.cfg.data.update(frames_max_gb=0.0002)                    # 200 KB
        for k in range(12):
            noise = Image.frombytes("RGB", (300, 200), bytes(random.getrandbits(8) for _ in range(300 * 200 * 3)))
            self.m._save_frame(noise, "x.exe", f"n{k}", time.time() - 100 + k)
        self.m.prune()
        size = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(self.m.frames_dir) for f in fs)
        self.assertLessEqual(size, 200_000)
        self.assertEqual(len(self.m.frames(0, time.time() + 10)), sum(len(fs) for _, _, fs in os.walk(self.m.frames_dir)))

    def test_chunker(self):
        import numpy as np
        from murmur.listen import Chunker
        c = Chunker(self.cfg)
        loud, quiet = np.full(8000, 0.05, np.float32), np.zeros(8000, np.float32)
        out = [c.feed(b, lambda: ("chrome.exe", "Lesson")) for b in [quiet] * 2 + [loud] * 8 + [quiet] * 3]
        got = [o for o in out if o]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0][1], ("chrome.exe", "Lesson"))
        self.assertAlmostEqual(len(got[0][2]) / 16000, 5.5)          # 4 s of sound + 1.5 s pause
        short = [c.feed(b) for b in [loud] * 4 + [quiet] * 3]          # 2 s of sound: dropped
        self.assertFalse(any(short))
        long = [c.feed(b, lambda: ("a", "b")) for b in [loud] * 70]     # cut at 30 s
        self.assertEqual(sum(1 for o in long if o), 1)

    def test_edition_and_timeline_voice(self):
        from murmur.config import apply_edition, edition
        from murmur.ask import Asker
        self.cfg.data.update(memory_screenshots=False, agent_tools=False)
        self.assertEqual(edition(self.cfg), "light")
        self.cfg.update = lambda **kw: self.cfg.data.update(kw)       # never writes data/config.json
        apply_edition(self.cfg, "full")
        self.assertEqual(edition(self.cfg), "full")
        self.assertFalse(self.cfg.get("audio_memory"))                # audio stays its own opt-in
        apply_edition(self.cfg, "light")
        self.assertEqual(edition(self.cfg), "light")
        a = Asker.__new__(Asker)
        now = datetime.datetime.now()
        at = datetime.datetime.fromtimestamp(a._timeline("what was I doing 20 minutes ago", False)["timeline"])
        self.assertLess(abs((now - at).total_seconds() - 1200), 5)
        self.assertIsNone(a._timeline("what time is it", False))


class Suggestions(unittest.TestCase):
    def test_suggest_terms(self):
        from murmur.history import suggest_terms
        said = ["I talked to Alice about OllamaClient today.", "Alice said the CS2 match is at 5.",
                "Tell Alice and Bob that OllamaClient works.", "Bob plays CS2 with me.",
                "Bob, the Thursday plan is fine. And I like Google.", "we use ollamaclient sometimes",
                "The CS2 update is out. OK.", "OK then.", "OK sure."]
        got = suggest_terms([{"text": t} for t in said], ["Murmur"])
        self.assertEqual(got, ["Alice", "CS2", "Bob"])
        self.assertEqual(suggest_terms([{"text": t} for t in said], ["alice"], {"cs too": "CS2"}), ["Bob"])


class ModulesAndApp(TempDir):
    """The main app: modules switch their dependencies, and the local API needs its token."""
    def test_module_dependencies(self):
        from murmur import modules
        c = offline_config(screen_memory=False, memory_screenshots=False, read_hidden_text=False, audio_memory=False)
        modules.set_on(c, "timeline", True)                  # needs Screen memory
        self.assertTrue(c.get("screen_memory") and c.get("memory_screenshots"))
        self.assertTrue(modules.is_on(c, modules.module("timeline")))
        modules.set_on(c, "ocr", True)
        modules.set_on(c, "screen_text", False)              # stops everything built on it
        self.assertFalse(any(c.get(k) for k in ("screen_memory", "memory_screenshots", "read_hidden_text", "audio_memory")))
        self.assertTrue(modules.is_on(c, modules.module("dictation")))     # core, always on

    def test_start_empty_and_deep_dependencies(self):
        from murmur import modules
        c = offline_config()
        modules.apply_setup(c, [])
        self.assertEqual([m["id"] for m in modules.MODULES if modules.is_on(c, m)], [])
        self.assertFalse(c.get("voice_enabled"))
        modules.set_on(c, "agent", True)                     # agent -> ask -> dictation
        self.assertEqual({m["id"] for m in modules.MODULES if modules.is_on(c, m)}, {"dictation", "ask", "agent"})
        modules.set_on(c, "dictation", False)                # everything built on it goes too
        self.assertEqual([m["id"] for m in modules.MODULES if modules.is_on(c, m)], [])
        self.assertEqual(modules.models_for(["dictation", "audio", "agent"]), ["whisper", "ask_model"])

    def test_installer_jobs(self):
        from murmur import installer
        ins = installer.Installer(ctl=None)
        ran, done = [], threading.Event()

        def fake(model):
            ins._set(model, done=5, total=10)
            ran.append(model)
        ins._whisper = fake
        ins.install("whisper", then=done.set)
        self.assertTrue(done.wait(5))
        self.assertEqual(ran, ["whisper"])
        self.assertEqual(ins.status()["whisper"]["state"], "done")

        def broken(model):
            raise RuntimeError("no internet")
        ins._editor = broken
        ins.install("editor", then=lambda: ran.append("never"))
        for _ in range(50):
            if ins.status()["editor"]["state"] != "running":
                break
            time.sleep(0.05)
        self.assertEqual(ins.status()["editor"]["state"], "error")
        self.assertIn("no internet", ins.status()["editor"]["error"])
        self.assertNotIn("never", ran)

    def test_pull_progress(self):
        import json as _json
        from murmur.installer import pull_progress
        lines = [_json.dumps(x).encode() for x in [
            {"status": "pulling manifest"},
            {"status": "pulling a", "digest": "a", "total": 100, "completed": 40},
            {"status": "pulling b", "digest": "b", "total": 50, "completed": 50},
            {"status": "pulling a", "digest": "a", "total": 100, "completed": 100}, {"status": "success"}]]
        got = list(pull_progress(lines))
        self.assertEqual(got[-1][:2], (150, 150))
        self.assertEqual(got[1][:2], (40, 100))
        with self.assertRaises(RuntimeError):
            list(pull_progress([b'{"error": "model not found"}']))

    def test_recommend_fits_hardware(self):
        from murmur import modules
        strong = modules.recommend({"gpu": "RTX", "vram_gb": 8, "ram_gb": 16})
        small = modules.recommend({"gpu": "GTX", "vram_gb": 4, "ram_gb": 8})
        cpu = modules.recommend({"gpu": None, "vram_gb": 0, "ram_gb": 8})
        self.assertEqual(strong["editor"], "murmur-editor-v3-15b")
        self.assertEqual(small["editor"], "murmur-editor-s05v4-soup-taught")
        self.assertNotIn("screen_text", cpu["modules"])
        for m in strong["modules"] + cpu["modules"]:
            modules.module(m)                                # every id exists

    def test_api_token_and_calls(self):
        import json as _json
        import requests
        from murmur import api as api_mod

        class Hist:
            def all(self):
                return [{"ts": time.time() - 60, "app": "chrome.exe", "raw": "um hello", "text": "Hello.", "words": 1}]

            def stats(self):
                return {"sessions": 1, "words": 1, "wpm": 0, "saved_minutes": 0}

        class Ctl:
            cfg = offline_config(screen_memory=False, ask_model="nobody-has-this:1b")
            history = Hist()

            class llm:
                url = "http://127.0.0.1:9"

            class installer:
                started = []

                @classmethod
                def install(cls, model, then=None):
                    cls.started.append(model)

                @staticmethod
                def status():
                    return {}

            def settings_changed(self, reload_model=False):
                self.changed = True

        old = api_mod.API_FILE
        api_mod.API_FILE = os.path.join(self.tmp, "api.json")          # never touch the running Murmur's file
        a = api_mod.Api(Ctl())
        try:
            a.start()
            with open(api_mod.API_FILE, encoding="utf-8") as fh:
                info = _json.load(fh)
            url = f"http://127.0.0.1:{info['port']}/"
            self.assertEqual(requests.get(url + "history", timeout=5).status_code, 403)
            h = {"X-Murmur-Token": info["token"]}
            self.assertEqual(requests.get(url + "nothing", headers=h, timeout=5).status_code, 404)
            items = requests.get(url + "history?q=hello", headers=h, timeout=5).json()["items"]
            self.assertEqual([e["text"] for e in items], ["Hello."])
            r = requests.post(url + "module", json={"id": "screen_text", "on": True}, headers=h, timeout=10).json()
            self.assertTrue(Ctl.cfg.get("screen_memory"))
            self.assertTrue(next(m for m in r["modules"] if m["id"] == "screen_text")["on"])
            self.assertEqual(requests.post(url + "memory/forget", json={}, headers=h, timeout=5).json(), {"error": "not confirmed"})
            # start empty: nothing is added, so nothing runs
            r = requests.post(url + "setup", json={"choice": "empty"}, headers=h, timeout=20).json()
            self.assertEqual([m["id"] for m in r["modules"] if m["on"]], [])
            self.assertFalse(Ctl.cfg.get("voice_enabled") or Ctl.cfg.get("screen_memory") or Ctl.cfg.get("ask_mode"))
            # adding the agent needs the Ask model (not on the fake server): it downloads first, then adds
            r = requests.post(url + "module", json={"id": "agent", "on": True}, headers=h, timeout=20).json()
            self.assertIn("ask_model", r["installing"])
            self.assertIn("ask_model", Ctl.installer.started)
            self.assertFalse(next(m for m in r["modules"] if m["id"] == "agent")["on"])
            self.assertEqual(r["adding"], ["agent"])          # only what you added shows a download
        finally:
            a.stop()
            api_mod.API_FILE = old


class AppPages(TempDir):
    """The app's Settings, Timeline and typed questions, through the API (no HTTP needed)."""
    def setUp(self):
        super().setUp()
        from PIL import Image
        from murmur import api as api_mod, memory
        cfg = offline_config(screen_memory=True, memory_screenshots=True, frames_ocr=False)
        mem = memory.ScreenMemory(cfg)
        mem.dir, mem.path = self.tmp, os.path.join(self.tmp, "m.db")
        self.base = time.time() - 600
        for k in range(3):
            mem._save_frame(Image.new("RGB", (640, 360), (k * 60, 40, 40)), "chrome.exe", f"page {k}", self.base + k * 30)
        mem._store("chrome.exe", "🔊 Lesson", "the test moved to thursday", self.base + 100)
        ran = []

        class Ctl:
            pass
        c = Ctl()
        c.cfg, c.memory, c.ran = cfg, mem, ran
        c.settings_changed = lambda reload_model=False: ran.append(("changed", reload_model))
        c.recorder = type("R", (), {"active": False, "_close": lambda self, force=False: ran.append("mic closed")})()
        c.asker = type("A", (), {"handle": lambda self, q: {"text": f"Found it: {q}",
                                                            "action": [("Open", lambda: ran.append("opened") or "Opened")]}})()
        self.mem, self.ran = mem, ran
        self.api = api_mod.Api(c)

    def tearDown(self):
        if self.mem._db:
            self.mem._db.close()
        super().tearDown()

    def test_settings(self):
        r = self.api.r_settings(hotkey_dictate="ctrl+nonsensekey")
        self.assertIn("error", r)
        self.assertNotEqual(self.api.ctl.cfg.get("hotkey_dictate"), "ctrl+nonsensekey")
        self.api.r_settings(mouse_dictate_button="x2", microphone=3)
        self.assertEqual((self.api.ctl.cfg.get("mouse_dictate_button"), self.api.ctl.cfg.get("mouse_enter_button")), ("x2", "x1"))
        self.assertIn("mic closed", self.ran)                       # the next dictation uses the new microphone
        self.assertEqual(self.api.r_settings(whisper_model="small")["reloading"], True)

    def test_timeline_and_frames(self):
        import datetime as _dt
        day = _dt.date.fromtimestamp(self.base).isoformat()
        r = self.api.r_timeline_day(day)
        kinds = [i["kind"] for i in r["items"]]
        self.assertEqual(kinds.count("frame"), 3)
        self.assertIn("text", kinds)                                 # heard audio always gets its own entry
        f = self.api.r_frame(r["items"][0]["id"])
        self.assertTrue(f["jpg"].startswith("/9j/"))                 # a JPEG
        with self.mem._lock:                                         # a path that leaves the screenshot folder
            db = self.mem._open()
            db.execute("INSERT INTO frames(ts, app, title, path, text) VALUES (?,?,?,?,?)",
                       (self.base, "x", "x", "../../m.db", ""))
            db.commit()
            bad = db.execute("SELECT max(id) FROM frames").fetchone()[0]
        self.assertEqual(self.api.r_frame(bad), {"error": "deleted"})
        self.assertEqual(self.api.r_timeline_delete(self.base - 1, self.base + 200), {"error": "not confirmed"})
        self.api.r_timeline_delete(self.base - 1, self.base + 200, confirm=True)
        self.assertEqual(self.api.r_timeline_day(day)["items"], [])

    def test_typed_ask_and_nav(self):
        r = self.api.r_ask("find my physics homework")
        self.assertEqual(r["text"], "Found it: find my physics homework")
        self.assertEqual([b["label"] for b in r["buttons"]], ["Open"])
        b = r["buttons"][0]
        self.assertEqual(self.api.r_ask_button(b["key"], b["i"]), {"ok": True, "text": "Opened"})
        self.assertIn("error", self.api.r_ask_button(b["key"], b["i"]))   # buttons work once
        self.api.goto = "timeline:123"
        self.assertEqual(self.api.r_nav(), {"page": "timeline:123"})
        self.assertEqual(self.api.r_nav(), {"page": None})


class ShareCard(unittest.TestCase):
    def test_numbers_only(self):
        import datetime as _dt
        from murmur.api import share_stats
        today = _dt.date(2026, 12, 16)
        at = lambda days_ago, h=12: time.mktime((today - _dt.timedelta(days=days_ago)).timetuple()) + h * 3600
        e = [{"ts": at(0), "words": 100, "duration": 40, "language": "en", "app": "chrome.exe", "text": "secret plan", "raw": "secret"},
             {"ts": at(1), "words": 50, "duration": 20, "language": "ru", "app": "telegram.exe", "text": "Привет, Борис"},
             {"ts": at(2), "words": 30, "duration": 10, "language": "en", "app": "chrome.exe", "text": "x"},
             {"ts": at(0), "words": 9, "duration": 3, "mode": "command", "text": "make it formal"},
             {"ts": at(20), "words": 70, "duration": 30, "language": "en", "app": "code.exe", "text": "old"}]
        w = share_stats(e, "week", today)
        self.assertEqual((w["words"], w["dictations"], w["streak"]), (180, 3, 3))
        self.assertEqual([d["words"] for d in w["days"]], [0, 0, 0, 0, 30, 50, 100])
        self.assertEqual(w["apps"][0], "chrome.exe")
        self.assertEqual(w["languages"], {"en": 72, "ru": 28})
        self.assertNotIn("secret", json.dumps(w, ensure_ascii=False))       # no dictated text, ever
        self.assertNotIn("Борис", json.dumps(w, ensure_ascii=False))
        m = share_stats(e, "month", today)                                   # used for 21 days: starts there
        self.assertEqual((len(m["days"]), m["words"]), (21, 250))
        self.assertEqual(share_stats([], "month", today)["words"], 0)


class Installed(unittest.TestCase):
    def test_ollama_files_this_pc_needs(self):
        from murmur.runtime import ollama_members
        names = ["ollama.exe", "lib/ollama/", "lib/ollama/ggml-base.dll", "lib/ollama/ggml-cpu-haswell.dll",
                 "lib/ollama/cuda_v12/ggml-cuda.dll", "lib/ollama/cuda_v12/cublasLt64_12.dll",
                 "lib/ollama/cuda_v12/cudart64_12.dll", "lib/ollama/cuda_v13/ggml-cuda.dll",
                 "lib/ollama/rocm/ggml-hip.dll", "lib/ollama/vulkan/ggml-vulkan.dll"]
        self.assertEqual(ollama_members(names, gpu=False),
                         ["ollama.exe", "lib/ollama/ggml-base.dll", "lib/ollama/ggml-cpu-haswell.dll"])
        self.assertEqual(ollama_members(names, gpu=True)[-1], "lib/ollama/cuda_v12/ggml-cuda.dll")   # cuBLAS is shared
        self.assertEqual(len(ollama_members(names, gpu=True)), 4)

    def test_parts_start_as_modules(self):
        from murmur.launch import command, shortcut_target
        cmd = command("ui", "timeline:5")
        self.assertTrue(cmd[0].lower().endswith(("pythonw.exe", "python.exe")))
        self.assertEqual(cmd[1:], ["-m", "murmur.ui", "timeline:5"])
        self.assertEqual(shortcut_target()[1], "-m murmur")

    def test_installer_choice_seeds_new_config(self):
        from murmur import config as cm
        with tempfile.TemporaryDirectory() as d:
            old = cm.ROOT, cm.CONFIG_PATH, cm.DATA, cm.MODELS
            try:
                cm.ROOT, cm.DATA, cm.MODELS, cm.CONFIG_PATH = d, d, os.path.join(d, "m"), os.path.join(d, "config.json")
                with open(os.path.join(d, "setup_choices.json"), "w") as f:
                    f.write('{"start_with_windows": false, "llm_url": "http://evil"}')
                c = cm.Config()
                self.assertIs(c.get("start_with_windows"), False)
                self.assertNotEqual(c.get("llm_url"), "http://evil")          # only the installer's own choices
                c.update(start_with_windows=True)
                self.assertIs(cm.Config().get("start_with_windows"), True)   # used once, then your setting wins
            finally:
                cm.ROOT, cm.CONFIG_PATH, cm.DATA, cm.MODELS = old


class VoiceReplies(unittest.TestCase):
    """Voice replies, without ever playing a sound."""
    def setUp(self):
        from murmur import voice
        self.tmp = tempfile.mkdtemp(prefix="murmur-voice-")
        self._work, voice.WORK = voice.WORK, self.tmp          # helper script and temp WAVs go here

    def tearDown(self):
        from murmur import voice
        voice.WORK = self._work
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_what_gets_said(self):
        from murmur.voice import language, speakable
        self.assertEqual(speakable("Found 2 files:\n• Physics HW 7.docx\n• https://example.com/x notes.pdf\nDone"),
                         "Found 2 files: Physics HW 7.docx. notes.pdf. Done")
        self.assertEqual(speakable("**Bold** and `code`"), "Bold and code")
        long = "This is one sentence. " * 60
        self.assertLessEqual(len(speakable(long)), 700)
        self.assertTrue(speakable(long).endswith("."))
        self.assertEqual(language("Привет, Alice"), "ru")
        self.assertEqual(language("Your timer is set"), "en")

    def test_windows_voices_make_audio(self):
        from murmur.voice import WindowsVoices
        w = WindowsVoices()
        try:
            voices = w.list()
            if not voices:
                self.skipTest("this PC has no Windows voices")
            for lang, text in (("en", "Your timer is set, Alice."), ("ru", "Таймер поставлен, Алиса.")):
                v = w.pick(lang)
                if not v:
                    continue
                audio, rate = w.synth(text, v)
                self.assertGreater(len(audio) / rate, 0.5)
                self.assertGreater(float(abs(audio).max()), 0.05)
            self.assertEqual(os.listdir(self.tmp), ["voice_helper.ps1"])      # temp WAVs are deleted
        finally:
            w.stop()

    def test_own_speech_server_and_routing(self):
        import http.server
        import io as _io
        import wave as _wave
        buf = _io.BytesIO()
        with _wave.open(buf, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000)
            w.writeframes((np.sin(np.arange(24000) / 10) * 8000).astype("<i2").tobytes())
        wav, got = buf.getvalue(), []

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                got.append((self.path, self.headers.get("Authorization"),
                            json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(len(wav)))
                self.end_headers()
                self.wfile.write(wav)
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            from murmur.voice import Voice
            cfg = offline_config(voice_engine="server", voice_speed=1.2, voice_server={
                "url": f"127.0.0.1:{srv.server_port}", "key": "k1", "voice": "bob"})
            audio, rate = Voice(cfg).synth("Hello")
            self.assertEqual((rate, len(audio)), (24000, 24000))
            path, auth, body = got[0]
            self.assertEqual((path, auth, body["voice"], body["input"], body["speed"]),
                             ("/v1/audio/speech", "Bearer k1", "bob", "Hello", 1.2))
        finally:
            srv.shutdown()
            srv.server_close()
        from murmur import voice as voice_mod
        v = Voice(offline_config(voice_engine="kokoro"))           # Kokoro not downloaded here: Windows voice
        calls = []
        v.windows.pick = lambda lang, chosen="": f"{lang}-voice"
        v.windows.synth = lambda text, voice, speed=1.0: calls.append(voice) or (np.zeros(10, np.float32), 16000)
        old, voice_mod.KOKORO_DIR = voice_mod.KOKORO_DIR, self.tmp
        try:
            v.synth("Hello there")
            v.synth("Привет")
        finally:
            voice_mod.KOKORO_DIR = old
        self.assertEqual(calls, ["en-voice", "ru-voice"])
        self.assertFalse(v.speaking)
        v.say("Hello")                                         # replies are off: nothing happens
        self.assertFalse(v.speaking)

    def test_kokoro_text_handling(self):
        from murmur.kokoro import VOICES, Kokoro, tidy, voice_label
        self.assertEqual(len(VOICES), 28)
        self.assertTrue(all(len(h) == 64 for h in VOICES.values()))
        self.assertEqual(voice_label("bm_george"), "George (British, man)")
        self.assertEqual(tidy("ðə rˈɛd kˈɑːr"), "ðə ɹˈɛd kˈɑːɹ")
        self.assertEqual(tidy("nˈaɪnti"), "nˈaɪndi")
        k = Kokoro.__new__(Kokoro)
        parts = k.chunks("Short one. " * 80)
        self.assertTrue(all(len(p) <= 400 for p in parts))
        self.assertEqual(" ".join(parts), ("Short one. " * 80).strip())
        self.assertLessEqual(len(parts[0]), 100)                     # first piece short: speaks sooner
        from murmur.voice import Voice
        v = Voice(offline_config(voice_engine="kokoro"))
        v.synth = lambda text, lang=None: (text, 0)
        self.assertEqual([p[0] for p in v.pieces("One. Two.")], ["One. Two."])
        self.assertGreater(len(list(v.pieces("A sentence here. " * 30))), 2)
        self.assertEqual(len(list(v.pieces("Привет. " * 30))), 1)               # Russian: Windows voice, one go

    def test_settings_keep_keys_private(self):
        from murmur import api as api_mod

        class Ctl:
            pass
        c = Ctl()
        c.cfg = offline_config()
        c.settings_changed = lambda: None
        a = api_mod.Api(c)
        self.assertEqual(a.r_voice_set(engine="server", server={"url": ""})["error"], "Add the speech server's address first")
        a.r_voice_set(on=True, engine="server", speed=9, server={"url": "127.0.0.1:8880", "key": "secret"})
        self.assertEqual((c.cfg.get("voice_replies"), c.cfg.get("voice_speed")), (True, 2.0))
        self.assertEqual(a.r_config()["voice_server"]["key"], "••••••••")
        a.r_voice_set(engine="server", server={"url": "127.0.0.1:8880", "key": "••••••••"})
        self.assertEqual(c.cfg.get("voice_server")["key"], "secret")          # masked key keeps the saved one


class OwnServer(unittest.TestCase):
    """Jobs on your own server: addresses, the OpenAI format, and a full agent tool call through a fake server."""
    def test_addresses(self):
        from murmur import sources
        self.assertEqual(sources._base("192.168.1.20", "ollama"), "http://192.168.1.20:11434")
        self.assertEqual(sources._base("http://10.0.0.5:1234/", "openai"), "http://10.0.0.5:1234/v1")
        self.assertEqual([sources.where(u) for u in ("localhost:1234", "192.168.1.20", "gpu-pc", "api.example.com")],
                         ["this PC", "your network", "your network", "the internet"])

    def test_tool_calls_round_trip(self):
        from murmur import sources
        hist = [{"role": "user", "content": "open notes"},
                {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "open", "arguments": {"what": "notes"}}}]},
                {"role": "tool", "content": "Opened.", "tool_name": "open"}]
        o = sources.to_openai(hist)
        self.assertEqual(json.loads(o[1]["tool_calls"][0]["function"]["arguments"]), {"what": "notes"})
        self.assertEqual(o[2]["tool_call_id"], o[1]["tool_calls"][0]["id"])
        back = sources.from_openai({"content": None, "tool_calls": [{"id": "x", "function": {"name": "open", "arguments": '{"what": "a"}'}}]})
        self.assertEqual(back["tool_calls"][0]["function"]["arguments"], {"what": "a"})

    def test_fake_openai_server(self):
        import http.server
        from murmur import sources
        seen = []

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, obj):
                b = json.dumps(obj).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                seen.append(("GET", self.path, self.headers.get("Authorization")))
                self._send({"data": [{"id": "big-model"}]})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append(("POST", self.path, body))
                if body.get("tools") and not any(m["role"] == "tool" for m in body["messages"]):
                    self._send({"choices": [{"message": {"content": None, "tool_calls": [
                        {"id": "c1", "type": "function", "function": {"name": "set_timer", "arguments": '{"minutes": 10}'}}]}}]})
                else:
                    self._send({"choices": [{"message": {"content": "<think>hm</think>Timer set for 10 minutes."}}]})

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            spec = {"kind": "openai", "url": f"127.0.0.1:{srv.server_port}", "model": "big-model", "key": "k123"}
            r = sources.test(spec)
            self.assertTrue(r["ok"], r)
            self.assertEqual((r["models"], r["where"]), (["big-model"], "this PC"))
            self.assertEqual(seen[0][2], "Bearer k123")
            src = sources.Source(spec)
            msgs = [{"role": "user", "content": "timer 10 min"}]
            m = src.chat(msgs, tools=[{"type": "function", "function": {"name": "set_timer"}}])
            self.assertEqual(m["tool_calls"][0]["function"], {"name": "set_timer", "arguments": {"minutes": 10}})
            msgs += [m, {"role": "tool", "content": "Timer set.", "tool_name": "set_timer"}]
            self.assertEqual(src.chat(msgs, tools=[{}])["content"], "Timer set for 10 minutes.")
            self.assertEqual(seen[-1][2]["messages"][-1]["tool_call_id"], "c1")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_job_follows_its_source(self):
        from murmur import cleanup, modules
        cfg = offline_config(editor_source={"kind": "ollama", "url": "192.168.1.20", "model": "qwen3:4b"})
        llm = cleanup.LLM(cfg)
        self.assertTrue(llm.external)
        self.assertEqual(llm.model_name(), "qwen3:4b")
        self.assertFalse(cleanup.Cleaner(cfg, llm)._finetuned())         # a general model gets the prompted editor
        self.assertTrue(modules.models_status(cfg)["editor"])              # nothing to download for it


class Privacy(unittest.TestCase):
    """Nothing personal may ever reach the public repo."""
    def _tracked(self):
        import subprocess
        try:
            out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            self.skipTest("git not available")
        if out.returncode:
            self.skipTest("not a git checkout")
        return out.stdout.split()

    def test_no_private_files_tracked(self):
        bad = [f for f in self._tracked() if f.startswith("data/") or f.endswith(("personal_pairs.json", "real_exam.py",
               "history.jsonl", "USER.md", "skills.json", "reminders.json", ".db", "api.json"))]
        self.assertEqual(bad, [])

    def test_no_emails_or_home_paths(self):
        import re as _re
        allowed = ("noreply@anthropic.com", "john@example.com")
        home = os.path.expanduser("~").replace("\\", "/").lower()
        found = []
        for f in self._tracked():
            if not f.endswith((".py", ".md", ".sh", ".ps1", ".js", ".html", ".css", ".txt", ".json", ".jsonl", ".bat")):
                continue
            try:
                with open(os.path.join(ROOT, f), encoding="utf-8") as fh:
                    text = fh.read()
            except (OSError, UnicodeDecodeError):
                continue
            for m in _re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", text):
                if m not in allowed and not m.endswith("example.com"):
                    found.append(f"{f}: {m}")
            low = text.replace("\\\\", "/").replace("\\", "/").lower()
            if home and home in low or home.replace("c:/", "/c/") in low:
                found.append(f"{f}: home folder path")
        self.assertEqual(found, [])


class StaticChecks(unittest.TestCase):
    def test_no_undefined_names(self):
        """An undefined name in startup code once kept Murmur from starting at all (silently, at boot)."""
        try:
            from pyflakes import api, reporter
        except ImportError:
            self.skipTest("pyflakes not installed (pip install pyflakes)")
        import io
        out = io.StringIO()
        api.checkRecursive([os.path.join(ROOT, "murmur")], reporter.Reporter(out, out))
        bad = [l for l in out.getvalue().splitlines() if "undefined name" in l or "referenced before assignment" in l]
        self.assertEqual(bad, [])


class History(TempDir):
    def test_audio_saved_and_removed_with_entry(self):
        import numpy as np
        import murmur.history as H
        old = H.HISTORY_PATH, H.AUDIO_DIR
        H.HISTORY_PATH, H.AUDIO_DIR = os.path.join(self.tmp, "history.jsonl"), os.path.join(self.tmp, "audio")
        try:
            h = H.History(offline_config())
            name = H.save_audio(np.zeros(16000), time.time())
            self.assertTrue(H.audio_path(name))
            h.add(raw="a", text="A", audio=name)
            h.add(raw="b", text="B")
            h.rewrite(h.all()[1:])
            self.assertFalse(H.audio_path(name))
            name2 = H.save_audio(np.zeros(16000), time.time())
            H.prune_audio(days=7, max_mb=0)                     # over the size cap -> oldest go
            self.assertFalse(H.audio_path(name2))
        finally:
            H.HISTORY_PATH, H.AUDIO_DIR = old


class NeverLoseWords(TempDir):
    """The safety net: a bug after you stop talking must never cost the dictation. Runs the real processing
    code with fake parts (nothing is typed on screen, nothing touches data/)."""
    def setUp(self):
        super().setUp()
        import murmur.history as H
        from murmur import app as app_mod, winapi
        self.H, self.winapi = H, winapi
        self._old = (H.HISTORY_PATH, H.AUDIO_DIR, dict(vars(winapi)))
        H.HISTORY_PATH, H.AUDIO_DIR = os.path.join(self.tmp, "history.jsonl"), os.path.join(self.tmp, "audio")
        self.typed, self.clip = [], []
        winapi.wait_modifiers_released = lambda *a, **k: None
        winapi.set_clipboard_text = lambda t, private=True: self.clip.append(t)
        winapi.press_enter = lambda: None
        c = app_mod.Controller.__new__(app_mod.Controller)
        c.cfg = offline_config(context_from_window=False, popup_when_no_textbox=False, ask_mode=False,
                               keep_audio=True, keep_history=True, add_trailing_space=True)
        c.history = H.History(c.cfg)
        c.ui = lambda f, *a, **k: None
        c.overlay = c.popup = type("O", (), {"__getattr__": lambda self, n: (lambda *a, **k: None)})()
        c.sounds = type("S", (), {"play": lambda self, n: None})()
        c.model_ready = threading.Event()
        c.model_ready.set()
        c.cancel_gen, c.last_text, c.last_ctx = 0, "", None
        c._insert = lambda text, keep_clipboard=False: self.typed.append(text)

        class Stt:
            fail = False

            def transcribe(s, audio, hotwords=None):
                if s.fail:
                    raise RuntimeError("CUDA out of memory")
                return "so lets meet at three", {"language": "en", "stt_seconds": 0.5}

        class Cleaner:
            fail_process = fail_hot = False

            def hotwords(s):
                if s.fail_hot:
                    raise NameError("name 'text' is not defined")
                return None

            def process(s, raw, ctx):
                if s.fail_process:
                    raise ValueError("editor broke")
                return "So let's meet at three.", {"style": "neutral", "llm_seconds": 0.3}
        c.stt, c.cleaner = Stt(), Cleaner()
        self.c = c

    def tearDown(self):
        self.H.HISTORY_PATH, self.H.AUDIO_DIR, old = self._old
        vars(self.winapi).update(old)
        super().tearDown()

    def run_job(self, seconds=2.0):
        import numpy as np
        audio = (np.sin(np.arange(int(16000 * seconds)) / 5) * 0.1).astype(np.float32)
        job = type("Job", (), {"audio": type("A", (), {"audio": lambda s: audio})(), "mode": "dictate",
                               "ctx": None, "enter": False})()
        self.c._process(job, self.c.cancel_gen)
        return self.c.history.all()

    def test_normal_dictation(self):
        h = self.run_job()
        self.assertEqual(self.typed, ["So let's meet at three. "])
        self.assertTrue(self.H.audio_path(h[-1]["audio"]))

    def test_broken_word_list_still_works(self):            # the Dec 14 bug: lost 4 dictations
        self.c.cleaner.fail_hot = True
        self.run_job()
        self.assertEqual(self.typed, ["So let's meet at three. "])

    def test_broken_cleanup_types_what_you_said(self):
        self.c.cleaner.fail_process = True
        h = self.run_job()
        self.assertEqual(self.typed, ["so lets meet at three "])
        self.assertEqual((h[-1]["text"], h[-1]["failed"]), ("so lets meet at three", "ValueError"))
        self.assertTrue(self.H.audio_path(h[-1]["audio"]))

    def test_broken_typing_goes_to_clipboard(self):
        self.c._insert = lambda text, keep_clipboard=False: (_ for _ in ()).throw(OSError("paste blocked"))
        h = self.run_job()
        self.assertEqual(self.clip, ["So let's meet at three."])                  # the cleaned text
        self.assertEqual(h[-1]["failed"], "OSError")

    def test_broken_speech_recognition_keeps_the_recording(self):
        self.c.stt.fail = True
        h = self.run_job()
        self.assertEqual(self.typed, [])
        self.assertEqual(h[-1]["failed"], "transcription")
        self.assertTrue(self.H.audio_path(h[-1]["audio"]))

    def test_silence_leaves_nothing_behind(self):
        self.c.stt.transcribe = lambda audio, hotwords=None: ("", {"language": "en"})
        self.run_job()
        self.assertEqual(self.c.history.all(), [])
        self.assertEqual(os.listdir(self.H.AUDIO_DIR), [])


class HistoryPrivacy(TempDir):
    def setUp(self):
        super().setUp()
        import murmur.history as H
        self.H, self._old = H, (H.HISTORY_PATH, H.AUDIO_DIR)
        H.HISTORY_PATH, H.AUDIO_DIR = os.path.join(self.tmp, "history.jsonl"), os.path.join(self.tmp, "audio")

    def tearDown(self):
        self.H.HISTORY_PATH, self.H.AUDIO_DIR = self._old
        super().tearDown()

    def test_old_text_deleted_numbers_kept(self):
        from murmur import api as api_mod
        h = self.H.History(offline_config())
        old = time.time() - 8 * 86400
        h.add(ts=old, raw="secret plan", text="Secret plan.", words=2, duration=3.0, app="claude.exe")
        h.add(raw="today", text="Today.", words=1, duration=1.0, app="claude.exe")
        self.assertEqual(h.forget_old_text(7), 1)
        self.assertEqual(h.forget_old_text(7), 0)
        e = h.all()[0]
        self.assertNotIn("text", e)
        self.assertNotIn("raw", e)
        self.assertEqual((e["words"], e["duration"], e["app"], e["text_deleted"]), (2, 3.0, "claude.exe", True))
        with open(self.H.HISTORY_PATH, encoding="utf-8") as f:
            self.assertNotIn("secret", f.read().lower())

        class Ctl:
            pass
        c = Ctl()
        c.cfg, c.history = offline_config(), h
        self.assertEqual([x["text"] for x in api_mod.Api(c).r_history()["items"]], ["Today."])
        self.assertEqual(sum(d["words"] for d in api_mod.Api(c)._week()), 1)       # this week's count

    def test_encrypted_with_windows(self):
        import numpy as np
        h = self.H.History(offline_config())
        if not self.H.protect(self.tmp):
            self.skipTest("Windows file encryption (EFS) isn't available on this PC")
        enc = lambda p: bool(os.stat(p).st_file_attributes & 0x4000)
        h.add(raw="a", text="A.")
        name = self.H.save_audio(np.zeros(1600), time.time())
        self.assertTrue(enc(self.H.HISTORY_PATH))
        self.assertTrue(enc(self.H.audio_path(name)))
        h.rewrite(h.all())                                     # a rewritten file stays encrypted
        self.assertTrue(enc(self.H.HISTORY_PATH))
        self.assertTrue(h.protect_all())


class MouseHelperLog(unittest.TestCase):
    """Only a real crash of the side-button helper is logged; Windows shutting down or Murmur closing is not.
    The helper is replaced by tiny Python processes, so no mouse hook is installed."""
    def run_supervisor(self, codes, closing_after):
        import queue
        import subprocess
        from murmur import mouse
        mb = mouse.MouseButtons(queue.Queue())
        calls = []

        def spawn():
            calls.append(1)
            if len(calls) > closing_after:
                mb._stopping = True                  # Murmur is closing while this helper ends
            code = codes[min(len(calls), len(codes)) - 1]
            return subprocess.Popen([sys.executable, "-c", f"import sys; sys.exit({code})"],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        mb._spawn = spawn
        with self.assertLogs("murmur.mouse", "INFO") as logs:
            mouse.log.info("start")
            t = threading.Thread(target=mb._supervise)
            t.start()
            t.join(15)
        self.assertFalse(t.is_alive())
        return [m for m in logs.output if "exited" in m]

    def test_real_crash_is_logged_with_its_code(self):
        out = self.run_supervisor([3, 0], closing_after=1)
        self.assertEqual(len(out), 1)
        self.assertIn("code 3", out[0])

    def test_closing_murmur_logs_nothing(self):
        self.assertEqual(self.run_supervisor([0], closing_after=0), [])

    def test_windows_shutdown_code_shown_in_hex(self):
        out = self.run_supervisor([0x40010004, 0], closing_after=1)
        self.assertIn("code 0x40010004", out[0])


class SettingsFile(TempDir):
    def setUp(self):
        super().setUp()
        import murmur.config as cm
        self.cm, self._old = cm, cm.CONFIG_PATH
        cm.CONFIG_PATH = os.path.join(self.tmp, "config.json")

    def tearDown(self):
        self.cm.CONFIG_PATH = self._old
        super().tearDown()

    def test_reading_does_not_rewrite(self):
        Config().update(sounds=False)
        before = os.stat(self.cm.CONFIG_PATH).st_mtime_ns
        self.assertIs(Config().get("sounds"), False)
        self.assertEqual(os.stat(self.cm.CONFIG_PATH).st_mtime_ns, before)

    def test_locked_for_a_moment_keeps_your_settings(self):
        import builtins
        Config().update(sounds=False)
        real, left = builtins.open, [3]

        def locked(path, *a, **k):
            if path == self.cm.CONFIG_PATH and left[0]:
                left[0] -= 1
                raise PermissionError(13, "in use by another process")
            return real(path, *a, **k)
        builtins.open = locked
        try:
            self.assertIs(Config().get("sounds"), False)
        finally:
            builtins.open = real
        self.assertFalse(os.path.exists(self.cm.CONFIG_PATH + ".broken"))

    def test_broken_file_is_kept_aside(self):
        with open(self.cm.CONFIG_PATH, "w") as f:
            f.write("{not json")
        self.assertEqual(Config().get("history_days"), 7)
        self.assertTrue(os.path.exists(self.cm.CONFIG_PATH + ".broken"))


class TextOnlyModel(TempDir):
    """Ask's model without its picture part: a second entry, nothing copied, the original untouched."""
    def test_twin(self):
        from murmur.ask import text_only
        lib = os.path.join(self.tmp, "manifests", "registry.ollama.ai", "library")

        def save(repo, layers):
            os.makedirs(os.path.join(lib, repo), exist_ok=True)
            with open(os.path.join(lib, repo, "9b"), "w", encoding="utf-8") as f:
                json.dump({"config": {"digest": "c"}, "layers": [{"mediaType": "application/vnd.ollama.image." + x, "digest": x + v} for x, v in layers]}, f)

        def read(repo):
            with open(os.path.join(lib, repo, "9b"), encoding="utf-8") as f:
                return [x["digest"] for x in json.load(f)["layers"]]
        save("big", [("model", "1"), ("projector", "1"), ("license", "1")])
        self.assertEqual(text_only("big:9b", self.tmp), "murmur-text-big:9b")
        self.assertEqual((read("murmur-text-big"), read("big")), (["model1", "license1"], ["model1", "projector1", "license1"]))
        save("big", [("model", "2"), ("projector", "1")])                 # the model was updated: the entry follows
        text_only("big:9b", self.tmp)
        self.assertEqual(read("murmur-text-big"), ["model2"])
        save("plain", [("model", "1")])
        for name in ("plain:9b", "missing:9b", "somebody/big:9b"):
            self.assertEqual(text_only(name, self.tmp), name)             # nothing to leave out: used as it is


class CompileAhead(TempDir):
    """The graphics card's code is compiled in the background, never while you wait. A small fake model
    server stands in for the real one; nothing here uses the graphics card."""
    def setUp(self):
        super().setUp()
        import http.server
        from murmur import cleanup, gpu, warmup
        self.warmup, self.gpu = warmup, gpu
        self._old = warmup.CACHE, gpu.free_mb, warmup.away
        warmup.CACHE = self.tmp
        gpu.free_mb = lambda: 7000
        warmup.away = lambda: True
        test = self
        self.version, self.status, self.asked = "1.0", 200, []
        self.release = threading.Event()             # the fake model answers once this is set
        self.release.set()

        class Handler(http.server.BaseHTTPRequestHandler):
            def reply(self, obj, status=200):
                body = json.dumps(obj, separators=(",", ":")).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self.reply({"version": test.version, "models": [{"name": "small:latest"}]})

            def do_POST(self):
                test.asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"])))["model"])
                test.release.wait(10)
                try:
                    self.reply({"done": True}, test.status)
                except OSError:
                    pass                                 # the client hung up, as it should when cancelled

            def log_message(self, *a):
                pass
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.llm = cleanup.LLM(offline_config(llm_enabled=True, llm_model="small", llm_gpu_need_mb=2600,
                                              llm_url=f"http://127.0.0.1:{self.srv.server_port}"))
        self.llm._proc = self.new_proc()
        self.llm.user_models_on_gpu = lambda: []
        self.w = self.llm.warmup

    @staticmethod
    def new_proc():
        return type("Proc", (), {"poll": lambda self: None})()

    def tearDown(self):
        self.release.set()
        self.warmup.CACHE, self.gpu.free_mb, self.warmup.away = self._old
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def test_done_once_until_the_engine_changes(self):
        self.assertTrue(self.w.pending("small"))
        self.assertTrue(self.w.step())
        self.assertFalse(self.w.pending("small"))
        self.assertFalse(self.w.step())
        self.assertEqual(len(self.asked), 2)             # a long and a short text, once
        self.version, self.llm._proc = "1.1", self.new_proc()
        self.assertTrue(self.w.pending("small"))

    def test_hotkey_stops_it_and_uses_the_processor(self):
        self.release.clear()
        out = []
        t = threading.Thread(target=lambda: out.append(self.w.step()))
        t.start()
        for _ in range(100):
            if self.asked:
                break
            time.sleep(0.02)
        t0 = time.time()
        opts, _ = self.llm.plan()                        # what a hotkey press does
        t.join(5)
        self.assertLess(time.time() - t0, 3)
        self.assertEqual((out, opts["num_gpu"]), ([False], 0))
        self.assertTrue(self.w.pending("small"))         # goes on later...
        self.release.set()
        self.assertTrue(self.w.step())
        self.assertGreater(self.llm.plan()[0]["num_gpu"], 0)     # ...and then the graphics card is used

    def test_broken_engine_or_no_card_works_as_before(self):
        self.status = 500
        self.assertFalse(self.w.step())
        self.assertFalse(self.w.step())
        self.assertFalse(self.w.pending("small"))        # two failures: stop trying
        self.assertGreater(self.llm.plan()[0]["num_gpu"], 0)
        self.w._fails.clear()
        self.gpu.free_mb = lambda: None
        self.assertFalse(self.w.pending("small"))
        self.gpu.free_mb = lambda: 7000
        self.llm._proc = None                            # not our server: it doesn't use our cache
        self.assertFalse(self.w.pending("small"))

    def test_ask_model_only_while_you_are_away(self):
        import murmur.ask as ask_mod
        old, ask_mod.link_user_model = ask_mod.link_user_model, lambda name, d: True
        try:
            self.w.step()
            self.asked.clear()
            self.warmup.away = lambda: False
            self.assertFalse(self.w.step("big"))
            self.warmup.away = lambda: True
            self.llm.user_models_on_gpu = lambda: ["yours"]
            self.assertFalse(self.w.step("big"))
            self.assertEqual(self.asked, [])
            self.llm.user_models_on_gpu = lambda: []
            self.assertTrue(self.w.step("big"))
            self.assertEqual(self.asked, ["big", "big"])
        finally:
            ask_mod.link_user_model = old

    def test_dead_server_comes_back(self):
        from murmur import app as app_mod
        c = app_mod.Controller.__new__(app_mod.Controller)
        c.cfg = offline_config(llm_enabled=True, voice_enabled=True, ask_mode=False)
        c.busy = 0
        c.recorder = type("R", (), {"active": False})()
        c.stt = type("S", (), {"last_used": 0})()
        started = []
        c.llm = type("L", (), {"external": False, "_proc": object(), "available": lambda s: False,
                               "ensure_server": lambda s: started.append(1)})()
        for _ in range(3):
            c._model_upkeep()
        self.assertEqual(started, [])                    # an engine update may be replacing its files
        c._model_upkeep()
        self.assertEqual(started, [1])

    def test_talk_button_in_full_screen_only_where_you_want_it(self):
        from murmur import hotkeys, winapi
        h = hotkeys.HotkeyEngine.__new__(hotkeys.HotkeyEngine)
        h.cfg = offline_config(mouse_fullscreen_apps=["claude.exe"])
        mouse = type("M", (), {"passthrough": False})()
        h.ctl = type("C", (), {"mouse": mouse})()
        old = winapi.user32, winapi.foreground, winapi.is_fullscreen
        app, n = [""], [0]

        def front():
            n[0] += 1
            return n[0]
        winapi.user32 = type("U", (), {"GetForegroundWindow": staticmethod(front)})
        winapi.foreground, winapi.is_fullscreen = (lambda: {"app": app[0]}), (lambda hwnd: True)
        try:
            got = {}
            for app[0] in ("claude.exe", "somegame.exe", "chrome.exe", "cs2.exe"):
                h._update_passthrough(True)
                got[app[0]] = mouse.passthrough
        finally:
            winapi.user32, winapi.foreground, winapi.is_fullscreen = old
        self.assertEqual(got, {"claude.exe": False, "somegame.exe": True, "chrome.exe": True, "cs2.exe": True})
        self.assertEqual(offline_config().get("mouse_fullscreen_apps"), [])                    # off unless you ask for it

    def test_a_single_tap_says_how_it_works(self):
        import queue
        from murmur import hotkeys, winapi
        down, said, stop = set(), [], [False]

        class Ctl:
            mouse = None
            recorder = type("R", (), {"elapsed": staticmethod(lambda: 0)})()

            def __getattr__(self, name):
                return lambda *a, **k: said.append(name)

        def combo(keys):
            if stop[0]:
                raise SystemExit                                    # ends the endless loop
            return keys is h.k_dict and "talk" in down
        h = hotkeys.HotkeyEngine.__new__(hotkeys.HotkeyEngine)
        h.cfg, h.ctl, h.paused, h.mouse_events = offline_config(), Ctl(), False, queue.Queue()
        h.reload()
        old = winapi.combo_down, winapi.other_key_down, winapi.tap_dummy
        winapi.combo_down, winapi.other_key_down, winapi.tap_dummy = combo, (lambda keys: "arrow" in down), (lambda: None)
        t = threading.Thread(target=h.run, daemon=True)
        t.start()

        def press(seconds, *keys):
            down.update(("talk",) + keys)
            time.sleep(seconds)
            down.clear()
        try:
            def after(*presses):
                said.clear()
                for p in presses:
                    press(*p)
                    time.sleep(0.12)
                time.sleep(0.7)
                return said.count("on_tapped")
            self.assertEqual(after((0.12,)), 1)                     # one tap: the message, once
            self.assertEqual(after((0.12, "arrow")), 0)             # a Windows shortcut
            self.assertEqual(after((0.5,)), 0)                      # held: dictation as always
            self.assertIn("on_stop", said)
            self.assertEqual(after((0.12,), (0.12,)), 0)            # two taps: hands-free as always
            self.assertIn("on_handsfree", said)
        finally:
            stop[0] = True
            t.join(3)
            winapi.combo_down, winapi.other_key_down, winapi.tap_dummy = old
        self.assertFalse(t.is_alive())

    def test_no_window_in_front_at_start(self):
        from murmur import hotkeys, winapi
        h = hotkeys.HotkeyEngine.__new__(hotkeys.HotkeyEngine)
        h.cfg = offline_config()
        h.ctl = type("C", (), {"mouse": type("M", (), {"passthrough": False})()})()
        old = winapi.user32, winapi.foreground, winapi.is_fullscreen
        winapi.user32 = type("U", (), {"GetForegroundWindow": staticmethod(lambda: None)})
        winapi.foreground, winapi.is_fullscreen = (lambda: {}), (lambda hwnd: False)
        try:
            h._update_passthrough(True)
        finally:
            winapi.user32, winapi.foreground, winapi.is_fullscreen = old


class SavePointsTest(TempDir):
    """Going back must never lose a file, and never touch anything outside the project."""
    def setUp(self):
        super().setUp()
        from murmur import savepoints as sp
        self.sp = sp
        self.s = sp.SavePoints(os.path.join(self.tmp, "store"))
        self.p = os.path.join(self.tmp, "shop")
        for name, text in {"index.html": "<h1>Shop</h1>", "js/app.js": "let a = 1", "css/look.css": "h1 {}", "node_modules/x/i.js": "lib"}.items():
            self.write(name, text)

    def write(self, name, text, base=None):
        path = os.path.join(base or self.p, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def files(self, base=None):
        out = {}
        for d, _, names in os.walk(base or self.p):
            for n in names:
                with open(os.path.join(d, n), encoding="utf-8") as f:
                    out[os.path.relpath(os.path.join(d, n), base or self.p).replace("\\", "/")] = f.read()
        return out

    def test_go_back_and_forward_again(self):
        before = self.files()
        a = self.s.create(self.p, "good")
        self.write("js/app.js", "broken by the AI")
        os.remove(os.path.join(self.p, "css", "look.css"))
        self.write("js/extra.js", "new file")
        after = self.files()
        self.assertEqual(self.s.compare(self.p, a["id"]), {"changed": ["js/app.js"], "deleted": ["css/look.css"], "new": ["js/extra.js"]})
        r = self.s.restore(self.p, a["id"])
        self.assertEqual((self.files(), r["failed"]), (before, []))
        self.s.restore(self.p, r["undo"])                       # the undo can be undone
        self.assertEqual(self.files(), after)

    def test_everything_deleted_comes_back(self):
        before = self.files()
        a = self.s.create(self.p)
        for name in ("index.html", "js", "css"):
            path = os.path.join(self.p, name)
            shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
        self.s.restore(self.p, a["id"])
        self.assertEqual(self.files(), before)

    def test_links_are_never_followed(self):
        import subprocess
        outside = os.path.join(self.tmp, "outside")
        self.write("precious.txt", "do not touch", outside)
        link = os.path.join(self.p, "linked")
        subprocess.run(["cmd", "/c", "mklink", "/J", link, outside], capture_output=True, check=True)
        a = self.s.create(self.p)
        self.assertEqual(a["count"], 3)                         # neither node_modules nor the link's files
        self.write("later.txt", "added after", outside)
        self.s.restore(self.p, a["id"])
        self.assertEqual(self.files(outside), {"precious.txt": "do not touch", "later.txt": "added after"})
        # a project folder that turned into a link: its files must not be written through it
        shutil.rmtree(os.path.join(self.p, "js"))
        subprocess.run(["cmd", "/c", "mklink", "/J", os.path.join(self.p, "js"), outside], capture_output=True, check=True)
        r = self.s.restore(self.p, a["id"])
        self.assertEqual([f["file"] for f in r["failed"]], ["js/app.js"])
        self.assertNotIn("app.js", os.listdir(outside))
        os.rmdir(os.path.join(self.p, "js"))
        os.rmdir(link)

    def test_unsaved_files_are_left_alone(self):
        a = self.s.create(self.p)
        old, self.sp.MAX_FILE = self.sp.MAX_FILE, 100
        try:
            self.write("movie.txt", "x" * 200)                  # too big to save: going back must not delete it
            r = self.s.restore(self.p, a["id"])
        finally:
            self.sp.MAX_FILE = old
        self.assertTrue(os.path.exists(os.path.join(self.p, "movie.txt")))
        self.assertEqual(r["removed"], [])

    def test_damaged_store_changes_nothing(self):
        a = self.s.create(self.p)
        self.write("index.html", "changed")
        shutil.rmtree(os.path.join(self.s._dir(os.path.realpath(self.p)), "files"))
        with self.assertRaises(self.sp.Refused):
            self.s.restore(self.p, a["id"])
        self.assertEqual(self.files()["index.html"], "changed")

    def test_automatic_points_and_cleaning_up(self):
        self.assertIsNotNone(self.s.create(self.p, auto=True))
        self.assertIsNone(self.s.create(self.p, auto=True))     # nothing changed
        self.write("index.html", "v2")
        self.assertIsNotNone(self.s.create(self.p, auto=True))
        mine = self.s.create(self.p, "mine")
        d = self.s._dir(os.path.realpath(self.p))
        for n in self.s._points(d)[:2]:                         # make the automatic ones old
            path = os.path.join(d, "points", n)
            with open(path, encoding="utf-8") as f:
                p = json.load(f)
            p["ts"] -= 30 * 86400
            with open(path, "w", encoding="utf-8") as f:
                json.dump(p, f)
        self.assertEqual(self.s.prune(), 2)
        self.assertEqual([p["id"] for p in self.s.list(self.p)], [mine["id"]])
        self.write("index.html", "v3")
        self.s.restore(self.p, mine["id"])                      # its copies survived the cleaning
        self.assertEqual(self.files()["index.html"], "v2")

    def test_by_voice(self):
        from murmur.ask import Asker
        a = Asker(offline_config(check_enabled=True), None, None)
        a.savepoints, pages = self.s, []
        a.open_page = pages.append
        self.assertIn("Choose your project", a.handle("make a save point"))
        self.s.create(self.p, "first")
        self.assertEqual(a.handle("Make a save point before the new menu.")["text"], "Saved shop, 3 files")
        self.assertEqual(self.s.list(self.p)[0]["label"], "Before the new menu")
        self.assertIn("Nothing has changed", a.handle("go back to the last save point"))
        self.write("index.html", "broken")
        card = a.handle("undo what the AI did")
        self.assertIn("1 changed back", card["text"])
        self.assertEqual(self.files()["index.html"], "broken")                 # only asks; nothing happens by itself
        self.assertIn("Done", card["action"][1]())
        self.assertEqual(self.files()["index.html"], "<h1>Shop</h1>")
        self.assertIn("Сохранено", a.handle("сделай точку сохранения")["text"])
        self.assertTrue(a.handle("check my app")["flash"])
        self.assertEqual(pages, ["check", "check"])
        a.cfg.update(check_enabled=False)
        self.assertIsNone(a._project("make a save point", False))

    def test_only_project_folders(self):
        for bad in ("C:\\", os.path.expanduser("~"), os.path.expandvars(r"%SystemRoot%\System32"), os.path.join(self.tmp, "nope"), ""):
            with self.assertRaises(self.sp.Refused):
                self.s.create(bad)
        with self.assertRaises(self.sp.Refused):
            self.s.restore(self.p, "../../evil")


class Check(TempDir):
    """The checker with a real hidden browser and a scripted stand-in for the model."""
    PAGE = """<!doctype html><title>Lamp</title><body><h1>Lamp</h1><button onclick="n++;l.textContent='Switched '+n">Switch</button>
        <button onclick="nope()">Dim</button> <a href="https://example.com/">Shop</a> <input placeholder="Name"><p id="l">Switched 0</p>
        <p style="color:#fff">secret</p><ul><li>Red <button>Pick</button></li><li>Blue <button>Pick</button></li></ul><script>let n=0</script></body>"""

    def setUp(self):
        super().setUp()
        from murmur import browser, checks, witness
        if not any(os.path.exists(p) for p in browser.EDGE):
            self.skipTest("Microsoft Edge isn't installed")
        self.checks, self.w = checks, witness
        self.page = os.path.join(self.tmp, "lamp.html")
        with open(self.page, "w", encoding="utf-8") as f:
            f.write(self.PAGE)

    class Brain:
        """Answers from a list, like a model would."""
        def __init__(self, plan, actions, wrong="", votes=()):
            self.plan, self.actions, self.wrong, self.votes = plan, list(actions), wrong, list(votes)

        def fill(self, messages, fmt, tokens=0, seed=0):
            if "checks" in fmt["properties"]:
                return {"checks": self.plan}
            if "action" in fmt["properties"]:
                a, t, x = self.actions.pop(0) if self.actions else ("done", 0, "")
                return {"why": "", "action": a, "target": t, "text": x}
            if "already" in fmt["properties"]:
                return {"found": "", "already": "yes" if self.wrong == "so" else "no"}
            if "think" in fmt["properties"]:                      # A or B: always the one that isn't what the app did
                text = messages[-1]["content"]
                if self.votes and not self.votes.pop(0):
                    return {"think": "", "answer": "same"}
                return {"think": "", "answer": "A" if self.wrong in text.split("\nA: ")[1].split("\n\nB: ")[0] else "B"}
            return {"should": "", "shows": "", "difference": "no effect" if self.wrong else "nothing", "instead": self.wrong}

    def run_check(self, brain, request="A lamp with a switch that counts, please"):
        c = self.checks.Checks(offline_config(), os.path.join(self.tmp, "checks"))
        c._brain = lambda: (brain, None, "stand-in")
        c.start(self.page, request)
        c._thread.join(60)
        self.assertFalse(c._thread.is_alive())
        return c, c.report(c.status()["now"]["id"])

    def test_browser_sees_and_acts_like_a_person(self):
        from murmur.browser import Browser, on_this_pc
        self.assertEqual([on_this_pc(u) for u in ("http://localhost:3000", "http://127.0.0.1.evil.com", "https://example.com", "file://server/x.html")], [True, False, False, False])
        with Browser() as b:
            p = b.page(self.checks.target_url(self.page))
            lines = p.look()[0]
            self.assertTrue(any("INVISIBLE" in x for x in lines))
            self.assertIn("in the line 'Blue'", self.w.describe({"action": "click", "target": 6, "text": ""}, lines))
            self.assertEqual((p.act("click", 1), p.act("type", 4, "Bo ")), ("", ""))
            text = " ".join(p.look()[0])
            self.assertIn("Switched 1", text)
            self.assertIn('containing "Bo "', text)              # the space at the end counts
            p.act("click", 3)                                      # a link to a real website
            self.assertIn("I stayed in the app", p.take_notes()[0])
            self.assertEqual(p.look()[2], "Lamp")
            p.act("click", 2)
            self.assertTrue(p.take_notes()[0].startswith("the page's code crashed"))
            self.assertTrue(p.picture().startswith(b"\xff\xd8"))
            with self.assertRaises(ValueError):
                b.page("https://example.com")

    def test_leftovers_are_cleaned_up_but_never_a_browser_in_use(self):
        import subprocess
        from murmur import browser
        code = ("import os,sys;sys.path.insert(0,%r);from murmur.browser import Browser;b=Browser();print(b.dir,flush=True);os._exit(1)" % os.getcwd())
        left = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60).stdout.strip()    # killed in the middle
        self.assertTrue(os.path.isdir(left))
        with browser.Browser() as b:
            p = b.page(self.checks.target_url(self.page))
            browser.clean_up_leftovers()
            self.assertEqual(p.look()[2], "Lamp")                  # ours still works
            for _ in range(20):
                if not os.path.isdir(left):
                    break
                time.sleep(0.5)
                browser.clean_up_leftovers()
            self.assertFalse(os.path.isdir(left))

    def test_a_problem_with_pictures_and_a_text_for_the_ai(self):
        with open(self.page, "w", encoding="utf-8") as f:
            f.write(self.PAGE.replace("color:#fff", "color:#000").replace("n++;", ""))      # the counter is stuck
        plan = [{"quote": "a switch that counts", "steps": [{"do": "click Switch", "then": "1"}]},
                {"quote": "it makes coffee", "steps": [{"do": "x", "then": "y"}]}]            # nobody asked for that
        c, r = self.run_check(self.Brain(plan, [("click", 1, "")], "Switched 1"))
        self.assertEqual((r["verdict"], len(r["checks"]), r["error"]), ("problem", 1, ""))
        one = r["checks"][0]
        self.assertEqual((one["step"], one["should"], one["sure"]), (0, "Switched 1", False))
        self.assertEqual(one["saw"], "“Switched 0” stayed the same")
        self.assertIn('1. Clicked button "Switch"', one["for_ai"])
        self.assertTrue(c.picture(r["id"], one["record"]["steps"][0]["picture"]).startswith(b"\xff\xd8"))
        self.assertEqual([x["problems"] for x in c.list()], [1])
        c.delete(r["id"])
        self.assertEqual(c.list(), [])

    def test_a_fine_step_is_not_reported(self):
        with open(self.page, "w", encoding="utf-8") as f:
            f.write(self.PAGE.replace("color:#fff", "color:#000"))
        plan = [{"quote": "a switch", "steps": [{"do": "click", "then": "1"}]}]
        _, r = self.run_check(self.Brain(plan, [("click", 1, "")], "xyz", [0] * 20))     # outvoted
        self.assertEqual((r["verdict"], r["checks"][0]["state"]), ("fine", "fine"))
        _, r = self.run_check(self.Brain(plan, [("click", 1, "")], "xyz", [1, 1] + [0, 0] * 3 + [1, 1]))     # 2 of 5 looks
        self.assertEqual((r["verdict"], r["checks"][0]["state"]), ("look", "look"))
        _, r = self.run_check(self.Brain(plan, [("click", 1, "")], "so"))                    # asks for what is already there
        self.assertEqual(r["verdict"], "fine")

    def test_plain_words_and_preparing_steps(self):
        w = self.w
        form = 'text box "Name" containing "%s" list "Time" set to "10:00", choices: 10:00 / 11:00 button "Book"'
        rec = {"start": [form % "", "Total 0"], "look": "light", "notes": [], "steps": [
            {"did": 'typed "Bob" into text box "Name"', "problem": "", "notes": [], "page": [form % "Bob", "Total 0"], "look": "light"},
            {"did": 'clicked button "Book"', "problem": "", "notes": [], "page": [form % "", "Total 1"], "look": "light"}]}
        self.assertEqual(w.saw(rec, 0), "“Name: (empty) Time: 10:00 [Book]” became “Name: Bob Time: 10:00 [Book]”")
        self.assertEqual(w.saw(rec, 1), "“Total 0” became “Total 1”")                # that the form emptied itself isn't news
        self.assertEqual([w.only_preparing(rec, i) for i in (0, 1)], [True, False])
        into = {"start": [form % ""], "look": "", "notes": [], "steps": [{"did": 'clicked text box "Name"', "problem": "", "notes": [], "page": [form % ""], "look": ""}]}
        self.assertTrue(w.only_preparing(into, 0))
        into["steps"][0]["did"] = 'cleared password box "Password" (it said "********") and typed "secret12"'
        self.assertTrue(w.only_preparing(into, 0))
        self.assertFalse(w.only_preparing(dict(rec, steps=rec["steps"][:1]), 0))      # nothing pressed after it: judge it

    def test_the_record_says_what_became_what(self):
        ch = lambda a, b: [x.strip() for x in self.w.changes(a, b, "", "").split("\n")]
        self.assertEqual(ch(["Your cart", "Mug $8", "Total: $8"], ["Your cart", "Mug $8", "Lamp $25", "Total: $33"]),
                         ["the line 'Total: $8' now says 'Total: $33'", "new line: 'Lamp $25'"])
        self.assertEqual(ch(["People in total: 0"], ["John", "People in total: 1"]), ["the line 'People in total: 0' now says 'People in total: 1'", "new line: 'John'"])
        self.assertEqual(ch(["Zoe", "Bob", "Mia"], ["Bob", "Mia", "Zoe"]), ["the line 'Zoe' moved down: now under 'Mia'"])
        self.assertEqual(ch(["0"], ["-2"]), ["the line '0' now says '-2'"])
        songs = ["Night Train", "Blue Sky", "Old River"], ["Night Train", "Old River", "Blue Sky"]
        self.assertEqual(self.w.changes(*songs, "", "", "clicked button \"Down\" in the line 'Blue Sky'").strip(), "the line 'Blue Sky' moved down: now under 'Old River'")
        self.assertEqual(ch(["Paris", "Total"], ["Total"]), ["this line is gone: 'Paris'"])
        self.assertEqual(ch(["Size", "Small Medium"], ["Flavour", "Lemon Vanilla"])[-1][:16], "this line is gon")
        self.assertEqual(ch(["same"], ["same"]), ["nothing on the page changed"])

    def test_says_what_should_have_changed_and_did_not(self):
        rec = {"start": ["Mug $8", '[1] button "Remove"', "Lamp $25", "Total: $33"], "look": "", "notes": [], "steps": [
            {"did": "clicked", "problem": "", "notes": [], "look": "", "page": ["Lamp $25", "Total: $33"]}]}
        self.assertEqual(self.w.saw(rec, 0, "The total should go down to $25."), "“Mug $8” disappeared; “Total: $33” stayed the same")
        self.assertEqual(self.w.saw(rec, 0, "The total should be $25, because only the lamp is left."), "“Mug $8” disappeared; “Total: $33” stayed the same")
        self.assertEqual(self.w.saw(rec, 0), "“Mug $8” disappeared")

    def test_reopening_only_counts_if_it_was_asked_for(self):
        again = {"did": "closed the page and opened it again"}
        for request, skip in (("A playlist with up and down buttons.", True), ("A to-do list. It has to remember everything when I close the page.", False),
                              ("A profile where I press save and see it again next time.", False), ("Список дел, который всё запоминает", False)):
            self.assertEqual(self.w.not_asked(request, again), skip, request)
        self.assertFalse(self.w.not_asked("A playlist.", {"did": 'clicked button "Up"'}))

    def test_repeats_are_judged_once_and_problems_show_at_once(self):
        with open(self.page, "w", encoding="utf-8") as f:
            f.write(self.PAGE.replace("color:#fff", "color:#000").replace("n++;", ""))          # stuck: every click is the same
        plan = [{"quote": q, "steps": [{"do": "click", "then": "1"}]} for q in ("a lamp", "a switch")]
        brain = self.Brain(plan, [("click", 1, ""), ("click", 1, ""), ("done", 0, ""), ("done", 0, "")] * 2)
        asked, fill = [], brain.fill
        brain.fill = lambda m, fmt, tokens=0, seed=0: (asked.append(1) if "difference" in fmt["properties"] else None) or fill(m, fmt, tokens, seed)
        self.run_check(brain)
        self.assertEqual(len(asked), self.w.LOOKS)               # 4 equal steps in 2 tests: looked at like one
        c, _ = self.run_check(self.Brain(plan[:1], [("click", 1, "")], "Switched 1"))
        self.assertEqual(c.status()["now"]["plan"][0]["should"], "Switched 1")

    def test_the_judge_knows_whether_the_page_is_dark(self):
        rec = {"start": ["My cat"], "look": "light page", "notes": [], "steps": [{"did": "clicked", "problem": "", "notes": [], "look": "dark page", "page": ["My cat"]}]}
        text = self.w.the_step("a dark mode button", rec, 0)
        self.assertIn("(light page)", text.split("THE STEP: ")[0])
        self.assertIn("(dark page)", text.split("THE PAGE AFTER")[1])

    def test_wishes_that_are_already_true(self):
        rec = {"start": ['[1] button "Do you deliver?"', "Yes, every day.", '[2] button "Cards?"'], "look": "", "notes": [], "steps": [
            {"did": "clicked", "problem": "", "notes": [], "look": "", "page": ['[1] button "Do you deliver?"', '[2] button "Cards?"', "We take cards."]}]}
        so = lambda wish: self.w.plainly_so(rec, 0, wish)
        self.assertTrue(so("Clicking 'Do you deliver?' again should make the text 'Yes, every day.' disappear."))
        self.assertTrue(so("The text 'We take cards.' should appear below the button."))
        self.assertFalse(so("The text 'Yes, every day.' should still be visible."))
        rec["steps"][0]["page"].append("Card 1 of 3")
        rec["start"].append("Card 1 of 3")
        self.assertTrue(so("The line 'Card 1 of 3' should remain visible."))
        self.assertFalse(so("The text 'We take cards.' should disappear."))
        self.assertFalse(so("The text 'We take cash.' should appear."))
        self.assertFalse(so("The count should be 11, not 2."))

    def test_waits_a_moment_before_saying_nothing_happened(self):
        with open(self.page, "w", encoding="utf-8") as f:
            f.write("<!doctype html><title>T</title><button onclick=\"let n=5;setInterval(()=>t.textContent=--n,1000)\">Start</button><p id=t>5</p>")
        plan = [{"quote": "a lamp", "steps": [{"do": "click", "then": "4"}]}]
        _, r = self.run_check(self.Brain(plan, [("click", 1, "")]))
        self.assertIn("4", r["checks"][0]["record"]["steps"][0]["page"])

    def test_is_it_fixed(self):
        stuck = self.PAGE.replace("color:#fff", "color:#000").replace("n++;", "")

        def save(html):
            with open(self.page, "w", encoding="utf-8") as f:
                f.write(html)
        save(stuck)
        plan = [{"quote": "a switch that counts", "steps": [{"do": "click Switch", "then": "1"}]}]
        c, r = self.run_check(self.Brain(plan, [("click", 1, "")], "Switched 1"))

        def again():
            c.again(r["id"], 0)
            c._thread.join(60)
            return c.report(r["id"])["checks"][0]["again"]
        used = []
        c._brain = lambda: used.append(1) or (self.Brain(plan, []), None, "stand-in")
        a = again()
        self.assertEqual((a["state"], a["saw"], used), ("same", "“Switched 0” stayed the same", []))       # no model needed
        self.assertTrue(c.picture(r["id"], a["record"]["steps"][0]["picture"]).startswith(b"\xff\xd8"))
        save(stuck.replace("Switched '+n", "Switched '+(++n)").replace("<h1>", "<button>New</button><h1>"))   # fixed, and the numbers moved
        a = again()
        self.assertEqual((a["state"], a["saw"], used), ("fixed", "“Switched 0” became “Switched 1”", [1]))
        c._brain = lambda: (self.Brain(plan, [], "Switched 1"), None, "stand-in")
        save(stuck.replace("Switched '+n", "Switched '+77"))                                       # changed, still wrong
        self.assertEqual(again()["state"], "other")
        save(stuck.replace("Switch</button>", "Toggle</button>"))
        a = again()
        self.assertEqual(a["state"], "unsure")
        self.assertIn('button "Switch"', a["saw"])
        for k in (1, -1):
            with self.assertRaises(self.checks.Refused):
                c.again(r["id"], k)

    def test_facts_need_no_model(self):
        plan = [{"quote": "a lamp", "steps": [{"do": "look", "then": "ok"}]}]
        _, r = self.run_check(self.Brain(plan, []))
        self.assertEqual((r["verdict"], r["checks"][0]["sure"]), ("problem", True))
        self.assertIn("nobody can see", r["checks"][0]["saw"])
        with open(self.page, "w", encoding="utf-8") as f:
            f.write(self.PAGE.replace("color:#fff", "color:#000"))
        _, r = self.run_check(self.Brain(plan, [("click", 2, "")]))
        self.assertIn("crashed", r["checks"][0]["saw"])

    def test_says_when_pages_leave_this_pc(self):
        from murmur import api
        ctl = type("C", (), {})()
        ctl.cfg, ctl.checks = offline_config(), self.checks.Checks(offline_config(), os.path.join(self.tmp, "checks"))
        self.assertEqual(api.Api(ctl).r_check()["judge_at"], "")
        ctl.cfg.update(ask_source={"kind": "openai", "url": "https://api.example.com", "model": "big", "key": "secret"})
        r = api.Api(ctl).r_check()
        self.assertEqual((r["judge_at"], r["judge"]), ("the internet", "big"))
        self.assertNotIn("secret", json.dumps(r))

    def test_stop_and_refusals(self):
        c = self.checks.Checks(offline_config(), os.path.join(self.tmp, "checks"))
        for target, request in (("https://example.com", "a shop with a cart"), ("", "a shop with a cart"), (self.page, "hi"),
                                (os.path.join(self.tmp, "no.html"), "a shop with a cart"), ("localhost:9", "a shop with a cart")):
            with self.assertRaises(self.checks.Refused):
                c.start(target, request)
        brain = self.Brain([{"quote": "a lamp", "steps": [{"do": "wait", "then": "ok"}]}], [("wait", 0, "")] * 5)
        c._brain = lambda: (brain, None, "stand-in")
        c.start(self.page, "a lamp with a switch")
        with self.assertRaises(self.checks.Refused):
            c.start(self.page, "a lamp with a switch")             # one at a time
        c.stop(wait=30)
        self.assertFalse(c.status()["running"])
        with open(self.page, "w", encoding="utf-8") as f:
            f.write(self.PAGE.replace("color:#fff", "color:#000"))
        slow = self.Brain([{"quote": "a lamp", "steps": [{"do": "click", "then": "ok"}]}], [("click", 1, "")])
        slow.before = lambda: None
        think, busy = slow.fill, threading.Event()

        def fill(messages, fmt, tokens=0, seed=0):
            slow.before()                                          # as the real one does before every question
            if "difference" in fmt["properties"]:
                busy.set()
                time.sleep(0.2)
                return {"now": "", "should": "x y z", "shows": "", "difference": "no effect", "instead": "x y z"}
            return think(messages, fmt, tokens, seed)
        slow.fill, slow.wrong = fill, "x y z"
        c._brain = lambda: (slow, None, "stand-in")
        c.start(self.page, "a lamp with a switch")
        self.assertTrue(busy.wait(30))                             # it is thinking...
        t = time.time()
        c.stop(wait=20)
        self.assertLess(time.time() - t, 15)                       # ...and still stops soon
        self.assertFalse(c.status()["running"])
        for bad in ("../x", "20260101-000000/../..", ""):
            with self.assertRaises(self.checks.Refused):
                c.report(bad)


class EditorLive(unittest.TestCase):
    """Uses the real editor when Murmur's private server is up; skipped otherwise."""

    def test_editor_keeps_meaning(self):
        from murmur.cleanup import Cleaner, LLM, kept_share
        cfg = offline_config(llm_enabled=True, dictation_mode="everyday")
        llm = LLM(cfg)
        if not llm.available(quick=True):
            self.skipTest("Murmur's model server is not running")
        said = "um so I think we should uh move the meeting to friday because the client cant make it on thursday"
        out, info = Cleaner(cfg, llm).process(said, {"app": "x.exe", "title": ""})
        self.assertGreaterEqual(kept_share(out, said), 0.67, out)
        self.assertIn("Friday", out)


if __name__ == "__main__":
    unittest.main()
