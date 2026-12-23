"""Check: "is it really done?" Runs the witness on an app on this PC and keeps the report with its pictures.

- Only apps on this PC: a server like localhost:3000, or an .html file. It really uses the app (adds, changes and
  deletes things in it), so it never touches a live website.
- One check at a time, in the background, stoppable. It has its own model server, so dictation keeps working
  while it runs (the cleanup model moves to the processor, about a second slower).
- Reports and pictures stay in data/checks, encrypted for your Windows account, for 30 days.
"""
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.parse

import requests

from .config import DATA

log = logging.getLogger("murmur.checks")

ROOT = os.path.join(DATA, "checks")
PORT = 11437                      # the checker's own model server
KEEP_DAYS = 30


class Refused(Exception):
    """Shown to the person as it is."""


def target_url(target):
    """What to open, from what the person gave: an address on this PC, a port, or an .html file (or its folder)."""
    t = (target or "").strip().strip('"')
    if not t:
        raise Refused("Choose the app first.")
    if os.path.isdir(t):
        t = os.path.join(t, "index.html")
        if not os.path.isfile(t):
            raise Refused("There is no index.html in that folder. If the app has to be started first, start it and give its address.")
    if os.path.isfile(t):
        if not t.lower().endswith((".html", ".htm")):
            raise Refused("That isn't a page. Choose an .html file, or give the address of the running app.")
        import pathlib
        return pathlib.Path(os.path.abspath(t)).as_uri()
    if re.match(r"^[a-zA-Z]:[\\/]", t):
        raise Refused("I can't find that file.")
    if re.fullmatch(r"\d{2,5}", t):
        t = "localhost:" + t
    if "://" not in t:
        t = "http://" + t
    from .browser import on_this_pc
    if not on_this_pc(t):
        raise Refused("Murmur only checks apps that run on this PC. It really presses the buttons, so on a live website it could change or delete real things.")
    return t


def answers(url):
    """The page's title if something shows a web page there, else None."""
    try:
        with requests.get(url, timeout=(0.4, 1.5), stream=True, allow_redirects=True) as r:
            if "html" not in r.headers.get("Content-Type", "").lower() or r.status_code >= 400:
                return None
            text = next(r.iter_content(20000), b"").decode("utf-8", "replace")
        m = re.search(r"(?is)<title[^>]*>(.*?)</title>", text)
        return re.sub(r"\s+", " ", m.group(1)).strip()[:80] if m else ""
    except (requests.RequestException, UnicodeError):
        return None


def running_apps(skip=()):
    """Web apps being served on this PC right now: [{"url", "title", "by"}]."""
    import psutil
    seen, ports = {}, {}
    try:
        for c in psutil.net_connections("tcp"):
            if c.status == psutil.CONN_LISTEN and c.laddr.ip in ("127.0.0.1", "::1", "0.0.0.0", "::") and c.pid:
                ports.setdefault(c.laddr.port, c.pid)
    except Exception:
        return []
    me = {os.getpid()}
    todo = []
    for port, pid in sorted(ports.items()):
        try:
            name = psutil.Process(pid).name().lower()
        except psutil.Error:
            continue
        # tools people build web apps with; not Windows services, browsers or games
        if pid in me or port in skip or not re.match(r"(node|bun|deno|python|pythonw|py|ruby|php|java|dotnet|go|nginx|httpd|caddy|vite|next|esbuild|uvicorn)", name):
            continue
        todo.append((port, name))

    def look(port, name):
        title = answers(f"http://localhost:{port}/")
        if title is not None:
            seen[port] = {"url": f"http://localhost:{port}/", "title": title or f"localhost:{port}", "by": name.replace(".exe", "")}
    ts = [threading.Thread(target=look, args=x, daemon=True) for x in todo[:40]]
    for t in ts:
        t.start()
    for t in ts:
        t.join(3)
    return [seen[p] for p in sorted(seen)]


