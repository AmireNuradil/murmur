"""Murmur — local, unlimited voice dictation for Windows."""
import logging
import logging.handlers
import os
import queue
import re
import sys
import threading
import time
import tkinter as tk

from PIL import Image, ImageDraw, ImageTk

from . import winapi
from .config import DATA, LOG_PATH, Config, edition

log = logging.getLogger("murmur")


def make_icon(size=64, color=(255, 77, 94)):
    ss = 4
    S = size * ss
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse([0, 0, S - 1, S - 1], fill=(24, 24, 30, 255))
    bars = [0.35, 0.65, 1.0, 0.65, 0.35]
    bw = S * 0.09
    gap = S * 0.045
    total = len(bars) * bw + (len(bars) - 1) * gap
    x = (S - total) / 2
    for b in bars:
        h = S * 0.5 * b
        d.rounded_rectangle([x, S / 2 - h / 2, x + bw, S / 2 + h / 2], radius=bw / 2, fill=color + (255,))
        x += bw + gap
    return im.resize((size, size), Image.LANCZOS)


class Job:
    def __init__(self, audio, mode, ctx, enter=False):
        self.audio, self.mode, self.ctx, self.enter = audio, mode, ctx, enter


class Controller:
    def __init__(self, root, cfg):
        from .audio import Recorder, Sounds
        from .cleanup import Cleaner, LLM
        from .history import History
        from .hotkeys import HotkeyEngine
        from .mouse import MouseButtons
        from .overlay import Overlay
        from .popup import Popup
        from .stt import Transcriber

        self.root, self.cfg = root, cfg
        self.uiq = queue.Queue()
        self.overlay = Overlay(root, cfg)
        self.overlay.on_click = self._indicator_click
        self.popup = Popup(root, cfg, self)
        self.stt = Transcriber(cfg)
        self.llm = LLM(cfg)
        self.cleaner = Cleaner(cfg, self.llm)
        self.history = History(cfg)
        self.sounds = Sounds(cfg)
        from .api import Api
        from .installer import Installer
        self.api = Api(self)
        self.installer = Installer(self)

        def level(rms):                         # the indicator's waveform + the app's mic test meter
            self.api.level = rms
            self.overlay.push_level(rms)
        self.recorder = Recorder(cfg, on_level=level, on_live=self._mic_live)
        self.hotkeys = HotkeyEngine(cfg, self)
        from .memory import ScreenMemory
        self.memory = ScreenMemory(cfg)
        from .ask import Asker
        from .reminders import Reminders
        self.reminders = Reminders(on_due=self._reminder_due)
        self.asker = Asker(cfg, self.llm, self.memory, self.reminders)
        from .voice import Voice
        self.voice = Voice(cfg)                # voice replies (off unless you turn them on)
        from .checks import Checks
        from .savepoints import SavePoints
        self.savepoints = SavePoints()
        self.checks = Checks(cfg)             # "is it really done?": uses an app your AI made, in a hidden browser
        self.checks.on_done = self._check_done
        self.asker.savepoints, self.asker.open_page = self.savepoints, self.open_app
        threading.Thread(target=self.checks.tidy, daemon=True, name="checks-tidy").start()
        self.mouse = MouseButtons(self.hotkeys.mouse_events)
        self.jobs = queue.Queue()
        self.model_ready = threading.Event()
        self.mode = "dictate"
        self.rec_ctx = None
        self.last_ctx = None
        self.last_text = ""
        self.busy = 0
        self.cancel_gen = 0
        self.tray = None
        self._photo = None

    # ------------------------------------------------------------------ plumbing
    def ui(self, fn, *a, **kw):
        self.uiq.put((fn, a, kw))

    def _pump(self):
        try:
            while True:
                fn, a, kw = self.uiq.get_nowait()
                self._ui_busy = time.time()
                try:
                    fn(*a, **kw)
                except Exception:
                    log.exception("ui call failed")
        except queue.Empty:
            pass
        # fast while things happen, relaxed when idle (a new request waits at most 60 ms)
        self.root.after(15 if time.time() - getattr(self, "_ui_busy", 0) < 2 else 60, self._pump)

    def tray_photo(self):
        if self._photo is None:
            self._photo = ImageTk.PhotoImage(make_icon(64))
        return self._photo

    def microphones(self):
        from .audio import list_microphones
        return list_microphones()

    def start(self):
        icon_path = os.path.join(DATA, "murmur.ico")
        if not os.path.exists(icon_path):
            make_icon(256).save(icon_path, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (256, 256)])
        self.root.after(15, self._pump)
        threading.Thread(target=self._load_models, daemon=True, name="loader").start()
        threading.Thread(target=self._worker, daemon=True, name="worker").start()
        threading.Thread(target=self._janitor, daemon=True, name="janitor").start()
        self.memory.start()
        try:
            self.api.start()
        except Exception:
            log.exception("app API")
        from .listen import AudioMemory
        self._gpu_check = (0.0, False)

        def gpu_taken():                       # your own models in VRAM: wait (checked at most every 20 s)
            t, v = self._gpu_check
            if time.time() - t > 20:
                try:
                    v = bool(self.llm.user_models_on_gpu())
                except Exception:
                    v = False
                self._gpu_check = (time.time(), v)
            return v
        self.audio_memory = AudioMemory(self.cfg, self.memory, self.stt,
                                        busy=lambda: self.busy > 0 or self.recorder_active(), gpu_taken=gpu_taken,
                                        quiet=lambda: self.voice.speaking)
        self.audio_memory.start()
        from . import actions
        actions.prefetch()                     # app list for "Murmur, open …" (Store apps take ~2 s to list)
        self.reminders.start()
        self.hotkeys.start()
        self._configure_mouse()
        self.mouse.start()
        self._start_tray()

    def _load_models(self, only_stt=False):
        if not self.cfg.get("voice_enabled", True) and not self.cfg.get("audio_memory"):
            self.stt.unload()                    # no module needs speech: load nothing, use no VRAM
            log.info("Dictation not added: speech model not loaded")
            return
        self.model_ready.clear()
        try:
            self.stt.load(status=lambda m: self.ui(self.overlay.set_persistent, m))
            self.model_ready.set()
            self.ui(self.overlay.set_persistent, "")
            self.ui(self.overlay.flash, f"Ready · hold {self.cfg.get('hotkey_dictate')} to talk", 3.5)
        except Exception as e:
            log.exception("model load failed")
            self.ui(self.overlay.set_persistent, "")
            self.ui(self.overlay.flash, f"Speech model failed: {e}"[:90], 8)
            return
        if only_stt or not self.cfg.get("llm_enabled", True):
            return
        if self.llm.external:
            log.info("Cleanup uses your own server (%s); Murmur's model server isn't started for it", self.llm.model_name())
            return
        # Only start the (tiny, idle) Ollama server here. The AI model itself is loaded into
        # VRAM on demand when you press the hotkey, and unloaded again after llm_keep_alive.
        if self.llm.ensure_server():
            if not self.llm.has_model():
                self.ui(self.overlay.flash, f"AI model {self.cfg.get('llm_model')} not downloaded – basic cleanup", 5)
            else:
                self.llm.warm_file_cache()
                self.llm.warmup.step()           # after an engine update: compile its code now, not while you wait
        else:
            log.info("Ollama not available; using rule-based cleanup")

    def _configure_mouse(self):
        on = bool(self.cfg.get("mouse_buttons", True)) and not self.hotkeys.paused and self.cfg.get("voice_enabled", True)
        self.mouse.configure([self.cfg.get("mouse_dictate_button", "x1"),
                              self.cfg.get("mouse_enter_button", "x2")], on)

    def set_paused(self, paused):
        self.hotkeys.paused = paused
        self._configure_mouse()   # paused -> side buttons work as Back/Forward again
        self.ui(self.overlay.flash, "Paused" if paused else "Listening", 1.5)

    def settings_changed(self, reload_model=False):
        self.hotkeys.reload()
        self._configure_mouse()
        self.ui(self.overlay.reposition)
        if reload_model:
            threading.Thread(target=self._load_models, kwargs={"only_stt": True}, daemon=True).start()
        elif self.cfg.get("llm_enabled"):
            threading.Thread(target=self.llm.ensure_server, daemon=True).start()
        if self.tray:
            self.tray.update_menu()

    # ------------------------------------------------------------------ hotkey callbacks (hotkey thread)
    def on_start(self, mode):
        self.mode = mode
        self.ui(self.overlay.set_state, "recording", mode, False)   # instant feedback; mic opens in parallel
        self.voice.stop()                                            # you talk: Murmur stops talking
        self.rec_ctx = winapi.foreground()
        self.recorder.start(on_fail=self._mic_failed)
        if self.model_ready.is_set() and not self.stt.loaded:
            # speech model was resting (idle): load it again while you speak
            threading.Thread(target=self.stt.ensure_loaded, daemon=True, name="stt-reload").start()
        if self.cfg.get("llm_enabled") and self.cfg.get("default_style") != "verbatim":
            threading.Thread(target=self._prepare_llm, daemon=True, name="llm-prep").start()

    def _mic_live(self):
        """The microphone is really recording now (instant when it was still warm)."""
        self.sounds.play("start")
        self.ui(self.overlay.set_live, True)

    def _mic_failed(self, e):
        log.error("mic: %s", e)
        self.sounds.play("error")
        self.ui(self.overlay.set_state, "idle", None, False)
        self.ui(self.overlay.flash, "Microphone unavailable – is another app or antivirus blocking it?", 5)

    def _prepare_llm(self):
        """While you speak: restart Murmur's AI server if it vanished, else preload the editor."""
        if not self.llm.available(quick=True):
            self.llm.revive()
        elif self.cfg.get("llm_preload_on_press", True):
            self.llm.preload()

    def on_mode(self, mode):
        self.mode = mode
        self.ui(self.overlay.set_state, "recording", mode)

    def on_handsfree(self):
        self.ui(self.overlay.set_state, "recording", None, True)

    def on_stop(self, enter=False):
        if not self.recorder.active:
            return
        audio = self.recorder.stop()     # returns at once; the worker collects the audio
        if audio is None:
            log.info("no dictation: nothing was being recorded")
            return
        self.sounds.play("stop")
        self.busy += 1
        self.ui(self.overlay.set_state, "processing", self.mode, False)
        self.jobs.put(Job(audio, self.mode, self.rec_ctx, enter=enter))

    def on_tapped(self):
        """The talk keys were only tapped: without a word this looks as if Murmur were broken."""
        keys = " + ".join(k.strip().capitalize() for k in (self.cfg.get("hotkey_dictate") or "ctrl+windows").replace("windows", "win").split("+"))
        self.ui(self.overlay.flash, f"Hold {keys} while you talk. Or tap twice, then talk hands-free", 5)

    def on_cancel(self, silent=False):
        was = self.recorder.active
        if was:                                  # a press that gives no text leaves a trace, never what was said
            log.info("no dictation: %s after %.1fs", "short tap or paused" if silent else "cancelled", self.recorder.elapsed())
        self.recorder.cancel()
        if not silent:
            self.cancel_gen += 1
            self.sounds.play("cancel")
            self.ui(self.overlay.set_state, "idle", None, False)
            self.ui(self.overlay.flash, "Cancelled", 1.2)
        elif was:
            self.ui(self._idle_if_free)

    def on_enter(self):
        winapi.wait_modifiers_released()
        winapi.press_enter()

    # ------------------------------------------------------------------ indicator clicks (UI thread)
    def _indicator_click(self, button):
        if button == "right":
            self._position_menu()
            return
        st = self.overlay.state
        if st == "recording":
            # same as pressing the dictate button again: finish and insert
            self.hotkeys.mouse_events.put_nowait(self.cfg.get("mouse_dictate_button", "x1"))
        elif st == "idle":
            if self.popup.visible:
                self.popup.hide()
            elif self.last_text.strip() or self._last_from_history():
                self.popup.show(self.last_text or self._last_from_history(), "last")
            else:
                self.overlay.flash("Nothing dictated yet", 1.5)

    def _last_from_history(self):
        try:
            items = self.history.all()
            return (items[-1].get("text") or "") if items else ""
        except Exception:
            return ""

    def toggle_mode(self, mode=None):
        """Prompt mode <-> Everyday mode (hotkey, tray, right-click on the indicator)."""
        cur = self.cfg.get("dictation_mode", "prompt")
        mode = mode or ("everyday" if cur == "prompt" else "prompt")
        self.cfg.update(dictation_mode=mode)
        self.ui(self.overlay.flash, "Prompt mode (white)" if mode == "prompt" else "Everyday mode (blue)", 1.6)
        self.ui(self.overlay.set_dirty)
        log.info("Mode: %s", mode)
        if self.tray:
            self.tray.update_menu()

    POSITIONS = [("Bottom", "bottom"), ("Top", "top"), ("Left", "left"), ("Right", "right")]
    CORNERS = [("Bottom left", "bottom-left"), ("Bottom right", "bottom-right"),
               ("Top left", "top-left"), ("Top right", "top-right")]

    def set_indicator_position(self, pos):
        self.cfg.update(indicator_position=pos)
        self.overlay.reposition()
        self.overlay.flash("Indicator here", 1.2)

    def _position_menu(self):
        cur = self.cfg.get("indicator_position", "bottom")
        m = tk.Menu(self.root, tearoff=0)
        mvar = tk.StringVar(value=self.cfg.get("dictation_mode", "prompt"))
        m.add_radiobutton(label="Prompt mode — white  (speech → clear AI prompt)", value="prompt", variable=mvar,
                          command=lambda: self.toggle_mode("prompt"))
        m.add_radiobutton(label="Everyday mode — blue  (messages, emails, notes)", value="everyday", variable=mvar,
                          command=lambda: self.toggle_mode("everyday"))
        m.add_separator()
        m.add_command(label="Show last dictation", command=lambda: self._indicator_click("left"))
        m.add_separator()
        var = tk.StringVar(value=cur)
        for label, pos in self.POSITIONS:
            m.add_radiobutton(label=label, value=pos, variable=var, command=lambda p=pos: self.set_indicator_position(p))
        corners = tk.Menu(m, tearoff=0)
        for label, pos in self.CORNERS:
            corners.add_radiobutton(label=label, value=pos, variable=var,
                                    command=lambda p=pos: self.set_indicator_position(p))
        m.add_cascade(label="Corners", menu=corners)
        m.add_separator()
        m.add_command(label="Open Murmur", command=self.open_app)
        pt = winapi.cursor_pos()
        try:
            m.tk_popup(pt[0], pt[1])
        finally:
            m.grab_release()

    def insert_later(self, text):
        """Popup's Insert button: type the text into whatever has focus now."""
        if self.cfg.get("add_trailing_space", True) and not text.endswith((" ", "\n")):
            text += " "

        def _go():
            time.sleep(0.05)
            winapi.wait_modifiers_released()
            self._insert(text)
        threading.Thread(target=_go, daemon=True).start()

    def on_paste_last(self):
        if self.last_text:
            winapi.wait_modifiers_released()
            self._insert(self.last_text)

    # ------------------------------------------------------------------ resources
    def _janitor(self):
        """Give GPU memory back when Murmur isn't being used, so the user's own models get it."""
        from . import gpu
        gpu.free_mb()   # first NVML call is slow (~1 s): do it now, not at the first hotkey press
        try:
            winapi.text_target()   # warm up UI Automation (first call ~60 ms)
        except Exception:
            log.exception("uia warm-up")
        last_prune = 0.0
        while True:
            time.sleep(30)
            try:
                self._model_upkeep()
            except Exception:
                log.exception("model upkeep")
            self._auto_savepoints()
            if time.time() - last_prune > 3600:
                last_prune = time.time()
                try:
                    from .history import prune_audio
                    prune_audio(float(self.cfg.get("audio_keep_days", 7)), float(self.cfg.get("audio_max_mb", 500)))
                except Exception:
                    log.exception("audio prune")
                try:
                    n = self.history.forget_old_text(float(self.cfg.get("history_days", 7) or 0))
                    if n:
                        log.info("History: deleted the text of %d dictations older than %s days", n,
                                 self.cfg.get("history_days", 7))
                    if not self.history.protect_all():
                        log.info("History: Windows encryption isn't available here (Windows Home?)")
                except Exception:
                    log.exception("history prune")
                try:
                    self.checks.prune()
                    self.savepoints.prune()
                except Exception:
                    log.exception("checks prune")
            try:
                mins = float(self.cfg.get("whisper_idle_unload_min", 30) or 0)
                if mins > 0 and self.stt.loaded and self.stt.device == "cuda" and not self.recorder.active \
                        and self.busy == 0 and time.time() - self.stt.last_used > mins * 60:
                    self.stt.unload()
            except Exception:
                log.exception("janitor")

    def _check_done(self, report):
        if report["error"] == "stopped":
            return
        n = sum(c["state"] == "problem" for c in report["checks"])
        self.ui(self.overlay.flash, report["error"][:80] if report["error"] and not n else f"Check done: {n} problem{'s' if n != 1 else ''} found" if n else
                "Check done: one thing to look at" if report["verdict"] == "look" else "Check done: no problem found" if report["verdict"] == "fine" else "Check done: I couldn't tell", 5)

    def _auto_savepoints(self):
        """Projects you chose get a save point by themselves when something changed."""
        if time.time() - getattr(self, "_saved_at", 0) < 60 * float(self.cfg.get("savepoint_minutes", 5) or 5):
            return
        self._saved_at = time.time()
        for folder in self.cfg.get("savepoint_folders") or []:
            try:
                if os.path.isdir(folder):
                    self.savepoints.create(folder, auto=True)
            except Exception as e:
                log.warning("automatic save point: %s", e)

    def _model_upkeep(self):
        """While Murmur is idle: bring its model server back if it died, and compile the models' code."""
        from . import modules, sources
        ask = modules.is_on(self.cfg, modules.module("ask")) and not sources.external(self.cfg, "ask")
        editor = self.cfg.get("voice_enabled", True) and self.cfg.get("llm_enabled", True) and not self.llm.external
        if not (ask or editor) or self.recorder.active or self.busy > 0 or time.time() - self.stt.last_used < 60:
            return
        if not self.llm.available():
            # two minutes first: an engine update stops the server and must be able to replace its files
            self._server_down = getattr(self, "_server_down", 0) + 1
            if self._server_down >= 4 and self.llm._proc is not None:
                self._server_down = 0
                log.info("Murmur's model server was gone; starting it again")
                self.llm.ensure_server()
            return
        self._server_down = 0
        self.llm.warmup.step(ask_model=self.cfg.get("ask_model") if ask else None)

    # ------------------------------------------------------------------ processing
    def _idle_if_free(self):
        if not self.recorder.active:
            self.overlay.set_state("processing" if self.busy > 0 else "idle", None, False)

    def _worker(self):
        while True:
            job = self.jobs.get()
            gen = self.cancel_gen
            try:
                self._process(job, gen)
            except Exception as e:
                log.exception("processing failed")
                self.sounds.play("error")
                self.ui(self.overlay.flash, f"Error: {e}"[:90], 4)
            finally:
                self.busy -= 1
                self.ui(self._idle_if_free)

    def _insert(self, text, keep_clipboard=False):
        if self.cfg.get("insert_method") == "type":
            winapi.type_unicode(text)
            if keep_clipboard:
                winapi.set_clipboard_text(text.strip(), private=False)
        else:
            winapi.paste_text(text, restore=self.cfg.get("restore_clipboard", True) and not keep_clipboard)

    def _process(self, job, gen):
        audio = job.audio.audio()
        dur = len(audio) / 16000
        if dur < 0.3:
            log.info("no dictation: only %.1fs of sound", dur)
            return
        # Safety net, step 1: the recording is saved before anything else can go wrong
        ts0 = time.time()
        rec = ""
        if self.cfg.get("keep_audio", True) and self.cfg.get("keep_history", True):
            from .history import save_audio
            rec = save_audio(audio, ts0)

        def drop_recording():                          # cancelled or silent: nothing worth keeping
            if rec:
                from .history import audio_path
                try:
                    os.remove(audio_path(rec))
                except OSError:
                    pass
        # context: text of the window being dictated into (spelling hints only; never stored or sent).
        # Read WHILE Whisper transcribes: slow apps (WhatsApp) or OCR then cost no extra time.
        ctx_box = {}

        def read_context():
            try:
                if winapi.foreground().get("app") == job.ctx.get("app"):
                    wc = winapi.window_context()
                    if not (wc.get("value") or wc.get("visible")) and self.cfg.get("read_hidden_text", False) \
                            and job.ctx.get("hwnd"):
                        from .ocr import read_hidden            # e.g. the Claude app: names on screen via OCR
                        wc = dict(wc, visible=read_hidden(job.ctx["hwnd"], job.ctx.get("app", ""))[-6000:])
                    ctx_box["context"] = wc
            except Exception as e:
                log.debug("window context unavailable: %s", e)
        ctx_thread = None
        if self.cfg.get("context_from_window", True) and job.mode != "command" and job.ctx is not None:
            ctx_thread = threading.Thread(target=read_context, daemon=True, name="window-context")
            ctx_thread.start()
        selection = ""
        if job.mode == "command":
            winapi.wait_modifiers_released()
            selection = winapi.get_selection()

        if not self.model_ready.is_set():
            self.ui(self.overlay.set_persistent, "Waiting for speech model…")
            self.model_ready.wait()
        t0 = time.time()
        try:
            hot = self.cleaner.hotwords()
        except Exception:
            log.exception("hotwords")                  # never let a word list cost a dictation
            hot = None
        try:
            raw, info = self.stt.transcribe(audio, hotwords=hot)
        except Exception:
            log.exception("transcription failed")
            self.sounds.play("error")
            self.history.add(mode=job.mode, app=(job.ctx or {}).get("app", ""), duration=round(dur, 2), ts=ts0,
                             audio=rec, failed="transcription", words=0)
            self.ui(self.overlay.flash, "Couldn't turn that into text. The recording is kept in History."
                    if rec else "Couldn't turn that into text.", 5)
            return
        if ctx_thread is not None:
            ctx_thread.join(timeout=1.5)               # usually long done; never hold a dictation for it
            if "context" in ctx_box:
                job.ctx = dict(job.ctx, context=ctx_box["context"])
        if gen != self.cancel_gen:
            drop_recording()
            return
        if not raw.strip():
            drop_recording()
            log.info("no dictation: no speech in %.1fs", dur)
            self.ui(self.overlay.flash, "No speech detected", 1.5)
            return

        entry = dict(mode=job.mode, app=(job.ctx or {}).get("app", ""), raw=raw,
                     duration=round(dur, 2), language=info.get("language"),
                     stt_seconds=info.get("stt_seconds"), ts=ts0)
        if rec:
            entry["audio"] = rec
        # Safety net, step 2: whatever fails from here on, what you said still arrives
        done = {"typed": False, "saved": False}
        try:
            self._finish(job, gen, raw, entry, selection, dur, t0, done)
        except Exception as e:
            log.exception("processing failed after transcription")
            self._rescue(job, raw, entry, done, e)

    def _rescue(self, job, raw, entry, done, err):
        """Something broke after speech was recognised: type exactly what was said (dictation), or keep it
        on the clipboard and in History, so a bug never costs your words."""
        self.sounds.play("error")
        text = done.get("text") or raw.strip()
        where = "History"
        if job.mode == "dictate" and not done["typed"]:
            try:
                winapi.wait_modifiers_released()
                self._insert(text + " ")
                done["typed"] = True
                where = "your text box, as you said it"
            except Exception:
                log.exception("rescue insert")
        if not done["typed"]:
            try:
                winapi.set_clipboard_text(text, private=False)
                where = "the clipboard and History"
            except Exception:
                log.exception("rescue clipboard")
        if not done["saved"]:
            try:
                self.history.add(**dict(entry, text=text, style="as said", failed=type(err).__name__,
                                        words=len(re.findall(r"\w+", text))))
            except Exception:
                log.exception("rescue history")
        self.last_text = text
        self.ui(self.overlay.flash, f"Something went wrong; your words are in {where}.", 5)

    def _finish(self, job, gen, raw, entry, selection, dur, t0, done):
        enter = False
        question = self.asker.wake(raw) if job.mode != "command" and self.cfg.get("ask_mode", True) else None
        if question:                       # "Murmur, ..." -> answer in the card, type nothing
            done["typed"] = True           # a question is never typed, even by the safety net
            self.ui(self.overlay.set_persistent, "Thinking…")
            try:
                hwnd = (job.ctx or {}).get("hwnd")
                def whole_window():
                    got = winapi.whole_window_text(hwnd)
                    if len((got or {}).get("text", "").strip()) < 40 and self.cfg.get("read_hidden_text", False):
                        from .ocr import read_hidden
                        got = dict(got or {}, text=read_hidden(hwnd, (job.ctx or {}).get("app", "")))
                    return got
                answer = self.asker.handle(question, (job.ctx or {}).get("context"),
                                           whole_window=whole_window if hwnd else None)
            except Exception as e:
                log.warning("Ask mode failed: %s", e)
                answer = "Sorry, I couldn't answer that (the model didn't respond)."
            finally:
                self.ui(self.overlay.set_persistent, None)
            if gen != self.cancel_gen:
                return
            action = None
            if isinstance(answer, dict) and answer.get("timeline"):
                self.show_timeline(answer["timeline"])
            if isinstance(answer, dict) and answer.get("flash"):      # opened something: a short note is enough
                self.ui(self.overlay.flash, answer["text"], 2.5)
                answer = answer["text"]
            else:
                if isinstance(answer, dict):
                    answer, action = answer["text"], answer.get("action")
                self.ui(self.popup.show, answer, "answer", question, action)
                self.voice.say(answer)
            done["saved"] = True
            self.history.add(**dict(entry, style="ask", text=answer, words=len(re.findall(r"\w+", answer)),
                                    total_seconds=round(time.time() - t0, 2)))
            log.info("ask | %.1fs audio | %.2fs total", dur, time.time() - t0)
            return
        if job.mode == "command":
            text = self.cleaner.command(raw, selection).strip()
            entry["style"] = "command"
            entry["selection_chars"] = len(selection)
        else:
            text, cinfo = self.cleaner.process(raw, job.ctx)
            enter = cinfo.get("enter", False) or job.enter
            entry["style"] = cinfo["style"]
            entry["llm_seconds"] = cinfo.get("llm_seconds", 0)
            if text and self.cfg.get("add_trailing_space", True) and not enter and not text.endswith(("\n", " ")):
                text += " "
        if gen != self.cancel_gen:
            return
        if not text.strip() and not enter:
            self.ui(self.overlay.flash, "Nothing to insert", 1.5)
            return

        winapi.wait_modifiers_released()
        target = winapi.text_target() if self.cfg.get("popup_when_no_textbox", True) else "unknown"
        no_box = target == "no" and bool(text.strip())
        # always type it (a wrong guess must never cost words); if there seems to be no text box,
        # also keep it on the clipboard and show the Copy / Insert card
        if text:
            done["text"] = text.strip()            # if typing fails, the safety net uses the cleaned text
            self._insert(text, keep_clipboard=no_box)
            done["typed"] = True
        if enter and not no_box:
            time.sleep(0.08)
            winapi.press_enter()
        if no_box:
            log.info("No text box found (%s) – showing the card", winapi.text_target_info())
            self.ui(self.popup.show, text, "not_typed")
            entry["no_textbox"] = True
        self.last_text = text
        self.last_ctx = job.ctx
        entry.update(text=text.strip(), words=len(re.findall(r"\w+", text)),
                     total_seconds=round(time.time() - t0, 2))
        self.history.add(**entry)
        done["saved"] = True
        log.info("%s | %.1fs audio | %.2fs total | %s", job.mode, dur, time.time() - t0, entry.get("style"))

    # ------------------------------------------------------------------ tray
    def _start_tray(self):
        import pystray
        ctl = self

        def toggle_pause(icon, item):
            ctl.set_paused(not ctl.hotkeys.paused)

        def toggle_ai(icon, item):
            ctl.cfg.update(llm_enabled=not ctl.cfg.get("llm_enabled"))
            ctl.settings_changed()

        def set_style(name):
            def _f(icon, item):
                ctl.cfg.update(default_style=name)
            return _f

        menu = pystray.Menu(
            pystray.MenuItem("Open Murmur", lambda i, it: ctl.open_app(), default=True),
            pystray.MenuItem("Prompt mode (white)", lambda i, it: ctl.toggle_mode("prompt"), radio=True,
                             checked=lambda it: ctl.cfg.get("dictation_mode", "prompt") == "prompt"),
            pystray.MenuItem("Everyday mode (blue)", lambda i, it: ctl.toggle_mode("everyday"), radio=True,
                             checked=lambda it: ctl.cfg.get("dictation_mode", "prompt") == "everyday"),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Paste last transcript", lambda i, it: threading.Thread(
                target=ctl.on_paste_last, daemon=True).start()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("AI cleanup", toggle_ai, checked=lambda it: bool(ctl.cfg.get("llm_enabled"))),
            pystray.MenuItem("Default style", pystray.Menu(*[
                pystray.MenuItem(s, set_style(s), radio=True,
                                 checked=(lambda s: lambda it: ctl.cfg.get("default_style") == s)(s))
                for s in ("neutral", "formal", "casual", "code", "prompt", "verbatim")])),
            pystray.MenuItem("Smart rewrite (understands what you mean)",
                             lambda i, it: ctl.cfg.update(polish="light" if ctl.cfg.get("polish") == "smart" else "smart"),
                             checked=lambda it: ctl.cfg.get("polish", "smart") == "smart"),
            pystray.MenuItem("Indicator position", pystray.Menu(*[
                pystray.MenuItem(pos, (lambda pos: lambda i, it: (ctl.cfg.update(indicator_position=pos),
                                                               ctl.ui(ctl.overlay.reposition),
                                                               ctl.ui(ctl.overlay.flash, "Indicator here", 1.5)))(pos),
                                 radio=True,
                                 checked=(lambda pos: lambda it: ctl.cfg.get("indicator_position") == pos)(pos))
                for pos in ("bottom", "top", "left", "right", "bottom-left", "bottom-right", "top-left", "top-right")])),
            pystray.MenuItem("Pause (hotkeys + mouse buttons)", toggle_pause, checked=lambda it: ctl.hotkeys.paused),
            pystray.MenuItem("Screen memory", pystray.Menu(
                pystray.MenuItem("Remember what I see", lambda i, it: ctl.cfg.update(
                    screen_memory=not ctl.cfg.get("screen_memory")), checked=lambda it: bool(ctl.cfg.get("screen_memory"))),
                pystray.MenuItem("Pause for 1 hour", lambda i, it: ctl.memory.pause(60),
                                 checked=lambda it: ctl.memory.paused_until > time.time()),
                pystray.MenuItem("Resume", lambda i, it: ctl.memory.pause(0)),
                pystray.MenuItem("Timeline", lambda i, it: ctl.show_timeline()),
                pystray.MenuItem("Search…", lambda i, it: ctl.open_app("memory")))),
            pystray.MenuItem("Edition", pystray.Menu(
                pystray.MenuItem("Light: light, private, local", lambda i, it: ctl.set_edition("light"), radio=True,
                                 checked=lambda it: edition(ctl.cfg) == "light"),
                pystray.MenuItem("Full: screenshots, timeline, agent", lambda i, it: ctl.set_edition("full"), radio=True,
                                 checked=lambda it: edition(ctl.cfg) == "full"))),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Open data folder", lambda i, it: os.startfile(DATA)),
            pystray.MenuItem("Quit Murmur", lambda i, it: ctl.quit()),
        )
        self.tray = pystray.Icon("Murmur", make_icon(64), "Murmur — voice dictation", menu)
        self.tray.run_detached()

    def recorder_active(self):
        return bool(getattr(self.recorder, "active", False))

    def show_timeline(self, at=None):
        self.open_app(f"timeline:{at:.0f}" if at else "timeline")

    def set_edition(self, name):
        """Light / Full for the whole app. Going Full asks first (it keeps screenshots)."""
        from .config import FULL_WARNING, apply_edition
        def go():
            from tkinter import messagebox
            if name == "full" and not messagebox.askyesno("Murmur Full", FULL_WARNING):
                return
            apply_edition(self.cfg, name)
            self.overlay.flash("Murmur Full" if name == "full" else "Murmur Light", 2)
            log.info("Edition: %s", name)
        self.ui(go)

    def _reminder_due(self, text):
        log.info("Reminder due")
        self.ui(self.popup.show, text, "reminder")
        self.ui(self.overlay.flash, "⏰ " + text.split("\n")[0][:60], 6)

    def open_app(self, page=None):
        """The main Murmur app window (its own process, so it costs nothing while closed)."""
        import subprocess
        self.api.goto = page                    # an already open window picks this up within a second
        from .launch import CWD, command
        subprocess.Popen(command("ui", *([page] if page else [])), cwd=CWD, creationflags=0x08000000)

    def quit(self):
        try:
            self.api.stop()
        except Exception:
            pass
        try:
            self.memory.stop()
            self.reminders.stop()
            self.audio_memory.stop()
            self.voice.shutdown()
            try:
                from . import ocr
                if ocr._shared:
                    ocr._shared.stop()
            except Exception:
                pass
            self.checks.stop(wait=5)
            self.llm.stop_server()
            self.mouse.stop()
            self.recorder.shutdown()
            if self.tray:
                self.tray.stop()
        finally:
            self.ui(self.root.destroy)
            threading.Timer(1.5, lambda: os._exit(0)).start()


def setup_logging():
    os.makedirs(DATA, exist_ok=True)
    h = logging.handlers.RotatingFileHandler(LOG_PATH, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(h)
    if sys.stdout is not None:
        root.addHandler(logging.StreamHandler(sys.stdout))


def main():
    setup_logging()
    mutex = winapi.single_instance()
    if mutex is None:
        log.info("Murmur is already running")
        return
    winapi.set_dpi_aware()
    cfg = Config()
    def _startup():
        try:
            from . import startup
            startup.set_enabled(bool(cfg.get("start_with_windows", True)))
        except Exception:
            log.exception("startup shortcut")
    threading.Thread(target=_startup, daemon=True).start()
    root = tk.Tk()
    root.withdraw()
    ctl = Controller(root, cfg)
    ctl.start()
    if "--hub" in sys.argv:                     # old shortcut: open the app window instead
        root.after(500, ctl.open_app)
    if cfg.get("first_run_done") is False or (cfg.get("first_run_done") is None and not ctl.history.all()):
        root.after(1500, ctl.open_app)          # first start: the welcome window
    log.info("Murmur started")
    root.mainloop()


if __name__ == "__main__":
    main()
