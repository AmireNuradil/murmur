# Murmur roadmap: dictation + screen memory + agent

Goal: one local app that **hears you** (dictation), **remembers what you saw** (screen memory) and **acts for you**
(an agent), while staying light enough to run all day next to games and your own models on an 8 GB GPU.

## Two editions, one app

| | **Murmur Light** (build first) | **Murmur Full** (later) |
|---|---|---|
| For | everyone: light, private, local | power users who want everything |
| Dictation | Prompt/Everyday + context from the focused window's text | + context from screenshots/OCR of the whole screen |
| Memory | text of what you saw, event-driven, encrypted, opt-in | full memory: screenshots every few seconds, OCR, audio, longer history |
| Agent | Ask mode, local model loaded on demand, confirmed actions | full agent: always-ready, any API model, more tools, self-learned skills |
| Budget | < 2% CPU, < 150 MB RAM idle, 0 VRAM idle | as heavy as you allow |

Full is the same code with heavier switches (capture level, model, tools), so every Light feature carries over.
Full still keeps the privacy basics (local storage, encryption, exclusions), but the user decides how far to go.

## What people want (and what made them quit)

What people say about the kinds of apps Murmur combines (in general, not about any one product):

| Kind of app | Loved for | Why people leave |
|---|---|---|
| Cloud dictation | accuracy, "just talk", AI cleanup | sends your voice and sometimes your screen to a server, subscription, heavy on RAM |
| Screen-recording memory | search everything you saw | CPU and RAM all day, privacy depends on settings, some features go to the cloud |
| AI agents | remember you, learn reusable skills, any model | skills from strangers are a security risk, need a big model |

Lessons:
1. **Privacy is the product.** Every competitor got burned by capturing too much or sending it out. Murmur already
   runs 100% locally - that is the edge. Never send screen content anywhere; store text, not screenshots.
2. **Lightness is a feature.** People quit over CPU/RAM. Each feature gets a hard budget (below) and is measured.
3. **Reliability before features.** The #1 dictation complaint is "it didn't type". Murmur's card/meaning-check work
   comes first; new features must never make dictation slower.
4. **Opt-in, visible, pausable.** Memory is off until turned on, shows when it captures, has a pause hotkey,
   exclusions and auto-delete.

## Phases

### Phase 1 - Context-aware dictation (small, biggest win per effort)
**Status: done (2026-12-14).**
When you dictate, Murmur reads the **text of the window you are in** through UI Automation (already used to find
text boxes): names, code identifiers, the message you are replying to. That text is used to spell terms right and
to make Prompt mode understand what "this", "that error", "the function above" refers to.
- No screenshots, nothing stored, nothing sent. Only the focused window, only at the moment you dictate.
- Budget: +0 RAM at idle, < 30 ms per dictation.

### Phase 2 - Screen memory (light)
**Status: done (2026-12-14). Measured 0.01% CPU, +10 MB RAM.**
- **Event-driven capture**: on app/window switch, focus change and after a pause in typing/scrolling - not every
  few seconds. Text through UI Automation first (exact, cheap); Windows' built-in OCR only when an app exposes no
  text (games/images). No GPU.
- **Store text only** in a local SQLite full-text index, encrypted with Windows DPAPI (your user account only).
- Privacy controls: off by default; excluded apps (password managers, banking, incognito/private windows),
  password fields never read; pause hotkey; tray shows "remembering"; auto-delete after 14 days (setting).
- Search: on the Timeline page, and by voice: *"what was that link I saw this morning?"*
- Budget: < 2% CPU average, < 150 MB RAM, 0 VRAM, < 50 MB disk per day.

### Phase 3 - Voice agent (light)
**Status: done (2026-12-14), read-only. Say "Murmur, ..." to ask.**
- A third mode next to Prompt/Everyday: **Ask** (own hotkey). You speak a request; the agent answers or acts.
- Context: Phase 2 memory + `memory/USER.md` (your preferences) + `memory/skills/*.md` (procedures it learned).
- Tools, each confirmed before anything irreversible: search memory, open apps/files/URLs, insert text, copy,
  run a whitelisted command.
- Model: loaded **only when you ask** - your own qwen3.5:9b through Murmur's private server, unloaded right after
  (guest mode rules: never while your own models are on the GPU). Optional: any API model you choose.
- Budget: 0 at idle; while answering it borrows the GPU like today's editor.

