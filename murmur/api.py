"""Murmur's private local API, used by the main app window (murmur/ui).

Only this PC can reach it (127.0.0.1, random port) and every call needs a random token that is written to
data/api.json for the app window. Nothing here is reachable from the network.
"""
import base64
import datetime
import json
import logging
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .config import DATA

log = logging.getLogger(__name__)
API_FILE = os.path.join(DATA, "api.json")


class Api:
    def __init__(self, ctl):
        self.ctl = ctl
        self.token = secrets.token_urlsafe(24)
        self.server = None
        self._try = None
        self.level = 0.0
        self.pending = {}             # modules waiting for their downloads: id -> models
        self.goto = None              # a page the open app window should show (tray, voice)

    # ------------------------------------------------------------------ server
    def start(self):
        api = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj):
                body = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _handle(self, method):
                if not secrets.compare_digest(self.headers.get("X-Murmur-Token", ""), api.token):
                    return self._send(403, {"error": "forbidden"})
                u = urlparse(self.path)
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                body = {}
                if method == "POST":
                    n = int(self.headers.get("Content-Length") or 0)
                    body = json.loads(self.rfile.read(n) or b"{}") if n else {}
                fn = getattr(api, "r_" + u.path.strip("/").replace("/", "_"), None)
                if fn is None:
                    return self._send(404, {"error": "no such call"})
                try:
                    self._send(200, fn(**q, **body))
                except Exception as e:
                    log.exception("api %s", u.path)
                    self._send(500, {"error": str(e)})

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        port = self.server.server_address[1]
        tmp = API_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"port": port, "token": self.token, "pid": os.getpid()}, f)
        os.replace(tmp, API_FILE)
        threading.Thread(target=self.server.serve_forever, daemon=True, name="api").start()
        log.info("App API ready (local only)")

    def stop(self):
        if self.server:
            self.server.shutdown()
        try:
            os.remove(API_FILE)
        except OSError:
            pass

    # ------------------------------------------------------------------ state
    def r_state(self):
        from .config import edition
        c = self.ctl
        st = c.history.stats()
        done = c.cfg.get("first_run_done")
        if done is None:                     # people who already use Murmur skip the welcome
            done = bool(c.history.all())
            c.cfg.update(first_run_done=done)
        from . import modules as M
        return {"edition": edition(c.cfg), "first_run_done": bool(done),
                "added": [m["id"] for m in M.MODULES if M.is_on(c.cfg, m)],
                "installing": [j["id"] for j in c.installer.status().values() if j["state"] == "running"],
                "stats": st, "week": self._week(), "speech": c.stt.describe(),
                "paused": bool(c.hotkeys.paused), "memory_paused_until": c.memory.paused_until,
                "mode": c.cfg.get("dictation_mode", "prompt"), "languages": c.cfg.get("languages") or [],
                "hotkeys": {k: c.cfg.get(k) for k in ("hotkey_dictate", "hotkey_command", "hotkey_cancel", "hotkey_paste_last")},
                "mouse": bool(c.cfg.get("mouse_buttons", True))}

    def _week(self):
        """Words dictated per day, last 7 days (oldest first)."""
        today = datetime.date.today()
        days = {today - datetime.timedelta(days=i): 0 for i in range(6, -1, -1)}
        for e in self.ctl.history.all():
            if e.get("mode") == "command" or not e.get("ts"):
                continue
            d = datetime.date.fromtimestamp(e["ts"])
            if d in days:
                days[d] += int(e.get("words", 0))
        return [{"day": d.strftime("%a"), "date": d.isoformat(), "words": n} for d, n in days.items()]

    def r_modules(self):
        from . import modules
        out = modules.snapshot(self.ctl.cfg, self.ctl.llm)
        out["hardware"] = modules.hardware()
        out["recommended"] = modules.recommend(out["hardware"])
        out["models_info"] = modules.MODELS_INFO
        out["jobs"] = self.ctl.installer.status()
        out["adding"] = list(self.pending)
        return out

    def r_module(self, id, on):
        from . import modules
        if on:
            installing = self._add([id])
        else:
            self._changed(modules.set_on(self.ctl.cfg, id, False))
            installing = []
        log.info("Module %s %s", id, "added" if on else "removed")
        if not on:
            self.pending.pop(id, None)
        return {"installing": installing, "adding": list(self.pending),
                "modules": modules.snapshot(self.ctl.cfg, self.ctl.llm)["modules"]}

    def r_setup(self, choice, modules=None):
        """The welcome: 'recommended', 'empty', or 'custom' with a list of module ids."""
        from . import modules as M
        if choice == "recommended":
            rec = M.recommend(M.hardware())
            mids, editor = rec["modules"], rec["editor"]
        else:
            mids, editor = (list(modules or []) if choice == "custom" else []), None
        before = self._voice()
        M.apply_setup(self.ctl.cfg, [], None)            # start from nothing
        self.pending.clear()
        if editor:
            self.ctl.cfg.update(llm_model=editor)
        installing = self._add(mids)
        if self._voice() != before:
            self.ctl.settings_changed(reload_model=True)
        log.info("Setup: %s (%d modules, downloading %s)", choice, len(mids), installing or "nothing")
        return {"installing": installing, "modules": M.snapshot(self.ctl.cfg, self.ctl.llm)["modules"]}

    def _voice(self):
        return bool(self.ctl.cfg.get("voice_enabled", True) or self.ctl.cfg.get("audio_memory"))

    def _changed(self, changes):
        voice = "voice_enabled" in changes or "audio_memory" in changes
        self.ctl.settings_changed(reload_model=voice)

    def _add(self, mids):
        """Add modules: at once if their models are here, else after the downloads finish."""
        from . import modules as M
        have = M.models_status(self.ctl.cfg, self.ctl.llm)
        ready, waiting = [], {}
        for mid in mids:
            missing = [n for n in M.models_for(M.requires_all(mid) + [mid]) if not have.get(n)]
            (waiting.__setitem__(mid, missing) if missing else ready.append(mid))
        changes = {}
        for mid in ready:
            changes.update(M.set_on(self.ctl.cfg, mid, True))
        if changes:
            self._changed(changes)
        self.pending.update(waiting)
        models = sorted({n for ms in waiting.values() for n in ms})
        for n in models:
            self.ctl.installer.install(n, then=self._after_install)
        return models

    def _after_install(self):
        from . import modules as M
        have = M.models_status(self.ctl.cfg, self.ctl.llm)
        jobs = self.ctl.installer.status()
        for mid, missing in list(self.pending.items()):
            if all(have.get(n) for n in missing):
                self.pending.pop(mid, None)
                self._changed(M.set_on(self.ctl.cfg, mid, True))
                log.info("Module %s added (downloaded)", mid)
            elif any(jobs.get(n, {}).get("state") == "error" for n in missing):
                self.pending.pop(mid, None)

    def r_install_status(self):
        return {"jobs": self.ctl.installer.status()}

    def r_install(self, model):
        self.ctl.installer.install(model)
        return {"jobs": self.ctl.installer.status()}

    def r_config(self, **set_):
        if set_:
            self.ctl.cfg.update(**set_)
            self.ctl.settings_changed()
        out = dict(self.ctl.cfg.data)
        for k, v in out.items():                     # server keys stay on this side
            if isinstance(v, dict) and v.get("key"):
                out[k] = dict(v, key="•" * 8)
        return out

    def r_edition(self, name):
        from .config import apply_edition, edition
        apply_edition(self.ctl.cfg, name)
        return {"edition": edition(self.ctl.cfg)}

    # ------------------------------------------------------------------ history
    def r_history(self, limit=200, q=""):
        from .history import audio_path
        items = list(reversed(self.ctl.history.all()))
        if q:
            ql = q.lower()
            items = [e for e in items if ql in (e.get("text") or "").lower() or ql in (e.get("raw") or "").lower()]
        out = []
        items = [e for e in items if not e.get("text_deleted")]        # only numbers left: nothing to show
        for e in items[:int(limit)]:
            out.append({k: e.get(k) for k in ("ts", "app", "mode", "style", "raw", "text", "words", "duration",
                                              "total_seconds", "language", "failed")} |
                       {"audio": bool(audio_path(e.get("audio")))})
        return {"items": out}

    def r_audio(self, ts):
        from .history import audio_path
        e = next((x for x in self.ctl.history.all() if str(x.get("ts")) == str(ts)), None)
        p = audio_path(e.get("audio")) if e else ""
        if not p:
            return {"error": "no recording"}
        with open(p, "rb") as f:
            return {"wav": base64.b64encode(f.read()).decode()}

    def r_learn(self, **_):
        from .history import suggest_terms
        c = self.ctl.cfg
        hidden = set(c.get("dictionary_ignored") or [])
        return {"words": [w for w in suggest_terms(self.ctl.history.all(), c.get("dictionary"), c.get("replacements"))
                          if w not in hidden]}

    # ------------------------------------------------------------------ memory
    def r_memory(self):
        m = self.ctl.memory
        try:
            st = m.stats()
        except Exception:
            st = {"entries": 0, "mb": 0, "frames": 0, "since": None}
        return {"stats": st, "on": bool(self.ctl.cfg.get("screen_memory")), "paused_until": m.paused_until,
                "days": m.days_with_data() if st.get("entries") or st.get("frames") else []}

    def r_memory_search(self, q):
        hits = self.ctl.memory.search(q, limit=80) if q.strip() else []
        return {"hits": hits}

    def r_memory_pause(self, minutes):
        self.ctl.memory.pause(float(minutes))
        return {"paused_until": self.ctl.memory.paused_until}

    def r_memory_forget(self, confirm=False):
        if confirm is not True:
            return {"error": "not confirmed"}
        self.ctl.memory.forget_all()
        return {"ok": True}

    def r_timeline(self, at=None):
        self.ctl.show_timeline(float(at) if at else None)
        return {"ok": True}

    # ------------------------------------------------------------------ agent
    def r_skills(self):
        from .skills import Skills, describe
        return {"items": [{"name": s["name"], "steps": [describe(x) for x in s["steps"]], "said": s.get("said", "")}
                          for s in Skills().load()]}

    def r_skills_run(self, name):
        from .skills import Skills
        sk = Skills(self.ctl.reminders)
        s = sk.find(name, cutoff=0.99)
        if s:
            threading.Thread(target=sk.run, args=(s,), daemon=True).start()
        return {"ok": bool(s)}

    def r_skills_delete(self, name):
        from .skills import Skills
        return {"ok": bool(Skills().delete(name))}

    def r_notes(self, notes=None):
        from . import ask
        if notes is not None:
            ask.write_notes([n.strip() for n in notes if n.strip()])
        return {"notes": ask.read_notes()}

    def r_reminders(self):
        return {"items": self.ctl.reminders.pending()}

    def r_reminders_cancel(self, id):
        self.ctl.reminders.cancel(id)
        return {"items": self.ctl.reminders.pending()}

    # ------------------------------------------------------------------ try your voice (first run)
    def r_try_start(self):
        """Record from the microphone until try_stop (shown in the app; nothing is typed anywhere)."""
        c = self.ctl
        if c.recorder.active:
            return {"error": "Already recording"}
        self._try = time.time()
        c.recorder.start()
        return {"ok": True}

    def r_try_stop(self):
        c = self.ctl
        cap = c.recorder.stop()
        if cap is None:
            return {"error": "Nothing was recorded"}
        t = time.time()
        audio = cap.audio()
        if not c.model_ready.is_set() and not c.model_ready.wait(90):
            return {"error": "Speech recognition isn't ready yet. Try again in a moment."}
        c.stt.ensure_loaded()
        raw, info = c.stt.transcribe(audio, hotwords=c.cleaner.hotwords())
        text, cinfo = c.cleaner.process(raw, {"app": "murmur", "title": "Try it"}) if raw else ("", {})
        return {"raw": raw, "text": text, "seconds": round(time.time() - t, 2), "duration": round(len(audio) / 16000, 1),
                "language": info.get("language")}

    def r_nav(self):
        page, self.goto = self.goto, None
        return {"page": page}

    def r_level(self):
        return {"level": self.level, "recording": bool(self.ctl.recorder.active)}

    # ------------------------------------------------------------------ settings that need more than a config write
    STYLES = ["neutral", "casual", "formal", "code", "prompt", "verbatim"]

    def r_options(self):
        from . import startup
        try:
            mics = [{"id": i, "name": n} for i, n in self.ctl.microphones()]
        except Exception:
            mics = []
        return {"microphones": mics, "startup": startup.is_enabled(), "styles": self.STYLES}

    def r_settings(self, **new):
        """Save settings from the app, checking hotkeys first. Applies them at once."""
        from . import winapi
        c = self.ctl.cfg
        for k in ("hotkey_dictate", "hotkey_command", "hotkey_paste_last", "hotkey_mode_toggle"):
            if k in new:
                try:
                    winapi.parse_hotkey(new[k])
                except ValueError as e:
                    return {"error": str(e), "key": k}
        if new.get("mouse_dictate_button") in ("x1", "x2"):         # the other side button presses Enter
            new["mouse_enter_button"] = "x2" if new["mouse_dictate_button"] == "x1" else "x1"
        if "start_with_windows" in new:
            from . import startup
            startup.set_enabled(bool(new["start_with_windows"]))
        reload_model = any(k in new and new[k] != c.get(k) for k in ("whisper_model", "whisper_model_cpu", "device"))
        mic_changed = "microphone" in new and new["microphone"] != c.get("microphone")
        c.update(**new)
        if mic_changed and not self.ctl.recorder.active:
            try:
                self.ctl.recorder._close(force=True)      # the next dictation opens the new microphone
            except Exception:
                log.exception("closing the old microphone")
        self.ctl.settings_changed(reload_model=reload_model)
        return {"ok": True, "reloading": reload_model}

    # ------------------------------------------------------------------ timeline
    def r_timeline_day(self, date=None):
        import datetime as _dt
        from .timeline import app_color, day_items, nice_app
        m = self.ctl.memory
        day = _dt.date.fromisoformat(date) if date else _dt.date.today()
        items = []
        for it in day_items(m, day):
            items.append({"kind": it["kind"], "id": it["id"], "ts": it["ts"], "app": nice_app(it["app"]),
                          "title": it.get("title") or "", "color": app_color(it["app"]),
                          "text": (it.get("text") or "")[:4000] if it["kind"] == "text" else ""})
        return {"date": day.isoformat(), "items": items, "days": m.days_with_data()}

    def r_frame(self, id):
        """One screenshot (JPEG, base64) and its text. Only from Murmur's own screenshot folder."""
        m = self.ctl.memory
        with m._lock:
            row = m._open().execute("SELECT path, text FROM frames WHERE id = ?", (int(id),)).fetchone()
        if not row:
            return {"error": "deleted"}
        root = os.path.realpath(m.frames_dir)
        path = os.path.realpath(os.path.join(root, row[0]))
        if not path.startswith(root + os.sep) or not os.path.isfile(path):
            return {"error": "deleted"}
        with open(path, "rb") as f:
            return {"jpg": base64.b64encode(f.read()).decode(), "text": row[1] or ""}

    def r_timeline_delete(self, since, until, confirm=False):
        if confirm is not True:
            return {"error": "not confirmed"}
        self.ctl.memory.delete_range(float(since), float(until))
        log.info("Timeline: deleted %.0f min", (float(until) - float(since)) / 60)
        return {"ok": True}

    # ------------------------------------------------------------------ type to Murmur
    def r_ask(self, text):
        """The same as saying "Murmur, <text>", typed in the app. Actions it offers come back as buttons."""
        text = (text or "").strip()
        if not text:
            return {"error": "empty"}
        t = time.time()
        try:
            answer = self.ctl.asker.handle(text)
        except Exception as e:
            log.warning("typed ask failed: %s", e)
            return {"text": "The model didn't respond. Try again in a moment.", "seconds": round(time.time() - t, 1)}
        out = {"seconds": round(time.time() - t, 1), "buttons": []}
        if isinstance(answer, dict):
            out["text"] = answer.get("text", "")
            if answer.get("timeline"):
                out["timeline"] = answer["timeline"]
            act = answer.get("action")
            if act:
                acts = act if isinstance(act, list) else [act]
                key = secrets.token_hex(6)
                self._actions = {key: acts}                  # only the latest answer's buttons stay valid
                out["buttons"] = [{"key": key, "i": i, "label": a[0] if isinstance(a, tuple) else "Do it"}
                                  for i, a in enumerate(acts)]
        else:
            out["text"] = str(answer)
        log.info("typed ask | %.2fs", time.time() - t)
        return out

    def r_ask_button(self, key, i):
        acts = getattr(self, "_actions", {}).get(key)
        if not acts or not 0 <= int(i) < len(acts):
            return {"error": "That button has expired. Ask again."}
        a = acts[int(i)]
        fn = a[1] if isinstance(a, tuple) else a
        res = fn()
        self._actions = {}
        return {"ok": True, "text": res if isinstance(res, str) else ""}

    # ------------------------------------------------------------------ model sources (your own server)
    def r_sources(self):
        from . import sources
        c = self.ctl.cfg
        out = {}
        for job, title in sources.JOBS.items():
            sp = sources.spec(c, job)
            if sp.get("key"):
                sp["key"] = "•" * 8                   # never sent back to the page
            out[job] = {"title": title, "spec": sp,
                        "builtin_model": c.get("llm_model" if job == "editor" else "ask_model")}
        return {"jobs": out}

    def _with_key(self, job, spec):
        from . import sources
        if spec.get("key") == "•" * 8:                  # unchanged: keep the saved one
            spec["key"] = sources.spec(self.ctl.cfg, job).get("key", "")
        return spec

    def r_sources_test(self, job, **spec):
        from . import sources
        return sources.test(self._with_key(job, spec))

    def r_sources_set(self, job, **spec):
        from . import sources
        if job not in sources.JOBS or spec.get("kind") not in sources.KINDS:
            return {"error": "unknown job or kind"}
        spec = self._with_key(job, {k: str(v).strip() for k, v in spec.items() if k in ("kind", "url", "model", "key")})
        if spec["kind"] != "builtin" and not (spec.get("url") and spec.get("model")):
            return {"error": "Add the server's address and pick a model first"}
        if spec["kind"] == "builtin":
            spec = {"kind": "builtin"}
        self.ctl.cfg.update(**{job + "_source": spec})
        log.info("%s now uses %s", sources.JOBS[job], spec["kind"] if spec["kind"] == "builtin"
                 else f"{spec['kind']} at {sources.where(spec['url'])}")
        self.ctl.settings_changed()
        return {"ok": True}

    # ------------------------------------------------------------------ voice replies (the Speaking slot)
    def r_voice(self):
        from .kokoro import VOICES, voice_label
        from .modules import kokoro_ready
        c = self.ctl.cfg
        try:
            win = self.ctl.voice.windows.list()
        except Exception as e:
            log.warning("Windows voices: %s", e)
            win = []
        server = dict(c.get("voice_server") or {})
        if server.get("key"):
            server["key"] = "•" * 8
        return {"on": bool(c.get("voice_replies")), "engine": c.get("voice_engine", "windows"),
                "speed": float(c.get("voice_speed", 1.0)),
                "windows": [{"id": v["id"], "name": v["name"].replace("Microsoft ", "").replace(" Desktop", " (older)"),
                             "lang": v["lang"][:2].lower()} for v in win],
                "windows_en": c.get("voice_windows_en", ""), "windows_ru": c.get("voice_windows_ru", ""),
                "kokoro_ready": kokoro_ready(), "kokoro": c.get("voice_kokoro", "af_heart"),
                "kokoro_voices": [{"id": v, "name": voice_label(v)} for v in VOICES], "server": server}

    def _voice_spec(self, kw):
        c = self.ctl.cfg
        out = {}
        if kw.get("engine") in ("windows", "kokoro", "server"):
            out["voice_engine"] = kw["engine"]
        for k in ("windows_en", "windows_ru", "kokoro"):
            if isinstance(kw.get(k), str):
                out["voice_" + k] = kw[k]
        if kw.get("speed") is not None:
            out["voice_speed"] = max(0.5, min(2.0, float(kw["speed"])))
        if isinstance(kw.get("server"), dict):
            sv = {k: str(v).strip() for k, v in kw["server"].items() if k in ("url", "key", "model", "voice")}
            if sv.get("key") == "•" * 8:
                sv["key"] = (c.get("voice_server") or {}).get("key", "")
            out["voice_server"] = sv
        return out

    def r_voice_test(self, lang="en", **kw):
        """Say a sample out loud with these settings (not saved). You pressed Test, so it plays even if replies are off."""
        from .voice import SAMPLE, Voice
        trial = type("Cfg", (), {})()
        merged = dict(self.ctl.cfg.data, **self._voice_spec(kw))
        trial.get = lambda k, d=None: merged.get(k, d)
        v = Voice(trial)
        v.windows = self.ctl.voice.windows              # reuse the running helper
        try:
            audio, rate = v.synth(SAMPLE["ru" if lang == "ru" else "en"], "ru" if lang == "ru" else "en")
        except Exception as e:
            return {"error": f"Couldn't make that voice speak: {e}"[:240]}
        import sounddevice as sd
        self.ctl.voice.stop()
        sd.play(audio, rate)
        return {"ok": True, "seconds": round(len(audio) / rate, 1)}

    def r_voice_set(self, on=None, **kw):
        spec = self._voice_spec(kw)
        if spec.get("voice_engine") == "server" and not (spec.get("voice_server") or {}).get("url"):
            return {"error": "Add the speech server's address first"}
        if on is not None:
            spec["voice_replies"] = bool(on)
        self.ctl.cfg.update(**spec)
        log.info("Voice replies: %s, %s", "on" if self.ctl.cfg.get("voice_replies") else "off",
                 self.ctl.cfg.get("voice_engine"))
        return {"ok": True}

    # ------------------------------------------------------------------ shareable stats (numbers only, never text)
    def r_share(self, period="week"):
        return share_stats(self.ctl.history.all(), period)

    # ------------------------------------------------------------------ misc
    # ------------------------------------------------------------------ check and save points
    def _told(self, fn, *a, **k):
        """Run something that may refuse with a sentence for the person."""
        from . import checks, savepoints
        try:
            return fn(*a, **k)
        except (checks.Refused, savepoints.Refused) as e:
            return {"error": str(e)}

    def r_check(self):
        from . import sources
        s = sources.spec(self.ctl.cfg, "ask")
        away = "" if s["kind"] == "builtin" else sources.where(s.get("url", ""))        # who gets to read the app's pages
        return self.ctl.checks.status() | {"reports": self.ctl.checks.list()[:30], "judge_at": away, "judge": s.get("model", "") if away else ""}

    def r_check_apps(self):
        from .checks import running_apps
        return {"apps": running_apps(skip={self.server.server_address[1]} if self.server else ())}

    def r_check_status(self):
        return self.ctl.checks.status()

    def r_check_start(self, target, request):
        return self._told(self.ctl.checks.start, target, request)

    def r_check_again(self, id, k):
        return self._told(self.ctl.checks.again, id, k)

    def r_check_stop(self):
        self.ctl.checks.stop()
        return {"ok": True}

    def r_check_report(self, id):
        return self._told(self.ctl.checks.report, id)

    def r_check_picture(self, id, name):
        return self._told(lambda: {"jpg": base64.b64encode(self.ctl.checks.picture(id, name)).decode()})

    def r_check_delete(self, id, confirm=False):
        if confirm is not True:
            return {"error": "not confirmed"}
        return self._told(self.ctl.checks.delete, id) or {"ok": True}

    def r_save(self, folder=""):
        s = self.ctl.savepoints
        projects = s.projects()
        folder = folder or next((p["folder"] for p in projects if p["exists"]), "")
        out = {"projects": projects, "folder": folder, "points": [], "auto": folder in (self.ctl.cfg.get("savepoint_folders") or [])}
        return out | (self._told(lambda: {"points": s.list(folder)}) if folder else {})

    def r_save_create(self, folder, label=""):
        return self._told(lambda: {"point": self.ctl.savepoints.create(folder, label)})

    def r_save_compare(self, folder, id):
        return self._told(self.ctl.savepoints.compare, folder, id)

    def r_save_restore(self, folder, id, confirm=False):
        if confirm is not True:
            return {"error": "not confirmed"}
        return self._told(self.ctl.savepoints.restore, folder, id)

    def r_save_auto(self, folder, on):
        """Save this project by itself whenever something changed."""
        def go():
            from .savepoints import check_folder
            f = check_folder(folder)
            now = [x for x in self.ctl.cfg.get("savepoint_folders") or [] if x != f]
            self.ctl.cfg.update(savepoint_folders=now + ([f] if on else []))
            return {"ok": True}
        return self._told(go)

    def r_save_forget(self, folder, confirm=False):
        if confirm is not True:
            return {"error": "not confirmed"}
        self.r_save_auto(folder, False)
        self.ctl.savepoints.delete_project(folder)
        return {"ok": True}

    def r_action(self, name, **kw):
        c = self.ctl
        if name == "pause":
            c.set_paused(not c.hotkeys.paused)
        elif name == "open_data":
            os.startfile(DATA)
        elif name == "mode":
            c.toggle_mode()
        elif name == "first_run_done":
            c.cfg.update(first_run_done=True)
        else:
            return {"error": "unknown action"}
        return self.r_state()


