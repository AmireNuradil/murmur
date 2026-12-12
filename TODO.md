# Murmur – optimization pass

## 1. Murmur must never slow down the user's own AI models — FIXED 2026-12-10

**Reported:** while running `bonsai-27b` in Ollama, dictating with Murmur made Bonsai lag hard.

**Measured cause** (`bench/coexist.py`, Murmur's real Whisper + editor code, 1 GPU, 8 GB):
at boot Murmur started the shared Ollama server itself with `OLLAMA_MAX_LOADED_MODELS=1`
(Ollama's own startup shortcut had been moved to `data/Ollama-startup-backup.lnk`). So every dictation
**kicked Bonsai out of the GPU**: Bonsai's next answer waited **5.4–5.7 s** to reload (and lost its prompt
cache), and the dictation itself took 1.9 s because the editor had to reload too.
The training sweep was also on the GPU that day, which made it worse.

**Fix:**
- Murmur's editor runs on its **own private Ollama server** (`llm_url`, port 11435), started and stopped by
  Murmur. The user's Ollama (`user_ollama_url`, port 11434) is only *read* (`/api/ps`) and keeps its own
  settings. Ollama's own startup shortcut is back in the Startup folder, so the user's server starts at login as before.
- **Guest mode** (`cleanup.LLM.plan`, decided at hotkey press so any load overlaps speaking):
  editor on GPU only if ≥ `llm_gpu_need_mb` (2600) MiB VRAM is free (read via NVML, `murmur/gpu.py`)
  or it's already there; otherwise on CPU (`num_gpu 0`, ~1.3 s instead of ~0.2 s).
  While the user's models are loaded it leaves memory after `llm_guest_keep_alive` (60 s).
- Whisper leaves the GPU after `whisper_idle_unload_min` (30) idle minutes and reloads (~3 s) when the
  hotkey is pressed, overlapping speech. Measured: this doesn't change Bonsai's speed (Ollama gives
  bonsai-50k the same 5.8 GB either way); it frees ~1.1 GB for games and other apps when Murmur is unused.

**Results** (Bonsai tokens/s; "during" = a dictation in the middle of a 400-token answer):

| setup | no Murmur | after 10 dictations | Bonsai reloads | during dictation | dictation time |
|---|---|---|---|---|---|
| before, Murmur's boot server (bonsai-4k) | 49.9 | 50.4 | **5 of 5 (5.5 s each)** | 49.6 | 1.9 s |
| before, Ollama app's server (bonsai-4k) | 50.3 | 50.1 | 0 | 34.8 | 0.7 s |
| **after** (bonsai-4k) | 50.1 | 48.9 | **0** | **44.5** | 1.35 s (editor on CPU) |
| **after** (bonsai-50k) | 18.6 | 18.4 | **0** | 17.4 | 1.4 s (editor on CPU) |

Logs: `bench/before.log`, `bench/before_murmur_server.log`, `bench/after_4k.log`, `bench/after_50k.log`.
Re-run: close Murmur, then `.venv\Scripts\python.exe bench\coexist.py bonsai-27b-4k:latest 10`.

**Possible later:** if 1.35 s dictations feel slow while Bonsai is loaded, lower `llm_gpu_need_mb` toward
~2100 (the editor then shares the GPU when it fits; Bonsai dips more only while both run at once).

## 2. Smoothness pass — done 2026-12-12
- Side buttons are handed to games / fullscreen apps (they started dictations inside CS2). Verified in the log with CS2 and Minecraft.
- Dictionary words only go to the editor when spoken (they were leaking into text).
- Murmur has its own copy of the CUDA libraries (`data/cuda`): Ollama's auto-updater force-closed Murmur on 2026-12-12 02:55 because it used Ollama's DLLs.
- Murmur restarts its private AI server if it vanishes, and pre-reads the model file at startup (first dictation after boot used to time out).
- Headset plugged in while running: device list refresh on mic failure.
- Editor switched to `murmur-editor-v3-15b` (see train/RESULTS.md, 2026-12-12).

## 3. Still to do
- The user finds the app still has many small flaws in use.
- Lower idle RAM.
- README: update for the new overlay, smart polish, prompt mode, the trained editor and the private server.

## 4. Speed + indicator pass — 2026-12-12 (evening)
- **Press lag measured:** opening the microphone took 0.3–0.4 s on every press (all Windows audio APIs alike), and
  Murmur waited for it before the beep / indicator; stopping took another 0.2 s. Now: indicator shows instantly,
  mic opens in parallel (beep = mic is live), and stays open `mic_keep_warm_seconds` (60) after use, so the next press
  starts in <1 ms and includes 0.3 s from just before the press (`mic_preroll_seconds`). Stop returns at once.
- **Cursor stutter:** the mouse hook ran inside Murmur and waited for Python whenever Whisper/UI were busy (measured up to
  ~100 ms). It now runs in its own helper process (`python -m murmur.mouse`), auto-restarted, falls back in-process.
- **Indicator:** clickable (left = last dictation / finish while recording, right = position menu); upright on left/right
  edges; grows when the mouse comes near.
- **Copy / Insert card** (`murmur/popup.py`) when there's nowhere to type (`winapi.text_target`: caret + UI Automation;
  browser/Electron apps are never held back because they hide text boxes from UIA).
- To verify in real use: side buttons through the helper, popup on desktop / Explorer, warm-mic double presses.