### Full edition, first switch: reading apps that hide their text
**Status: done (2026-12-15), off by default (Modules: Read every app).** Windows' own OCR reads the window's pixels when an
app exposes no text (Claude app, WhatsApp, images): screen memory, dictation spelling hints and Ask replies.
The screenshot lives only for the OCR call (in the encrypted memory folder) and is deleted at once.
Measured: ~50-120 ms and ~0.25 s CPU per read (0.035% CPU on average at one read per 45 s), helper 110 MB
RAM, stopped after 3 idle minutes; full-screen windows (games, video) are skipped. Apps that answer
accessibility slowly (WhatsApp: 2.4 s) are read by OCR instead, or only every 3 minutes when OCR is off.

### Full edition: screenshots, Timeline, audio memory, edition switch
**Status: done (2026-12-15).** One switch (tray > Edition) turns Light into Full, with a confirmation.
- Screenshots of the monitor you're on when it changes (48x27 difference check), every 5 s at most, backing off to
  30 s while frames bring no new text (videos); OCR text goes to the same search; JPEG q60 1600 px (~180 KB);
  7 days / 5 GB cap; skipped when idle, for excluded/private windows and full-screen games.
- Timeline window: day strip coloured by app, scrub, search jumps to the screenshot, delete hour/day.
- Audio memory (separate opt-in): WASAPI loopback of the default output (soundcard), chunks cut at pauses,
  transcribed in the background with the already-loaded Whisper (beam 1); text only. TTS lesson test: word-perfect
  EN + RU, 0.5-0.7 s per 10-12 s chunk; searchable.
- Measured: capture 0.27 s CPU per screenshot; loop idle cost ~1% of one core; OCR helper 110 MB while in use.

### Full edition, second switch: the agent
**Status: done (2026-12-15), off by default (Modules: Agent).** Requests the fixed commands don't cover go to
the local model (qwen3.5:9b, tool calling) with 13 safe tools: search_memory, read_screen, open, web_search,
set_timer, list_reminders, media, find_files, open_file (only files its own search found), list_skills, run_skill,
system_status, write_text (shown on the card, inserted only on click). No delete / send / type tools.
Live test: 6/6 requests right (EN + RU, mixed question + action), 0.2-6 s. If the model does the action and forgets
the question, it gets one more turn for the answer. Russian names find English text (Алиса -> alisa).

Also done for everyone (no model): skills taught by voice ("when I say X, …" -> card -> Save), several known steps
in one sentence, media and volume keys, finding files by name, Microsoft Store apps, website fallback for apps
that aren't installed. Idle CPU 3.5% -> 0.8% of one core.

### Phase 3b - Ask mode actions
**Status: done (2026-12-15).**
- "Murmur, open YouTube / Telegram / my downloads / that Kubernetes page from this morning": sites, Start-menu
  apps, folders, and links from screen memory (the model picks the page when words don't match, e.g. a Russian
  request for an English page title). Opening is harmless, so it just happens.
- "Murmur, google ...": web search in the browser.
- "Murmur, reply / write / translate ...": a draft from the whole window (chat, email), written as the user,
  shown on the card; it only goes into the app when you press Insert.
- History review: replay each dictation, see what was heard vs typed (removed/added words, meaning kept %).

### Phase 4 - Learning
**Status: done (2026-12-14), explicit only: "Murmur, remember that ..." / "Murmur, forget ...", Agent page > About me. A guessed note is only deleted after you click Forget.**
- Skills: done as voice-taught shortcuts (you say the steps, you press Save). Nothing self-installs.
- Done: the Words page suggests names and terms you dictate often (one click to add, right-click to hide).
- Later: after a session the agent proposes what to remember ("you call Counter-Strike 2 'CS2'", "you want short answers");
  you approve before it is saved. Same for new skills. Nothing self-installs from the internet.

