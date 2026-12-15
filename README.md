# Murmur: unlimited, private voice dictation

A local take on the "AI voice keyboard" idea: talk in **any** app and polished text appears where your cursor is.
Everything runs on your own PC (built and tested on a laptop RTX 5060, 8 GB), with **no word limits, no subscription, no cloud** and no internet needed after setup.
Windows only. Speech: [faster-whisper](https://github.com/SYSTRAN/faster-whisper) large-v3-turbo. Rewriting: a small editor model trained for this job (see *The trained editor* below), run by [Ollama](https://ollama.com).

## Install (from GitHub)

1. Install [Python 3.12](https://www.python.org/downloads/) and [Ollama](https://ollama.com/download).
2. In this folder:
   ```powershell
   py -3.12 -m venv .venv; .venv\Scripts\pip install -r requirements.txt
   ```
3. Get the editor model into Murmur's own model store (it never shows up in your normal Ollama list):
   ```powershell
   .\install_editor.ps1
   ```
   Lighter (0.55 GB of VRAM instead of 1.66 GB, slightly less accurate): `.\install_editor.ps1 murmur-editor-s05v4-soup-taught`, then pick it in Hub → Settings.

## Start it

Run **`Start Murmur.cmd`** once. From then on **Murmur starts by itself when Windows starts**, and it also starts the local AI engine (Ollama) for you, hidden. You never open anything by hand.
A small indicator sits on screen (drag it anywhere) and a waveform icon sits in the tray. The first start downloads the speech model (~1.6 GB, one time only).

## Use it

| Do this | Result |
|---|---|
| **Mouse rear side button** (near your palm) | Click = start talking, click again = stop and insert the text |
| **Mouse front side button** | Press Enter. While you're talking: stop, insert **and send** in one click |
| **Hold `Ctrl + Win`**, talk, release | Text is cleaned up and typed into the focused app |
| **Double-tap `Ctrl + Win`** | Hands-free mode (green). Press `Ctrl + Win` again to finish |
| **Hold `Ctrl + Win + Alt`** | **Command Mode** (purple). Select text first and say *"make this more formal"*, *"translate to Russian"*, *"turn into bullet points"*. With nothing selected, say *"write a polite reply declining the meeting"* |
| **`Esc`** while recording | Cancel |
| **`Ctrl + Alt + Shift + V`** | Paste the last dictation again |

Things you can say:
- *"um so let's meet at 2, actually 3"* becomes **"So let's meet at 3."** (fillers and self-corrections are handled)
- *"first eggs second milk third bread"* becomes a numbered list
- *"new line"* / *"new paragraph"* inserts line breaks; *"scratch that"* deletes the previous sentence
- End with *"press enter"* to send the message automatically (Slack, Telegram, ChatGPT…)
- Whispering works: quiet audio is boosted automatically
- Any language Whisper knows (99), auto-detected. Set *Only detect these* to `en, ru` if you switch between those two

## Hub (tray icon → Open Hub)
- **Home**: words dictated, words per minute, time saved vs. typing
- **History**: everything you dictated, searchable. Copy it again, or fix a result and press **Learn from my fix**: Murmur adds the corrected words to your dictionary and auto-replace list
- **Dictionary**: names and jargon. These improve both recognition and spelling
- **Snippets**: say a trigger phrase and it expands (e.g. "my sign off" → your signature)
- **Styles**: tone per app. Casual in Discord/Telegram/WhatsApp, formal in Outlook/Gmail, code-aware in VS Code/Cursor/terminal. *verbatim* = no AI rewriting
- **Settings**: hotkeys, microphone, models, start with Windows, etc.

## How it works
```
hotkey / mouse side button → mic 16 kHz → auto-gain → faster-whisper large-v3-turbo on the GPU (VAD, dictionary hotwords)
 → snippets / voice commands / replacements → the trained editor (murmur-editor) with a per-app style
 → safety checks (the AI may only clean up, never answer; output length and meaning are checked) → paste → clipboard restored
```
- **Own private AI server.** Murmur starts its own Ollama server on port 11435 with its own model folder (`data/ollama-models`),
  so it never unloads or slows down the models you run in your normal Ollama (port 11434), and its models don't clutter your model list.
- **Guest mode.** When you're using your own models, the editor only takes the GPU if there's room (≥ 2.6 GB free), otherwise it runs on the CPU (~1.3 s instead of ~0.2 s) and leaves memory after 60 s.
- **Games.** In fullscreen apps and listed games (CS2, Valorant, Minecraft…) the side buttons go to the game.
- If the AI server isn't available, a built-in rule-based cleaner takes over (removes fillers, handles "scratch that", fixes punctuation).

## The trained editor
Instead of a general chat model, Murmur uses small models fine-tuned only to clean up dictation (LoRA on Qwen2.5, synthetic English + Russian data, `train/`).
All versions are downloadable from this repo's **Releases**; `train/out/MODELS.md` lists them, `train/RESULTS.md` has every experiment and exam.

| model | GPU memory | English (unseen) | real dictations | Russian (unseen) |
|---|---|---|---|---|
| qwen2.5:3b (untrained, old default) | 2.2 GB | 84.1% | – | – |
| **murmur-editor-v3-15b** (default, 1.5B) | 1.66 GB | 93.3% | 73.0% | 85.1% |
| murmur-editor-s05v4-soup-taught (0.5B) | 0.55 GB | 91.5% | 72.0% | 84.9% |

The 0.5B is a *taught* student: trained on the right answers **and** the 1.5B teacher's word probabilities, two seeds averaged into one ("model soup").
It keeps the most of what you said (95.7% of spoken words) but is a little less reliable on long rambles.
Rebuild everything: `train/make_data.py` → `train/run_v4.py <murmur folder>` (needs a CUDA GPU, ~80 min on 8 GB, plus a llama.cpp clone in `train/llama.cpp`).

## Files
- `data/config.json`: all settings (the Hub edits this)
- `data/history.jsonl`: your history (local only)
- `data/models/`: Whisper model
- `data/ollama-models/`: Murmur's own AI models
- `data/murmur.log`: log for troubleshooting

## Memory use (kept low on purpose)
- Speech model: Whisper large-v3-turbo in int8, about 1.2 GB of VRAM. After 30 idle minutes it leaves the GPU and reloads (~3 s) when you press the button, overlapping your speech.
- Editor: 1.66 GB (or 0.55 GB for the light one), only while you use it; it starts loading the moment you press the button.
- Murmur itself: ~0.3% of one CPU core and ~320 MB of RAM while idle.

## Notes
- The mouse side buttons no longer do browser Back/Forward while Murmur runs. Pause Murmur from the tray to get them back, swap them in Hub → Settings, or turn them off there.
- Pasting into apps running **as Administrator** needs Murmur to also run as admin (a Windows security rule).
- If an app refuses pasted text, set *Insert text by* to `type`.
- Any other Ollama model works too: `$env:OLLAMA_HOST="127.0.0.1:11435"; ollama pull qwen2.5:7b`, then set it in Settings.

## Tests

```
.venv\Scripts\python.exe -m unittest discover -s tests -v
```
Offline and fast (no microphone, nothing opened, nothing written to `data/`); the live editor check runs
only when Murmur's model server is up.

## License
Code: MIT (`LICENSE`). The editor models are fine-tuned from Qwen2.5-1.5B/0.5B-Instruct (Apache 2.0, © Alibaba Cloud) and keep that license.
