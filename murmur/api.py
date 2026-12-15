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
        return {"edition": edition(c.cfg), "first_run_done": bool(done),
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
        return out

    def r_module(self, id, on):
        from . import modules
        changed = modules.set_on(self.ctl.cfg, id, bool(on))
        log.info("Module %s %s", id, "on" if on else "off")
        return {"changed": changed, "modules": modules.snapshot(self.ctl.cfg, self.ctl.llm)["modules"]}

    def r_config(self, **set_):
        if set_:
            self.ctl.cfg.update(**set_)
            self.ctl.settings_changed()
        return self.ctl.cfg.data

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
        for e in items[:int(limit)]:
            out.append({k: e.get(k) for k in ("ts", "app", "mode", "style", "raw", "text", "words", "duration",
                                              "total_seconds", "language")} |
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
        if not c.model_ready.is_set():
            c.model_ready.wait(60)
        c.stt.ensure_loaded()
        raw, info = c.stt.transcribe(audio, hotwords=c.cleaner.hotwords())
        text, cinfo = c.cleaner.process(raw, {"app": "murmur", "title": "Try it"}) if raw else ("", {})
        return {"raw": raw, "text": text, "seconds": round(time.time() - t, 2), "duration": round(len(audio) / 16000, 1),
                "language": info.get("language")}

    def r_level(self):
        return {"level": self.level, "recording": bool(self.ctl.recorder.active)}

    # ------------------------------------------------------------------ misc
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