class _Cfg:
    """Murmur's settings, with the checker's own model server instead of the one for dictation."""

    def __init__(self, cfg):
        self.cfg = cfg

    def get(self, key, default=None):
        if key == "llm_parallel":
            from .witness import AT_ONCE
            return AT_ONCE
        return f"http://127.0.0.1:{PORT}" if key == "llm_url" else {"kind": "builtin"} if key == "editor_source" else self.cfg.get(key, default)


class Checks:
    def __init__(self, cfg, root=None):
        self.cfg, self.root = cfg, root or ROOT
        self._lock = threading.Lock()
        self._now = None            # the running check, for the app window
        self._stop = threading.Event()
        self._thread = None
        self._open = None, None     # the hidden browser and the model server of a running check
        self.on_done = lambda report: None

    # ------------------------------------------------------------------ run
    def start(self, target, request):
        request = re.sub(r"\s+", " ", request or "").strip()
        url = target_url(target)
        if len(request.split()) < 3:
            raise Refused("Tell me what you asked your AI for, in a sentence or two. That's what I check it against.")
        if len(request) > 3000:
            raise Refused("That's very long. Give me the part you want checked, in a few sentences.")
        if url.startswith("http") and answers(url) is None:
            raise Refused("Nothing answers at that address. Start your app first.")
        with self._lock:
            if self._thread and self._thread.is_alive():
                raise Refused("A check is already running.")
            self._stop.clear()
            rid = time.strftime("%Y%m%d-%H%M%S")
            while os.path.exists(os.path.join(self.root, rid)):
                rid += "0"
            os.makedirs(os.path.join(self.root, rid))
            from .history import protect
            protect(self.root)
            protect(os.path.join(self.root, rid))
            self._now = {"id": rid, "ts": time.time(), "url": url, "request": request, "stage": "start", "check": None, "plan": [], "steps": [], "picture": None}
            self._thread = threading.Thread(target=self._run, args=(rid, url, request), daemon=True, name="check")
            self._thread.start()
        return self.status()

    def again(self, rid, k):
        """"Is it fixed?": the same steps as in an earlier report, for one of its problems."""
        r = self.report(rid)
        k = int(k)
        if not 0 <= k < len(r["checks"]) or r["checks"][k]["state"] not in ("problem", "look"):
            raise Refused("There is nothing to check again here.")
        if r["url"].startswith("http") and answers(r["url"]) is None:
            raise Refused("Nothing answers at that address. Start your app first.")
        if not all("action" in s for s in r["checks"][k]["record"]["steps"]):
            raise Refused("This report is too old for that. Do a full check again.")
        with self._lock:
            if self._thread and self._thread.is_alive():
                raise Refused("A check is already running.")
            self._stop.clear()
            self._now = {"id": rid, "ts": time.time(), "url": r["url"], "request": r["request"], "stage": "again", "check": k, "plan": [], "steps": [], "picture": None}
            self._thread = threading.Thread(target=self._run_again, args=(r, k), daemon=True, name="check-again")
            self._thread.start()
        return self.status()

    def _run_again(self, r, k):
        from .browser import Browser, clean_up_leftovers
        from .witness import Stopped, is_it_fixed
        held, error, out = {}, "", None
        d = os.path.join(self.root, r["id"])

        def brain():                                 # only if the page really changed: else no model is needed at all
            held["brain"], held["server"], _ = self._brain()
            self._open = held.get("browser"), held["server"]

            def tell_stop():
                if self._stop.is_set():
                    raise Stopped()
            held["brain"].before = tell_stop
            return held["brain"]

        def seen(step, page, rec):
            if self._stop.is_set():
                raise Stopped()
            self._picture(d, {"check": k, "rec": rec, "step": step, "page": page}, "again-")
        try:
            clean_up_leftovers()
            held["browser"] = Browser()
            self._open = held["browser"], None
            out = is_it_fixed(brain, lambda: held["browser"].page(r["url"]), r["request"], r["checks"][k], seen)
        except Stopped:
            error = "stopped"
        except Refused as e:
            error = str(e)
        except Exception as e:
            log.exception("check again failed")
            error = f"The check broke off: {e}"[:200]
        finally:
            self._open = None, None
            for x in (held.get("browser") and held["browser"].close, held.get("server") and held["server"].stop_server):
                try:
                    x and x()
                except Exception:
                    log.exception("closing after a check")
        if out:
            with open(os.path.join(d, "report.json"), encoding="utf-8") as f:
                saved = json.load(f)
            saved["checks"][k]["again"] = out | {"ts": time.time()}
            tmp = os.path.join(d, "report.tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(saved, f, ensure_ascii=False)
            os.replace(tmp, os.path.join(d, "report.json"))
            log.info("check again: %s", out["state"])
        with self._lock:
            self._now |= {"stage": "done", "error": error}

    def status(self):
        with self._lock:
            running = bool(self._thread and self._thread.is_alive())
            return {"running": running} | ({"now": dict(self._now)} if self._now else {})

    def stop(self, wait=0):
        self._stop.set()
        t = self._thread
        if wait and t:
            t.join(wait)
            if t.is_alive():                    # Murmur is quitting: don't leave 6 GB of graphics memory in use
                browser, server = self._open
                for p in (browser and browser.proc, server and server._proc):
                    if p and p.poll() is None:
                        subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, creationflags=0x08000000)

    def tidy(self):
        """At start: a browser or model server that a killed Murmur left behind in the middle of a check."""
        from .browser import clean_up_leftovers
        from .cleanup import LLM
        clean_up_leftovers()
        LLM(_Cfg(self.cfg))._stop_leftover()

    def _brain(self):
        """The model that judges: yours if you chose one for Ask on the Models page, else Murmur's own. (brain, server or None, name)"""
        from . import sources
        from .witness import Brain
        if sources.external(self.cfg, "ask"):
            s = sources.Source(sources.spec(self.cfg, "ask"))
            return Brain(source=s), None, s.model
        from .ask import link_user_model, text_only
        from .cleanup import LLM
        model = self.cfg.get("ask_model")
        server = LLM(_Cfg(self.cfg))
        if not server.ensure_server():
            raise Refused("Murmur's model server isn't installed yet. Add “Ask Murmur” in Modules first.")
        if not link_user_model(model, server.models_dir):
            server.stop_server()
            raise Refused("Checking needs the Ask model. Download it in Modules, or choose your own model on the Models page.")
        return Brain(server.url, text_only(model, server.models_dir)), server, model

    def _run(self, rid, url, request):
        from .browser import Browser, clean_up_leftovers
        from .witness import Stopped, witness
        t0, server, browser, model = time.time(), None, None, ""
        d = os.path.join(self.root, rid)
        report = {"id": rid, "ts": t0, "url": url, "title": "", "request": request, "verdict": "unsure", "checks": [], "error": ""}
        kept = []

        def tell_stop():
            if self._stop.is_set():
                raise Stopped()

        def tell(stage, **k):
            tell_stop()
            with self._lock:
                n = self._now
                n["stage"], n["at"], n["of"] = stage, k.get("at"), k.get("of")
                if stage == "planned":
                    n["plan"] = [{"quote": c["quote"], "state": ""} for c in k["checks"]]
                    kept.extend(k["checks"])
                if k.get("check") is not None:
                    n["check"] = k["check"]
                if stage == "try":
                    n["steps"] = []
                if stage == "judged":
                    n["plan"][k["check"]] |= {f: k["result"][f] for f in ("state", "saw", "should")}
            if stage == "step":
                self._picture(d, k)

        try:
            clean_up_leftovers()
            brain, server, model = self._brain()
            brain.before = lambda: tell_stop()
            browser = Browser()
            self._open = browser, server
            report["title"] = self._title(browser, url)
            report["verdict"], _ = witness(brain, lambda: browser.page(url), request, tell)
        except Stopped:
            report["error"] = "stopped"
        except Refused as e:
            report["error"] = str(e)
        except Exception as e:
            log.exception("check failed")
            report["error"] = f"The check broke off: {e}"[:200]
        finally:
            self._open = None, None
            for x in (browser and browser.close, server and server.stop_server):
                try:
                    x and x()
                except Exception:
                    log.exception("closing after a check")
        report["checks"] = [c for c in kept if c.get("record")]
        for c in report["checks"]:
            c.setdefault("state", "unsure")
            c.setdefault("saw", "I didn't finish this one.")
            c.setdefault("should", "")
            c.setdefault("step", None)
        if report["error"] and any(c["state"] == "problem" for c in report["checks"]):
            report["verdict"] = "problem"
        report |= {"seconds": round(time.time() - t0), "model": model}
        if report["error"] == "stopped" and not report["checks"]:
            shutil.rmtree(d, ignore_errors=True)
        else:
            tmp = os.path.join(d, "report.tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(report, f, ensure_ascii=False)
            os.replace(tmp, os.path.join(d, "report.json"))
        log.info("check: %s, %d tried, %ds%s", report["verdict"], len(report["checks"]), report["seconds"], f" ({report['error'][:60]})" if report["error"] else "")
        with self._lock:
            self._now |= {"stage": "done", "error": report["error"], "verdict": report["verdict"]}
        try:
            self.on_done(report)
        except Exception:
            log.exception("after a check")

    @staticmethod
    def _title(browser, url):
        p = browser.page(url)
        try:
            return p.look()[2] or urllib.parse.urlparse(url).netloc or os.path.basename(urllib.parse.unquote(url))
        finally:
            p.close()

    def _picture(self, d, k, prefix=""):
        """Keep what the page looked like after this step, and show it to the app window."""
        rec, step = k["rec"], k["step"]
        name = f"{prefix}c{k['check']}s{len(rec['steps'])}.jpg"
        try:
            with open(os.path.join(d, name), "wb") as f:
                f.write(k["page"].picture())
        except Exception:
            log.debug("picture", exc_info=True)
            name = None
        (step if step is not None else rec)["picture"] = name
        with self._lock:
            self._now["picture"] = name
            self._now["steps"] = [s["did"] for s in rec["steps"]]
            self._now["point"] = step and step.get("point")

    # ------------------------------------------------------------------ reports
    def _folder(self, rid):
        if not re.fullmatch(r"\d{8}-\d{6,}", str(rid)):
            raise Refused("There is no such report.")
        return os.path.join(self.root, rid)

    def report(self, rid):
        from .witness import for_your_ai
        try:
            with open(os.path.join(self._folder(rid), "report.json"), encoding="utf-8") as f:
                r = json.load(f)
        except (OSError, ValueError):
            raise Refused("There is no such report.")
        for c in r["checks"]:
            if c["state"] in ("problem", "look"):
                c["for_ai"] = for_your_ai(r["request"], c)
        return r

    def list(self):
        out = []
        for rid in sorted(os.listdir(self.root), reverse=True) if os.path.isdir(self.root) else []:
            try:
                r = self.report(rid)
            except (Refused, KeyError):
                continue
            out.append({k: r[k] for k in ("id", "ts", "url", "title", "request", "verdict", "error", "seconds")} |
                       {"problems": sum(c["state"] == "problem" for c in r["checks"]), "looks": sum(c["state"] == "look" for c in r["checks"]), "tried": len(r["checks"])})
        return out

    def picture(self, rid, name):
        if not re.fullmatch(r"(?:again-)?c\d+s\d+\.jpg", str(name)):
            raise Refused("There is no such picture.")
        with open(os.path.join(self._folder(rid), name), "rb") as f:
            return f.read()

    def delete(self, rid):
        with self._lock:
            if self._thread and self._thread.is_alive() and self._now and self._now["id"] == rid:
                raise Refused("This check is still running.")
        shutil.rmtree(self._folder(rid), ignore_errors=True)

    def prune(self, days=KEEP_DAYS):
        n, limit = 0, time.time() - days * 86400
        for rid in os.listdir(self.root) if os.path.isdir(self.root) else []:
            d = os.path.join(self.root, rid)
            if re.fullmatch(r"\d{8}-\d{6,}", rid) and os.path.getmtime(d) < limit:
                shutil.rmtree(d, ignore_errors=True)
                n += 1
        return n

