"""Local speech-to-text with faster-whisper (GPU if possible, CPU fallback)."""
import logging
import os
import re
import site
import threading
import time

import numpy as np

from .config import MODELS

log = logging.getLogger("murmur.stt")


CUDA_DLLS = ("cublas64_12.dll", "cublasLt64_12.dll", "cudart64_12.dll")


def _own_cuda_copy():
    """Murmur's own copy of the CUDA 12 runtime + cuBLAS, taken once from Ollama's install.
    Loading them straight from Ollama's folder made Ollama's auto-updater force-close Murmur
    (Windows Restart Manager closes every app holding the files it replaces)."""
    from .config import DATA
    own = os.path.join(DATA, "cuda")
    if all(os.path.exists(os.path.join(own, f)) for f in CUDA_DLLS):
        return own
    src = os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\lib\ollama\cuda_v12")
    if not all(os.path.exists(os.path.join(src, f)) for f in CUDA_DLLS):
        return None
    try:
        import shutil
        os.makedirs(own, exist_ok=True)
        for f in CUDA_DLLS:
            shutil.copy2(os.path.join(src, f), os.path.join(own, f + ".tmp"))
            os.replace(os.path.join(own, f + ".tmp"), os.path.join(own, f))
        return own
    except Exception:
        return None


def _add_cuda_paths():
    """Make the pip-installed CUDA libraries (cuBLAS / cuDNN) visible to CTranslate2."""
    roots = list(site.getsitepackages())
    try:
        roots.append(site.getusersitepackages())
    except Exception:
        pass
    dirs = [os.path.join(sp, "nvidia", sub, "bin") for sp in roots
            for sub in ("cublas", "cudnn", "cuda_runtime", "cuda_nvrtc")]
    dirs.append(_own_cuda_copy() or os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\lib\ollama\cuda_v12"))
    for p in dirs:
        if os.path.isdir(p):
            os.environ["PATH"] = os.environ.get("PATH", "") + os.pathsep + p
            try:
                os.add_dll_directory(p)
            except Exception:
                pass


_add_cuda_paths()
os.environ.setdefault("CUDA_CACHE_MAXSIZE", "4294967296")   # keep compiled GPU kernels cached
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

# Things Whisper famously "hears" in silence/noise.
HALLUCINATIONS = {
    "thank you", "thank you.", "thanks for watching", "thanks for watching!",
    "thank you for watching", "thank you for watching.", "thank you so much for watching",
    "please subscribe", "you", "bye", "bye.", "so", "okay", ".",
    "subtitles by the amara.org community", "продолжение следует", "спасибо за просмотр",
    "спасибо за внимание", "субтитры сделал dimatorzok", "субтитры создавал dimatorzok",
}
HALLUCINATION_PATTERNS = [
    re.compile(r"(?i)субтитры (сделал|создавал|подготовил)[^.]*"),
    re.compile(r"(?i)редактор субтитров[^.]*"),
    re.compile(r"(?i)amara\.org"),
]


def _norm(s):
    return re.sub(r"[^\w\s]", "", s.lower()).strip()


class Transcriber:
    def __init__(self, cfg):
        self.cfg = cfg
        self.model = None
        self.device = None
        self.model_name = None
        self.last_used = time.time()
        self._spec = None              # (device, compute_type, name) that worked last time
        self._lock = threading.Lock()
        self._load_lock = threading.Lock()

    @property
    def loaded(self):
        return self.model is not None

    def unload(self):
        """Free the model's (V)RAM. The next dictation loads it again (~2-3 s, overlapping speech)."""
        with self._lock:
            if self.model is None:
                return
            self.model = None
        import gc
        gc.collect()
        log.info("Speech model unloaded (idle)")

    def ensure_loaded(self, status=lambda msg: None):
        """Load again after an idle unload (no-op if loaded; concurrent callers wait for one load)."""
        if self.model is not None:
            return
        with self._load_lock:
            if self.model is None:
                self.load(status=status)

    def describe(self):
        if not self.model:
            return f"{self._spec[2]} (resting, loads when you talk)" if self._spec else "not loaded"
        return f"{self.model_name} on {self.device.upper()}"

    def load(self, status=lambda msg: None):
        from faster_whisper import WhisperModel
        import ctranslate2

        want = self.cfg.get("device", "auto")
        attempts = []
        if self._spec and want in ("auto", self._spec[0]) and self._spec[2] == (
                self.cfg.get("whisper_model") if self._spec[0] == "cuda" else self.cfg.get("whisper_model_cpu", "small")):
            attempts.append(self._spec)  # reload after idle: we already know what works
        if want in ("auto", "cuda"):
            try:
                if ctranslate2.get_cuda_device_count() > 0:
                    attempts.append(("cuda", self.cfg.get("compute_type_gpu", "float16"),
                                     self.cfg.get("whisper_model")))
            except Exception:
                log.exception("CUDA probe failed")
        if want == "cpu" or want == "auto" or not attempts:
            attempts.append(("cpu", "int8", self.cfg.get("whisper_model_cpu", "small")))

        last = None
        for dev, ctype, name in attempts:
            try:
                status(f"Loading {name} ({dev.upper()})…")
                t = time.time()
                kw = dict(device=dev, compute_type=ctype, download_root=MODELS,
                          cpu_threads=max(4, (os.cpu_count() or 8) - 2))
                try:
                    # offline first: fast, and works before Wi-Fi is connected at boot
                    m = WhisperModel(name, local_files_only=True, **kw)
                except Exception:
                    status(f"Downloading speech model {name} (one time)…")
                    m = WhisperModel(name, **kw)
                if (dev, ctype, name) != self._spec:
                    # smoke test: exercises cuBLAS/cuDNN so a broken GPU setup fails *now*
                    segs, _ = m.transcribe(np.zeros(SR_TEST, np.float32), language="en",
                                           beam_size=1, vad_filter=False)
                    list(segs)
                with self._lock:
                    self.model, self.device, self.model_name = m, dev, name
                    self._spec = (dev, ctype, name)
                    self.last_used = time.time()
                log.info("Loaded %s on %s/%s in %.1fs", name, dev, ctype, time.time() - t)
                return
            except Exception as e:
                last = e
                log.exception("Could not load %s on %s", name, dev)
        raise RuntimeError(f"No speech model could be loaded: {last}")

    # ------------------------------------------------------------------
    def _pick_language(self, audio):
        lang = self.cfg.get("language", "auto")
        if lang and lang != "auto":
            return lang
        allowed = [l for l in (self.cfg.get("languages") or []) if l]
        if len(allowed) == 1:
            return allowed[0]
        if len(allowed) > 1:
            try:
                _, _, probs = self.model.detect_language(audio[: 16000 * 30])
                probs = [p for p in probs if p[0] in allowed]
                if probs:
                    return max(probs, key=lambda p: p[1])[0]
            except Exception:
                log.exception("language detection")
        return None

    def transcribe(self, audio, hotwords=None):
        """Returns (text, info dict)."""
        if audio is None or len(audio) < 16000 * 0.25:
            return "", {"reason": "too short"}
        audio = audio.astype(np.float32)
        audio = audio - float(np.mean(audio))
        raw_rms = float(np.sqrt(np.mean(audio ** 2)))
        peak = float(np.max(np.abs(audio)))
        if peak < 1e-4:
            return "", {"reason": "silence"}
        # auto-gain: makes whispers and far-away mics usable
        gain = min(0.9 / peak, 40.0)
        audio = audio * gain

        self.ensure_loaded()
        with self._lock:
            model = self.model
            self.last_used = time.time()
        gpu = self.device == "cuda"
        lang = self._pick_language(audio)
        kw = dict(
            language=lang,
            beam_size=5 if gpu else 1,
            condition_on_previous_text=False,
            without_timestamps=True,
            temperature=[0.0, 0.2, 0.4],
            vad_filter=True,
            vad_parameters=dict(threshold=0.3, min_silence_duration_ms=800, speech_pad_ms=400),
        )
        if hotwords:
            kw["hotwords"] = hotwords
        t = time.time()
        segs, info = model.transcribe(audio, **kw)
        text = self._join(segs)
        self.last_used = time.time()
        rescued = False

        # whisper mode: VAD can throw away very soft speech. If it found nothing but the
        # audio clearly has energy, try once more without VAD and with strict filtering.
        if not text and self.cfg.get("whisper_rescue", True) and raw_rms > 0.0015 and len(audio) > 16000 * 0.6:
            kw["vad_filter"] = False
            kw.pop("vad_parameters", None)
            segs, info = model.transcribe(audio, **kw)
            text = self._join(segs, strict=True)
            rescued = True

        text = self._scrub(text, quiet=raw_rms < 0.004 or rescued)
        return text, {
            "language": getattr(info, "language", lang),
            "duration": len(audio) / 16000,
            "stt_seconds": round(time.time() - t, 2),
            "rescued": rescued,
        }

    def transcribe_background(self, audio):
        """Audio memory: one quick pass (beam 1, VAD on, no rescue). Never loads the model by itself:
        returns None when it is resting, so the caller keeps the chunk for later."""
        with self._lock:
            model = self.model
        if model is None:
            return None
        audio = audio.astype(np.float32)
        peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
        if peak < 1e-3:
            return ""
        audio = audio * min(0.9 / peak, 10.0)
        fixed = self.cfg.get("language", "auto")
        langs = self.cfg.get("languages") or []
        lang = fixed if fixed and fixed != "auto" else (langs[0] if len(langs) == 1 else None)
        if lang is None and len(langs) > 1:
            try:
                lang = self._pick_language(audio)
            except Exception:
                lang = None
        segs, info = model.transcribe(audio, language=lang, beam_size=1,
                                      condition_on_previous_text=False, without_timestamps=True, vad_filter=True,
                                      vad_parameters=dict(threshold=0.4, min_silence_duration_ms=600))
        return self._join(segs, strict=True)

    @staticmethod
    def _join(segs, strict=False):
        parts = []
        for s in segs:
            if strict and (s.no_speech_prob > 0.5 or s.avg_logprob < -0.9):
                continue
            if s.no_speech_prob > 0.85 and s.avg_logprob < -0.7:
                continue
            parts.append(s.text.strip())
        return " ".join(p for p in parts if p).strip()

    @staticmethod
    def _scrub(text, quiet):
        for pat in HALLUCINATION_PATTERNS:
            text = pat.sub("", text)
        text = text.strip()
        if quiet and _norm(text) in {_norm(h) for h in HALLUCINATIONS}:
            return ""
        return text


SR_TEST = 16000
