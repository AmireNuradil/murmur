"""Compile the AI models' graphics-card code ahead of time, so you never wait for it.

New NVIDIA cards get the model engine's code compiled by the driver the first time each piece runs. That
takes 20-50 s after every update of the engine or the driver, and used to land on the next dictation or
question (measured: 48.6 s with nothing compiled, 1.8 s once it is). The driver keeps the result in a cache.

- Murmur's model server has its own cache folder (data/gpu-cache), so other programs can't push it out.
- After Murmur starts, or the engine changes, each model answers a made-up text once, in the background.
- Press the hotkey meanwhile and this stops at once; that dictation is cleaned on the processor (~1 s)
  and the compiling goes on later (LLM.plan() asks `pending()`).
- The big Ask model is only done while you're away from the PC, plugged in, with no model of yours loaded.
"""
import http.client
import json
import logging
import os
import socket
import threading
import time
from urllib.parse import urlsplit

from .config import DATA

log = logging.getLogger("murmur.warmup")

CACHE = os.path.join(DATA, "gpu-cache")
ASK_FREE_MB = 4000          # Ask's engine splits a model that doesn't fit, but below this it isn't worth it
AWAY_SECONDS = 180

_LINE = "On Friday Alice said um the report is due at 3:45, so Bob brings item 12 and we uh meet there. "
TEXTS = (_LINE * 25, _LINE)          # a long and a short text use different pieces of the engine


def server_env():
    """Settings for Murmur's model server: its own cache of compiled code, 1 GB at most (about 30 MB per engine)."""
    os.makedirs(CACHE, exist_ok=True)
    return {"CUDA_CACHE_PATH": CACHE, "CUDA_CACHE_MAXSIZE": str(1 << 30)}


class Warmup:
    def __init__(self, llm):
        self.llm = llm
        self.running = None          # the model being compiled right now
        self._sock = None
        self._cancelled = False
        self._fails = {}
        self._engine = (None, "")    # (server process, its id)
        self._lock = threading.Lock()

    # -- what is compiled already
    def _stamp(self):
        return os.path.join(CACHE, "ready.json")

    def engine(self):
        """Changes whenever compiled code stops being valid: engine version + driver. '' if unknown."""
        proc = self.llm._proc
        if proc is None or proc.poll() is not None:
            return ""                                     # not started by us: it doesn't use our cache
        if self._engine[0] is not proc:
            try:
                import requests
                v = requests.get(self.llm.url + "/api/version", timeout=2).json()["version"]
                driver = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvcuda.dll")
                self._engine = (proc, f"{v} / {int(os.path.getmtime(driver))}")
            except Exception:
                return ""
        return self._engine[1]

    def _done(self, engine):
        try:
            with open(self._stamp(), encoding="utf-8") as f:
                d = json.load(f)
            return d["models"] if d["engine"] == engine else []
        except Exception:
            return []

    def pending(self, model):
        """True if this model's code still has to be compiled, and we can do it (NVIDIA card, our server)."""
        from . import gpu
        if self._fails.get(model, 0) >= 2 or gpu.free_mb() is None:
            return False                                  # can't: use the model the normal way
        engine = self.engine()
        return bool(engine) and model not in self._done(engine)

    # -- compiling
    def run(self, model, options):
        """Compile one model's code. True when finished, False if it was stopped or failed."""
        with self._lock:
            engine = self.engine()
            if not engine:
                return False
            self._cancelled, self.running = False, model
            t = time.time()
            try:
                for text in TEXTS:
                    self._generate(model, text, options)
                if self._cancelled:
                    raise ConnectionAbortedError
                done = self._done(engine)
                tmp = self._stamp() + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump({"engine": engine, "models": done + [model]}, f)
                os.replace(tmp, self._stamp())
                log.info("graphics card code ready for %s (%.0fs)", model, time.time() - t)
                return True
            except Exception as e:
                if self._cancelled:
                    log.info("compiling for %s paused after %.0fs: you're using Murmur", model, time.time() - t)
                else:
                    self._fails[model] = self._fails.get(model, 0) + 1
                    log.warning("compiling for %s failed: %s", model, e)
                return False
            finally:
                self.running = self._sock = None

    def _generate(self, model, text, options):
        u = urlsplit(self.llm.url)
        conn = http.client.HTTPConnection(u.hostname, u.port, timeout=240)
        try:
            conn.connect()
            self._sock = conn.sock
            if self._cancelled:
                raise ConnectionAbortedError
            conn.request("POST", "/api/chat", json.dumps({
                "model": model, "stream": True, "keep_alive": "5s",
                "messages": [{"role": "user", "content": text}],
                "options": dict(options, temperature=0, num_predict=24)}), {"Content-Type": "application/json"})
            r = conn.getresponse()
            body = r.read()
            if r.status != 200 or b'"done":true' not in body:
                raise RuntimeError(f"HTTP {r.status}")
        finally:
            conn.close()

    def cancel(self):
        """Stop now: closing the connection makes the server drop the request."""
        s = self._sock
        if self.running:
            self._cancelled = True
            if s is not None:
                try:
                    s.shutdown(socket.SHUT_RDWR)      # tells the server
                except OSError:
                    pass
                try:
                    socket.close(s.detach())          # and wakes our own waiting thread, even if the server is stuck
                except OSError:
                    pass

    # -- when
    def step(self, ask_model=None):
        """Compile the next thing that needs it and may run now. Called at start and while Murmur is idle."""
        from . import gpu
        cfg, llm = self.llm.cfg, self.llm
        editor = cfg.get("llm_model") or ""
        if cfg.get("llm_enabled", True) and not llm.external and self.pending(editor):
            if (gpu.free_mb() or 0) >= int(cfg.get("llm_gpu_need_mb", 2600)) and llm.has_model():
                return self.run(editor, llm.gpu_options())
            return False
        if not ask_model:
            return False
        from .ask import link_user_model, text_only
        runs = text_only(ask_model, llm.models_dir)
        if self.pending(runs) and away() and not llm.user_models_on_gpu() and (gpu.free_mb() or 0) >= ASK_FREE_MB:
            if link_user_model(ask_model, llm.models_dir):
                return self.run(text_only(ask_model, llm.models_dir), {"num_ctx": 8192})
        return False


def away():
    """Nobody has touched the PC for a while, and it isn't running on its battery."""
    from .memory import idle_seconds
    try:
        import psutil
        b = psutil.sensors_battery()
        if b is not None and not b.power_plugged:
            return False
    except Exception:
        pass
    return idle_seconds() >= AWAY_SECONDS
