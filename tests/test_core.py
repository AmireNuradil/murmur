"""Murmur's regression tests. Run:  .venv\\Scripts\\python.exe -m unittest discover -s tests -v

Fast and offline (no microphone, no GPU, nothing opened on screen, nothing written to data/), except
`EditorLive`, which uses Murmur's private model server when it is running and is skipped otherwise.
"""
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

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import murmur  # noqa: E402
from murmur.config import Config  # noqa: E402


def offline_config(**over):
    c = Config()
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


class ScreenpipeAsMemory(unittest.TestCase):
    """Screenpipe as the Memory slot, against a stand-in that follows Screenpipe's documented API."""
    @classmethod
    def setUpClass(cls):
        import datetime as _dt
        import http.server
        import urllib.parse as up
        now = time.time()
        iso = lambda t: _dt.datetime.fromtimestamp(t, _dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows = [{"type": "OCR", "content": {"frame_id": 100 + k, "timestamp": iso(now - 300 * k), "app_name": "Google Chrome",
                 "window_name": f"Physics notes {k}", "text": f"chapter {k} momentum and energy", "browser_url":
                 "https://example.com/physics" if k == 3 else None}} for k in range(30)]
        rows.append({"type": "Audio", "content": {"chunk_id": 7, "timestamp": iso(now - 60), "transcription":
                     "the test moved to thursday", "speaker": {"name": "Bob"}}})
        rows.sort(key=lambda r: r["content"]["timestamp"], reverse=True)
        cls.calls = calls = []

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body, ctype="application/json"):
                b = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                u = up.urlparse(self.path)
                qs = {k: v[0] for k, v in up.parse_qs(u.query).items()}
                calls.append((u.path, qs, self.headers.get("X-Screenpipe-Agent")))
                if u.path == "/health":
                    return self._send(200, {"status": "healthy"})
                if self.headers.get("Authorization") != "Bearer sp-key":
                    return self._send(403, {"error": "forbidden"})
                if u.path == "/search":
                    if "start_time" not in qs:
                        return self._send(400, {"error": "start_time required"})
                    start = _dt.datetime.fromisoformat(qs["start_time"].replace("Z", "+00:00")).timestamp()
                    end = _dt.datetime.fromisoformat(qs["end_time"].replace("Z", "+00:00")).timestamp() if "end_time" in qs else now + 9
                    ct, q = qs.get("content_type", "all"), qs.get("q", "").lower()
                    hit = [r for r in rows
                           if start <= _dt.datetime.fromisoformat(r["content"]["timestamp"].replace("Z", "+00:00")).timestamp() <= end
                           and (ct == "all" or (ct == "ocr") == (r["type"] == "OCR"))
                           and q in json.dumps(r["content"]).lower()]
                    off, lim = int(qs.get("offset", 0)), min(20, int(qs.get("limit", 10)))
                    return self._send(200, {"data": hit[off:off + lim], "pagination": {"total": len(hit)}})
                if u.path.endswith("/context"):
                    return self._send(200, {"text": "frame text here"})
                if u.path.startswith("/frames/"):
                    return self._send(200, b"\x89PNG fake", "image/png")
                self._send(404, {})

        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def sp(self, key="sp-key"):
        from murmur.screenpipe import ScreenpipeMemory
        return ScreenpipeMemory(self.url, key)

    def test_connect_and_key(self):
        self.assertTrue(self.sp().health()["ok"])
        self.assertIn("screenpipe auth token", self.sp("wrong").health()["error"])
        from murmur.screenpipe import ScreenpipeMemory
        self.assertIn("isn't answering", ScreenpipeMemory("127.0.0.1:1").health()["error"])
        self.assertTrue(all(c[2] == "murmur" for c in self.calls))           # fixed client id, nothing personal

    def test_reads_like_murmurs_memory(self):
        sp = self.sp()
        hits = sp.search("momentum")
        self.assertEqual(len(hits), 30)                                       # paged past Screenpipe's 20
        self.assertIn("momentum", hits[0]["snippet"])
        self.assertEqual(sp.search_any(["thursday"])[0]["title"], "🔊 Bob")    # what was heard
        recent = sp.recent(minutes=20)
        self.assertTrue(any(r["text"].startswith("URL: https://example.com/physics") for r in sp.recent(minutes=60)))
        self.assertTrue(recent and all(r["ts"] >= time.time() - 20 * 60 - 5 for r in recent))
        self.assertEqual(sp.find_links(["physics"])[0]["url"], "https://example.com/physics")
        tl = sp.timeline(time.time() - 3600)
        self.assertEqual([t["title"] for t in tl][-1], "Physics notes 0")
        frames = sp.frames(time.time() - 7000, time.time() + 60)   # rows every 5 min: 0..23
        self.assertEqual(len(frames), 24)
        self.assertEqual(sp.frame_image(100), (b"\x89PNG fake", "image/png"))
        self.assertEqual(sp.frame_text(100), "frame text here")

    def test_switching_the_slot(self):
        from murmur import api as api_mod, ask, memory, screenpipe
        cfg = offline_config(screen_memory=True)
        mem = memory.ScreenMemory(cfg)
        self.assertIs(screenpipe.reader(cfg, mem), mem)
        self.assertTrue(mem.enabled)
        cfg.update(memory_source={"kind": "screenpipe", "url": self.url, "key": "sp-key"})
        self.assertFalse(mem.enabled)                                          # nothing recorded twice
        asker = ask.Asker(cfg, None, mem)
        self.assertIsInstance(asker.mem(), screenpipe.ScreenpipeMemory)
        self.assertIn("momentum", ask.build_context("what was the momentum chapter", asker.mem()))

        class Ctl:
            pass
        c = Ctl()
        c.cfg, c.memory = cfg, mem
        a = api_mod.Api(c)
        self.assertEqual(a.r_memory_source()["spec"]["key"], "••••••••")      # never sent to the page
        self.assertTrue(a.r_memory_source_test(url=self.url, key="••••••••")["ok"])
        self.assertEqual(a.r_frame(101)["mime"], "image/png")
        self.assertEqual(len(a.r_memory_search("energy")["hits"]), 30)
        a.r_memory_source_set("builtin")
        self.assertTrue(mem.enabled)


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
