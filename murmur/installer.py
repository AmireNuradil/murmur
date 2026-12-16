"""Downloads what a module needs, with progress for the app. One job per model; adding two modules that need
the same model waits for the same download.

- whisper:   faster-whisper speech model from Hugging Face, into data/models (plus NVIDIA's CUDA files on a PC
             with an NVIDIA card that doesn't have them yet; see runtime.py)
- editor:    Murmur's cleanup model (GGUF from this repo's GitHub release), added to Murmur's private Ollama store
- ask_model: hard-linked from your own Ollama if you have it (no copy, no download), else pulled into the private store
Both Ollama models first get Murmur its own small copy of Ollama if this PC has none (runtime.py).
"""
import json
import logging
import os
import subprocess
import threading
import time

import requests

from . import runtime
from .config import DATA, PKG, MODELS

log = logging.getLogger(__name__)
RELEASE = "https://github.com/AmireNuradil/murmur/releases/download/models-2026-12-12/{name}-q8_0.gguf"


ollama_exe = runtime.ollama_exe


def dir_size(path):
    total = 0
    for d, _, names in os.walk(path) if os.path.isdir(path) else []:
        for n in names:
            try:
                total += os.path.getsize(os.path.join(d, n))
            except OSError:
                pass
    return total


def pull_progress(lines):
    """Ollama /api/pull stream -> (completed, total) over all layers, yielded as it goes."""
    layers = {}
    for raw in lines:
        if not raw:
            continue
        msg = json.loads(raw)
        if msg.get("error"):
            raise RuntimeError(msg["error"])
        if msg.get("digest") and msg.get("total"):
            layers[msg["digest"]] = (msg.get("completed", 0), msg["total"])
        yield sum(c for c, _ in layers.values()), sum(t for _, t in layers.values()), msg.get("status", "")


