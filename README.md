# Murmur: unlimited, private voice dictation

A local take on the "AI voice keyboard" idea: talk in **any** app and polished text appears where your cursor is.
Everything runs on your own PC (built and tested on a laptop RTX 5060, 8 GB), with **no word limits, no subscription, no cloud** and no internet needed after setup.
Windows only. Speech: [faster-whisper](https://github.com/SYSTRAN/faster-whisper) large-v3-turbo. Rewriting: a small editor model trained for this job (see *The trained editor* below), run by [Ollama](https://ollama.com).

## Download

**[Download MurmurSetup-1.1.1.exe](https://github.com/AmireNuradil/murmur/releases/latest/download/MurmurSetup-1.1.1.exe)** (77 MB, Windows 10/11, 64-bit, no administrator rights)

Murmur starts empty: you pick what it does, and it downloads only what that needs. The installer isn't code-signed
yet, so Windows may say "Windows protected your PC": click **More info**, then **Run anyway**.
[All releases](https://github.com/AmireNuradil/murmur/releases)

## Install from source (for developers)

1. Install [Python 3.12](https://www.python.org/downloads/) and [Ollama](https://ollama.com/download).
2. In this folder:
   ```powershell
   py -3.12 -m venv .venv; .venv\Scripts\pip install -r requirements.txt
   ```
3. Get the editor model into Murmur's own model store (it never shows up in your normal Ollama list):
   ```powershell
   .\install_editor.ps1
   ```
   Lighter (0.55 GB of VRAM instead of 1.66 GB, slightly less accurate): `.\install_editor.ps1 murmur-editor-s05v4-soup-taught`, then pick it in Settings → Cleanup.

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

## Check: "is it really done?"
For people who build apps with AI. The AI says it works; Murmur looks for itself. Add **Check my app** in Modules, then
open the **Check** page:

1. Choose the app (Murmur finds the ones running on your PC, or pick an `.html` file) and say what you asked your AI for.
2. Murmur opens it in a hidden browser and uses it like a person: clicks, types, reopens the page.
3. You get a report with a picture of every step: what happened, what should have happened, and a **Copy for your AI**
   button with the exact steps, so you don't have to write "it's still broken".

It never sees the code, only what you would see. Everything runs on your PC with the Ask model (or the model you chose on
the Models page). It only opens apps on this PC, never a live website, because it really presses the buttons.

**Early version, and here is exactly how good it is.** Tested once each on 30 small apps nobody tuned it on, every app in a
working version and one with a single hidden mistake of the kind AI tools make (`bench/witness`, sealed beforehand):

| | "Problem" | "Look at this" | "No problem found" |
|---|---|---|---|
| 30 broken apps | **21** | 4 | 5 |
| 30 working apps | 7 (false alarms) | 6 | **17** |

The clicking, the record and the pictures are reliable; the judging is done by a 9B model that fits on an 8 GB card, and that
is the weak part. Our own goal was 9 of 10 broken apps with at most 3 false alarms in 20, so it isn't there yet. Look at the
pictures and decide for yourself. A check takes 5 to 15 minutes on a laptop RTX 5060 (longer on battery).

**Is it fixed?** When your AI says it repaired something, one click repeats the exact steps. If the page does the same as
before, it isn't fixed, and that answer takes seconds and needs no AI at all.

**Save points** (same page): a copy of your project from before the AI changes it. If it breaks or deletes something, one
click brings everything back, and how it was before going back is saved too. By hand, every 5 minutes by itself, or by
voice: *"Murmur, make a save point"*, *"Murmur, undo what the AI did"* (always asks first), *"Murmur, check my app"*.
Links to other folders are never followed, and `node_modules`, `.git`, `.venv` and files over 50 MB are left alone.

## Two editions: Light and Full
Switch in the tray (**Edition**), or turn single modules on in the app → **Modules**. Every Full feature can also be turned on by itself.

| | **Light** (default) | **Full** |
|---|---|---|
| Dictation, Ask, reminders, skills | ✓ | ✓ |
| Screen memory | text only, opt-in | + **screenshots when the screen changes** and their text (Windows OCR) |
| Apps that hide their text (Claude, WhatsApp) | – | read with OCR |
| **Timeline** (scroll through your day, search, jump to the moment) | text | screenshots + text |
| Agent (your model chains Murmur's safe tools) | – | ✓ |
| Audio memory (what was **said** in videos, lessons, calls) | its own opt-in in both | |

Full asks before switching on, keeps screenshots 7 days / 5 GB (oldest go first) and text 30 days, in the
encrypted memory folder; it skips password managers, private windows, sign-in pages and full-screen games.
Measured: ~0.27 s of CPU per screenshot (grab 30 ms, OCR 200 ms, JPEG 30 ms, ~180 KB at 1080p), only when the
screen changes, every 5 s at most and every 30 s for videos; nothing while you're away.

**Timeline**: tray → Screen memory → Timeline, the Timeline page, or say *"Murmur, show my timeline"* /
*"Murmur, what was I doing at 3 pm"* / *"что я делал вчера в 7 вечера"*. Drag on the coloured strip (one colour per
app), ← → to step, Ctrl+F to search; delete any hour or day.

**Audio memory** (off; add it in Modules): listens to what the PC *plays* (never the microphone), transcribes speech in
the background with the dictation model (never during a dictation, never while your own models use the GPU),
and keeps only the text: *"Murmur, what did the teacher say about the test?"*. 12 s of a lesson takes ~0.7 s.

### Two modes (switch: right-click the indicator, the tray menu, or `Ctrl + Alt + M`)
- **Prompt mode** (white indicator): your speech becomes a clear, complete prompt for an AI chat. Every idea you said is kept.
- **Everyday mode** (blue indicator): normal dictation for messages, emails and notes.

## Ask Murmur (start with "Murmur, …")
Start a dictation with **"Murmur, …"** (or **"Мурмур, …"**) and Murmur answers or acts instead of typing.
A sentence that merely starts with the word ("Murmur is great") is still typed.

| Say | What happens |
|---|---|
| *"Murmur, what was that link I saw this morning?"* | Answers from your screen memory, with when and where you saw it |
| *"Мурмур, во сколько завтра контрольная?"* | Same, in Russian |
| *"Murmur, open YouTube / Telegram / my downloads"* | Opens the site, app or folder |
| *"Murmur, open that Kubernetes page from this morning"* | Opens a page from your screen memory |
| *"Murmur, google how to center a div"* | Web search |
| *"Murmur, reply that I'll be 10 minutes late"* | Writes the reply from the chat on screen; press **Insert** to put it in |
| *"Murmur, write an email to Mr. Smith asking for two more days"* / *"translate this to English"* | Writes the draft |
| *"Murmur, remember that I call Counter-Strike 2 just CS2"* / *"Murmur, forget …"* | Notes about you (Agent page → About me) |
| *"Murmur, pause the music"* / *"next song"* / *"volume 30"* / *"сделай громче"* | Media and volume keys (Spotify, YouTube, any player) |
| *"Murmur, find my physics homework"* / *"найди презентацию по истории"* | Files by name in your Desktop/Documents/Downloads/OneDrive → **Open** / **Show in folder** |
| *"Murmur, open YouTube and Telegram and set a timer for 10 minutes"* | Several steps at once |
| *"Murmur, when I say study mode, open Notion and YouTube and set a timer for 25 minutes"* | Teaches a **skill**: the card lists the steps, **Save** keeps it. Then *"Murmur, study mode"* runs it (Agent page → Skills) |
| *"Murmur, remind me in 10 minutes to call mom"* / *"напомни в 7 вечера позвонить Борису"* / *"set a timer for 5 minutes"* | A card at that time (stays until **Done**, no sound). *"what reminders do I have"*, *"cancel the last reminder"* |

**Agent (off by default: add it in Modules).** Requests Murmur doesn't know go to your model with Murmur's safe tools,
chained as needed: *"open my physics homework and set a timer for 40 minutes"*, *"what did Alice ask me? and next song"*,
*"how much battery do I have, and pause the music"*. It can open, search, set timers, control music, find files by
name, read the screen and screen memory, and run your skills. It can't delete, send or type anything by itself:
text it writes waits on the card for **Insert**, and it can only open files its own search found. 1-6 s per request.

It uses your own `qwen3.5:9b` from Ollama, hard-linked into Murmur's private model folder (no download, no extra disk),
loaded only when you ask and unloaded 30 s later. Change it with `ask_model` in `data/config.json`.

## Screen memory (off until you add it in Modules)
Murmur remembers the **text** you saw, so you can search it or ask about it.
- Only text, never screenshots kept. Read when you switch windows, and at most every 45 s while you keep working; nothing while you're away.
- Skips password fields, incognito/private windows, sign-in and banking pages, password managers.
- Stored only on this PC in a folder encrypted for your Windows account, deleted after 14 days. Pause or delete everything from the Timeline page or the tray.
- Measured: 0.01% CPU, ~10 MB RAM, no GPU.
- **Apps that hide their text** (Claude app, WhatsApp): optional, off by default. Windows' own OCR reads that window's
  pixels; the screenshot is deleted right after (~0.1 s, helper ~110 MB RAM, stopped when idle; full-screen games skipped).

Murmur also uses the text of the window you dictate into to spell names and terms right (nothing stored).

## The Murmur app (tray icon → Open Murmur)
One window for everything. It runs as its own process (Windows' built-in WebView2), so it costs nothing while
closed, and talks to the running Murmur through a private local connection (127.0.0.1 with a random token; nothing
is reachable from the network).
- **Home**: type to Murmur (the same as saying "Murmur, …": open things, reminders, files, questions, with
  buttons like Open / Show in folder), your week as a waveform, words per minute, time saved vs. typing
- **Share your week** (button on Home): a card with your words, speed, time saved and streak, as a post or a
  story, for the week or the month. Numbers only, never what you said; apps, languages and the link are
  switches (apps and link start off). Copy it straight into a chat, or save it to Pictures\Murmur
- **Modules**: one app, you choose what it does, in three parts. **Voice** (dictation, AI cleanup, spelling names
  from the screen), **Memory** (screen memory, reading every app, screenshots + Timeline, audio memory) and
  **Agent** (Ask Murmur, skills, agent). Each card shows what it costs and what it keeps. Murmur checks the PC
  (graphics card, memory, disk) and suggests a setup that fits.
- **Models**: choose where each AI job runs. Built in (private, on this PC), Ollama on another PC by its IP (a
  bigger graphics card on your network), or any OpenAI-style server (LM Studio, llama.cpp, vLLM, a company server).
  Connect lists its models, Test asks for a reply, and Murmur warns you before anything leaves this PC
- **Voice replies** (off until you add them in Modules): Murmur reads its answers out loud, and stops as soon as you
  start talking. Choose on the Models page: Windows voices (built in, Russian and English), a natural English voice
  you can download (Kokoro, about 115 MB, runs on the processor), or your own speech server (OpenAI format)
- **Timeline**: your day as an app-coloured strip; click or drag through it (or use the arrow keys) to see the
  screenshot or text of any moment, search everything you saw and heard, copy the text, delete an hour or a day,
  pause or delete everything. *"Murmur, what was I doing at 3 pm?"* and the tray open it at that moment
- **History**: what you said next to what Murmur typed (removed words struck through, added ones highlighted), play the recording, copy
- **Words**: dictionary (plus words you say often), snippets (say a phrase, get your text), and how Murmur writes in each app or site
- **Agent**: your skills (run, delete), reminders (cancel), and About me notes
- **Settings**: mouse buttons, microphone, languages, shortcuts (checked before saving), typing, indicator,
  cleanup model, memory, start with Windows, speech model. Changes apply at once
- **First start**: build your Murmur (Recommended / Choose myself / Start empty), then, if you added Dictation: languages, try your voice (it waits for the speech download), the controls

Everything is in the app window: open it from the tray (**Open Murmur**).

Rebuild everything: `train/make_data.py` → `train/run_v4.py <murmur folder>` (needs a CUDA GPU, ~80 min on 8 GB, plus a llama.cpp clone in `train/llama.cpp`).


## Building the installer

```
.venv\Scripts\python packaging\build.py
```

Makes `build\Murmur` (Murmur with its own Python, about 370 MB before compression), runs a hidden self-test on
it, then `build\MurmurSetup-<version>.exe` (about 77 MB) if [Inno Setup 6](https://jrsoftware.org/isinfo.php) is installed
(`winget install --id JRSoftware.InnoSetup -e --scope user`). Until the Setup is code-signed, Windows SmartScreen
shows "Windows protected your PC" the first time: More info, then Run anyway.
The Setup installs per user (no administrator rights) into `%LOCALAPPDATA%\Programs\Murmur`; your data lives in
`%LOCALAPPDATA%\Murmur`. Nothing big is bundled: the speech model, NVIDIA's CUDA files (NVIDIA PCs only) and
Ollama (only if this PC has none, and only the files it needs) download when you add the module that needs them.

## Files
- `data/config.json`: all settings (the app edits this)
- `data/api.json`: port and token of the app's private connection (recreated at every start)
- `data/history.jsonl`: your history, encrypted for your Windows account. The text of a dictation is deleted
  after 7 days (Settings: 1 to 90 days); only its numbers stay, for your stats
- `data/audio/`: recordings for History review (7 days, encrypted)
- `data/gpu-cache/`: the AI models' code, compiled for your graphics card in the background (about 30 to 50 MB; safe
  to delete, Murmur makes it again)
- `data/memory/`: screen memory (encrypted for your Windows account)
- `data/agent/USER.md`: About me notes
- `data/agent/skills.json`, `data/agent/reminders.json`: your skills and reminders
- `data/models/`: Whisper model
- `data/ollama-models/`: Murmur's own AI models
- `data/murmur.log`: log for troubleshooting

## Memory use (kept low on purpose)
- Speech model: Whisper large-v3-turbo in int8, about 1.2 GB of VRAM. After 30 idle minutes it leaves the GPU and reloads (~3 s) when you press the button, overlapping your speech.
- Editor: 1.66 GB (or 0.55 GB for the light one), only while you use it; it starts loading the moment you press the button.
- Murmur itself: ~0.8% of one CPU core (0.05% of the whole CPU) and ~250 MB of RAM while idle. Screen memory adds ~10 MB; the optional OCR helper ~110 MB while in use.
- The app window: 0 while closed; about 210 MB (WebView2) while open, all freed when you close it.
- Ask mode: 0 while idle; your qwen3.5:9b only while answering (free VRAM only, unloaded after 30 s).

## Notes
- The mouse side buttons no longer do browser Back/Forward while Murmur runs. Pause Murmur from the tray to get them back, swap them in Settings → Talking, or turn them off there.
- Pasting into apps running **as Administrator** needs Murmur to also run as admin (a Windows security rule).
- If an app refuses pasted text, set *Insert text by* to `type`.
- Any other Ollama model works too: `$env:OLLAMA_HOST="127.0.0.1:11435"; ollama pull qwen2.5:7b`, then set it in Settings.

## Tests

```
.venv\Scripts\python.exe -m unittest discover -s tests -v
bash tests/run.sh   # the same tests in 4 processes, about 20 s (Git Bash)
```
Offline and fast (no microphone, nothing opened, nothing written to `data/`); the live editor check runs
only when Murmur's model server is up.

## License
Code: MIT (`LICENSE`). The editor models are fine-tuned from Qwen2.5-1.5B/0.5B-Instruct (Apache 2.0, © Alibaba Cloud) and keep that license.