def share_stats(entries, period="week", today=None):
    """What the share card shows. Only counts: no dictated text, no window titles. App names are included
    for the card's opt-in "Show my apps" switch."""
    import collections
    today = today or datetime.date.today()
    n_days = 30 if period == "month" else 7
    first = today - datetime.timedelta(days=n_days - 1)
    items = [e for e in entries if e.get("mode") != "command" and e.get("style") != "ask" and e.get("ts")]
    if items and period == "month":       # new users: the month starts on their first dictation, not with empty days
        first = max(first, min(today - datetime.timedelta(days=6), datetime.date.fromtimestamp(min(e["ts"] for e in items))))
        n_days = (today - first).days + 1
    per_day = collections.OrderedDict((first + datetime.timedelta(days=i), 0) for i in range(n_days))
    words = secs = n = 0
    langs, apps = collections.Counter(), collections.Counter()
    for e in items:
        d = datetime.date.fromtimestamp(e["ts"])
        if d in per_day:
            w = int(e.get("words", 0))
            per_day[d] += w
            words += w
            secs += float(e.get("duration", 0) or 0)
            n += 1
            if e.get("language"):
                langs[e["language"]] += w
            if e.get("app"):
                apps[e["app"]] += w
    active = {datetime.date.fromtimestamp(e["ts"]) for e in items}
    streak, d = 0, today if today in active else today - datetime.timedelta(days=1)
    while d in active:
        streak += 1
        d -= datetime.timedelta(days=1)
    total_words = sum(int(e.get("words", 0)) for e in items)
    return {"period": period if period == "month" else "week", "words": words, "dictations": n,
            "wpm": round(words / (secs / 60)) if secs > 3 else 0,
            "saved_minutes": max(0, round(words / 40 - secs / 60)),
            "streak": streak, "total_words": total_words,
            "days": [{"date": k.isoformat(), "day": k.strftime("%a"), "words": v} for k, v in per_day.items()],
            "languages": {k: p for k, p in ((k, round(v / words * 100)) for k, v in langs.most_common(3)) if p} if words else {},
            "apps": [a for a, _ in apps.most_common(3)]}