class Installer:
    def __init__(self, ctl):
        self.ctl = ctl
        self.jobs = {}
        self._then = {}
        self._lock = threading.Lock()

    def status(self):
        with self._lock:
            return {k: dict(v) for k, v in self.jobs.items()}

    def busy(self):
        return any(j["state"] == "running" for j in self.status().values())

    def install(self, model, then=None):
        """Start (or join) the download of `model`; `then()` runs when it is ready."""
        from .modules import MODELS_INFO
        with self._lock:
            job = self.jobs.get(model)
            if then and then not in self._then.get(model, []):
                self._then.setdefault(model, []).append(then)
            if job and job["state"] == "running":
                return
            info = MODELS_INFO[model]
            self.jobs[model] = {"id": model, "name": info["name"], "state": "running", "done": 0,
                                "total": int(info["size_gb"] * 1e9), "step": "Starting", "error": ""}
        threading.Thread(target=self._run, args=(model,), daemon=True, name=f"install-{model}").start()

    def _set(self, model, **kw):
        with self._lock:
            self.jobs[model].update(kw)

    def _run(self, model):
        t = time.time()
        try:
            getattr(self, "_" + model)(model)
            self._set(model, state="done", step="Ready", done=self.jobs[model]["total"])
            log.info("Installed %s in %.0f s", model, time.time() - t)
            with self._lock:
                then = self._then.pop(model, [])
            for fn in then:
                try:
                    fn()
                except Exception:
                    log.exception("after install %s", model)
        except Exception as e:
            log.exception("install %s", model)
            with self._lock:
                self._then.pop(model, None)
            self._set(model, state="error", error=str(e)[:200])

    # ------------------------------------------------------------------ engines (only what this PC lacks)
    def _progress(self, model, step):
        self._set(model, step=step, done=0)
        return lambda done, total: self._set(model, done=min(done, total - 1), total=total)

    def _need_cuda(self):
        return self.ctl.cfg.get("device", "auto") != "cpu" and runtime.has_nvidia() and not runtime.has_cuda()

    def _cuda(self, model):
        if self._need_cuda():
            runtime.get_cuda(self._progress(model, "Downloading the graphics card engine"))
            from .stt import _add_cuda_paths
            _add_cuda_paths()                            # usable now, without restarting Murmur

    def _reset_total(self, model):
        from .modules import MODELS_INFO
        self._set(model, done=0, total=int(MODELS_INFO[model]["size_gb"] * 1e9))

    def _ollama(self, model):
        exe = ollama_exe()
        if exe:
            return exe
        gpu = runtime.has_nvidia()
        if gpu:
            self._cuda(model)
        exe = runtime.get_ollama(self._progress(model, "Downloading the model server"), gpu=gpu)
        self._reset_total(model)
        return exe

    def _kokoro(self, model):
        from .kokoro import install
        from .voice import KOKORO_DIR
        install(KOKORO_DIR, self._progress(model, "Downloading the natural voice"))

    # ------------------------------------------------------------------ the three models
    def _whisper(self, model):
        if self._need_cuda():
            self._cuda(model)
            self._reset_total(model)
        from faster_whisper.utils import _MODELS, download_model
        name = self.ctl.cfg.get("whisper_model", "large-v3-turbo")
        repo = _MODELS.get(name, name)
        folder = os.path.join(MODELS, "models--" + repo.replace("/", "--"))
        done = threading.Event()

        def watch():
            while not done.wait(0.5):
                self._set(model, done=min(dir_size(folder), self.jobs[model]["total"] - 1))
        threading.Thread(target=watch, daemon=True).start()
        self._set(model, step="Downloading")
        try:
            download_model(name, cache_dir=MODELS)
        finally:
            done.set()

    def _editor(self, model):
        llm = self.ctl.llm
        name = self.ctl.cfg.get("llm_model")
        exe = self._ollama(model)
        self._set(model, step="Starting the model server")
        if not llm.ensure_server():
            raise RuntimeError("Murmur's model server didn't start")
        if llm.has_model():
            return
        folder = os.path.join(DATA, "editor-models")
        os.makedirs(folder, exist_ok=True)
        gguf = os.path.join(folder, f"{name}-q8_0.gguf")
        if not os.path.exists(gguf):
            self._set(model, step="Downloading")
            with requests.get(RELEASE.format(name=name), stream=True, timeout=30) as r:
                r.raise_for_status()
                total = int(r.headers.get("Content-Length") or 0)
                if total:
                    self._set(model, total=total)
                got = 0
                with open(gguf + ".part", "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
                        got += len(chunk)
                        self._set(model, done=got)
            os.replace(gguf + ".part", gguf)
        self._set(model, step="Adding it to Murmur")
        with open(os.path.join(PKG, "editor.Modelfile"), encoding="utf-8") as f:
            template = f.read()
        modelfile = os.path.join(folder, f"Modelfile.{name}")
        with open(modelfile, "w", encoding="utf-8") as f:
            f.write(template.replace("./out/murmur-editor-v2-q8_0.gguf", gguf))
        env = dict(os.environ, OLLAMA_HOST=llm.url.split("://", 1)[-1])
        out = subprocess.run([exe, "create", name, "-f", modelfile], env=env, capture_output=True, text=True,
                             timeout=600, creationflags=0x08000000)
        if out.returncode:
            raise RuntimeError((out.stderr or out.stdout).strip()[-200:] or "ollama create failed")

    def _ask_model(self, model):
        from .ask import link_user_model
        llm = self.ctl.llm
        name = self.ctl.cfg.get("ask_model")
        self._set(model, step="Looking for it in your Ollama")
        try:
            if link_user_model(name, llm.models_dir):
                return                                # you already have it: shared, nothing downloaded
        except Exception:
            log.info("couldn't share %s from your Ollama; downloading", name)
        self._ollama(model)
        if not llm.ensure_server():
            raise RuntimeError("Murmur's model server didn't start")
        self._set(model, step="Downloading")
        with requests.post(llm.url + "/api/pull", json={"model": name, "stream": True}, stream=True, timeout=60) as r:
            r.raise_for_status()
            for done, total, _ in pull_progress(r.iter_lines()):
                if total:
                    self._set(model, done=done, total=total)