### The main app: one window, you choose the modules
- [x] Murmur app window (WebView2, own process: 0 while closed) on a private local API (127.0.0.1 + token)
- [x] Modules page: Voice / Memory / Agent, each switch with cost, what it keeps, and dependencies
- [x] Hardware check (graphics card, memory, disk) and a suggested setup that fits the PC
- [x] First-start welcome: languages, try your voice, choose modules, controls
- [x] History (said vs. typed, playback), Memory search into the Timeline, Agent (skills, reminders, About me), Settings
- [x] Murmur starts empty: Recommended / Choose myself / Start empty; the sidebar and Home show only what you added
- [x] Adding a module downloads its model (speech from Hugging Face, editor from GitHub Releases, Ask model shared from your Ollama or pulled), with progress
- [x] Timeline inside the app (scrub, search, delete an hour or day); voice and tray open it at a moment
- [x] Words page (dictionary, snippets, per-app styles) and full Settings: everything moved out of the old window
- [x] Type to Murmur on Home (same as "Murmur, …", with action buttons)
- [x] Shareable stats card (week or month, post or story; numbers only; copy or save)
- [ ] Installer (last)
  - [x] Installable folder (packaging/build.py): Murmur's own isolated Python (python.org's signed pythonw,
        so antivirus doesn't flag it the way PyInstaller one-file builds are; Kaspersky deleted one in testing),
        no CUDA bundled, data in %LOCALAPPDATA%\Murmur, a hidden self-test after every build
  - [x] Engines on demand (runtime.py): NVIDIA's CUDA files only on NVIDIA PCs (530 MB, checksum-verified);
        Ollama only if missing, and only the files this PC needs (30 MB on CPU, 470 MB on NVIDIA, not 1.7 GB)
  - [x] Setup script (packaging/murmur.iss): per-user, no admin, Start menu, Start with Windows choice,
        uninstall asks whether to delete your data
  - [x] MurmurSetup.exe builds (77 MB) and passes a silent install, update and uninstall test: installed copy
        self-tests clean and sees only its own folders; an update replaces the app; uninstall leaves nothing
  - [ ] Publish it as a GitHub release (Setup + the models), with a download button in the README
  - [ ] Sign the installer (a code-signing certificate makes SmartScreen trust it)

## Next: the hollow app (plug in anything) — planned 2026-12-16
One app, every job is a slot you fill with whatever you want; the built-in choice is the default.
- Slots: Hearing (speech to text), Editing, Memory, Thinking/agent, Speaking back
- [x] Sources for the Cleanup and Ask/agent slots: built-in, Ollama at any address (your own GPU PC by IP), any
  OpenAI-style server (LM Studio, llama.cpp, vLLM, a company's server). App page: Models. Warns before sending
  anything off this PC, louder for the internet; agent tool calls work in both formats
- Memory and Agent slots: Murmur's own, or another app through an extension you choose to install. Murmur itself
  ships no connectors to other companies' apps and doesn't use their names (their terms can forbid it)
- Each model gets one job and a small context, so small models stay smart and 8 GB of graphics memory is enough
  (higher is optional). Big models on 8 GB: mixture-of-experts with the experts in normal RAM, not per-second swapping
- [x] Murmur talks back: Windows voices, optional Kokoro (Apache-2.0; its espeak-ng helper is GPL, downloaded
  from PyPI only when chosen, never shipped), or your own OpenAI-style speech server. Stops when you talk
- Extensions anyone can write and share on GitHub, each declaring what it touches (screen, mic, files,
  internet, acting on the PC). Checked ones install normally; unchecked ones need you to accept full
  responsibility after seeing exactly what they can access

## Check: "is it really done?" (first version built 2026-12-23)
For people who build apps with AI and can't read the code: the AI says it works, Murmur looks for itself.
- [x] Hidden browser that uses an app like a person and writes down what changed, with a picture of every step
- [x] Judging with the local 9B Ask model, one small question per step; two levels: "Problem" and "Look at this"
- [x] Report page, live view, "Copy for your AI" with the exact steps
- [x] Save points: go back when an AI breaks or deletes something; by hand, by itself, by voice
- [x] A test with sealed apps (bench/witness): results in the README
- [ ] More accurate: fewer false alarms on working apps
- [ ] Faster: a check takes minutes
- [ ] Check again after the AI's fix, only the part that was broken
- [ ] Five people who build with AI try it; fix what stops them

## Later: growth (do with newer models, not now)
- Murmur's own X account, posting every day; build fans
- Story idea for posts and videos: an ordinary person who accidentally gets into vibe coding. Uses a screen-recording app
  to recall their day, wants to add something but can't; stumbles on Murmur, simple as anything, downloads it,
  it just appears on their PC and nobody else can get at their data
- Think about protecting the project once it's popular (licence and name), so a copy can't simply be sold

## Order and checkpoints
1. Phase 1 (about a day) -> test: Prompt mode output on 10 real dictations with vs. without context.
2. Phase 2 capture + storage (2-3 days) -> measure CPU/RAM for a full day of normal use before adding search.
3. Phase 2 search + voice recall (1-2 days).
4. Phase 3 agent with read-only tools first, then confirmed actions (3-5 days).
5. Phase 4 memory/skills (2 days).

Every phase ships only if dictation latency and idle RAM do not get worse (bench before/after).
