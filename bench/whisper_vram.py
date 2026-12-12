"""Whisper's GPU memory: after load, and after a long dictation (CTranslate2 keeps freed memory cached).
Usage: python bench/whisper_vram.py [compute_type] (env CT2_CUDA_CACHING_ALLOCATOR_CONFIG to test a cache cap)"""
import os, sys, time, wave
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from murmur import gpu
from murmur.config import Config
from murmur.stt import Transcriber
cfg = Config()
if len(sys.argv) > 1:
    cfg.data["compute_type_gpu"] = sys.argv[1]
with wave.open(os.path.join(os.path.dirname(__file__), "sample.wav")) as w:
    clip = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
base = gpu.free_mb()
s = Transcriber(cfg); s.load()
after_load = base - gpu.free_mb()
for n in (1, 8, 16):
    t = time.time(); text, info = s.transcribe(np.tile(clip, n))
    print(f"{n * len(clip) / 16000:5.0f}s audio: {time.time() - t:.2f}s  GPU used {base - gpu.free_mb()} MiB", flush=True)
print(f"{cfg.get('compute_type_gpu')} cache={os.environ.get('CT2_CUDA_CACHING_ALLOCATOR_CONFIG', 'default')}: "
      f"after load {after_load} MiB, peak-ish {base - gpu.free_mb()} MiB | {text[:80]}")
