"""Does Murmur slow down the user's own Ollama model?

Plays the real scenario with Murmur's own code (not the app, so no hotkeys/keystrokes):
  1. the user's big model (default: bonsai-27b-4k) generates -> baseline tokens/s
  2. 10 dictations: Whisper transcribes a clip + the editor cleans it, exactly like the app
     (including the preload on hotkey press), each followed by a Bonsai generation
  3. one dictation *while* Bonsai is generating
Reports Bonsai tokens/s, whether it had to reload, and dictation latency.

Run with Murmur's venv, with the Murmur app closed (otherwise two Whispers are on the GPU):
    .venv\\Scripts\\python.exe bench\\coexist.py [user_model] [rounds]
"""
import json
import logging
import os
import statistics
import sys
import threading
import time
import wave

import numpy as np
import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from murmur.config import Config          # noqa: E402
from murmur.cleanup import LLM, Cleaner   # noqa: E402
from murmur.stt import Transcriber        # noqa: E402

USER_URL = os.environ.get("BENCH_USER_URL", "http://127.0.0.1:11434")
USER_MODEL = sys.argv[1] if len(sys.argv) > 1 else "bonsai-27b-4k:latest"
ROUNDS = int(sys.argv[2]) if len(sys.argv) > 2 else 10
PROMPT = "Write a detailed paragraph about how rivers shape valleys over millions of years."


def bonsai(n=120):
    r = requests.post(USER_URL + "/api/generate", json={
        "model": USER_MODEL, "prompt": PROMPT, "stream": False, "think": False,
        "options": {"temperature": 0, "seed": 1, "num_predict": n}}, timeout=600).json()
    return {"tps": r["eval_count"] / (r["eval_duration"] / 1e9),
            "load_s": r.get("load_duration", 0) / 1e9}


def loaded():
    out = []
    for url in {USER_URL, os.environ.get("BENCH_LLM_URL") or LLM(Config()).url}:
        try:
            for m in requests.get(url + "/api/ps", timeout=3).json().get("models", []):
                out.append(f"{m['name']}@{url[-5:]} {m['size_vram']/1e9:.1f}/{m['size']/1e9:.1f}GB")
        except Exception:
            pass
    return out


def main():
    logging.basicConfig(level=logging.INFO, format="   [%(name)s] %(message)s")
    cfg = Config()
    if os.environ.get("BENCH_LLM_URL"):
        cfg.data["llm_url"] = os.environ["BENCH_LLM_URL"]
    with wave.open(os.path.join(os.path.dirname(__file__), "sample.wav")) as w:
        audio = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768

    print("warming", USER_MODEL, flush=True)
    bonsai(8)
    base = [bonsai()["tps"] for _ in range(3)]
    print(f"baseline {USER_MODEL}: {statistics.mean(base):.1f} tok/s   loaded: {loaded()}", flush=True)

    stt = Transcriber(cfg)
    stt.load()
    llm = LLM(cfg)
    llm.ensure_server()
    cleaner = Cleaner(cfg, llm)
    after_whisper = statistics.mean(bonsai()["tps"] for _ in range(2))
    print(f"with Whisper loaded ({stt.describe()}): {after_whisper:.1f} tok/s", flush=True)

    def dictate():
        t = time.time()
        if cfg.get("llm_enabled") and cfg.get("llm_preload_on_press", True):
            threading.Thread(target=llm.preload, daemon=True).start()   # app does this on hotkey press
        time.sleep(1.5)                                                  # "speaking"
        raw, _ = stt.transcribe(audio, hotwords=cleaner.hotwords())
        text, info = cleaner.process(raw, {"app": "chrome.exe", "title": "notes"})
        return time.time() - t - 1.5, text, info

    rows = []
    for i in range(ROUNDS):
        lat, text, info = dictate()
        b = bonsai()
        rows.append((lat, b["tps"], b["load_s"], info.get("llm")))
        print(f"#{i+1:2d} dictation {lat:5.2f}s ai={info.get('llm')} | {USER_MODEL} {b['tps']:5.1f} tok/s "
              f"reload {b['load_s']:5.2f}s | {loaded()}", flush=True)
    print("   text:", text)

    # dictation while the user's model is generating
    res = {}
    th = threading.Thread(target=lambda: res.update(bonsai(400)))
    th.start()
    time.sleep(3)
    lat, text, info = dictate()
    th.join()
    print(f"during generation: dictation {lat:.2f}s ai={info.get('llm')} | {USER_MODEL} {res['tps']:.1f} tok/s", flush=True)

    summary = {
        "user_model": USER_MODEL, "baseline_tps": round(statistics.mean(base), 1),
        "with_whisper_tps": round(after_whisper, 1),
        "after_dictation_tps_mean": round(statistics.mean(r[1] for r in rows), 1),
        "after_dictation_tps_min": round(min(r[1] for r in rows), 1),
        "reloads": sum(1 for r in rows if r[2] > 1.0),
        "dictation_s_mean": round(statistics.mean(r[0] for r in rows), 2),
        "ai_used": sum(1 for r in rows if r[3]), "rounds": ROUNDS,
        "concurrent_tps": round(res["tps"], 1), "concurrent_dictation_s": round(lat, 2),
        "llm_model": cfg.get("llm_model"), "llm_url": llm.url,
    }
    print("SUMMARY", json.dumps(summary), flush=True)
    llm.stop_server()


if __name__ == "__main__":
    main()
