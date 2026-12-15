"""Murmur's modules: one app, you choose what it does.

Three pillars, each made of modules you switch on or off:
- Voice  (the Wispr Flow part): talk instead of typing.
- Memory (the Screenpipe part): find what you saw and heard.
- Agent  (the Hermes part): say "Murmur, ..." and it answers or acts.

Each module lists what it does, what it costs (measured on an RTX 5060 laptop), what it keeps, and the
models it needs. `recommend(hw)` picks a setup that fits the PC.
"""
import os
import re
import subprocess

from .config import DATA, MODELS

PILLARS = [
    {"id": "voice", "name": "Voice", "line": "Talk instead of typing, in any app."},
    {"id": "memory", "name": "Memory", "line": "Find anything you saw or heard on this PC."},
    {"id": "agent", "name": "Agent", "line": "Say “Murmur, …” and it answers or does it."},
]

MODULES = [
    {"id": "dictation", "pillar": "voice", "name": "Dictation", "core": True,
     "does": "Press the mouse side button or hold Ctrl + Win, talk, and clean text appears where your cursor is.",
     "examples": ["“um so let's meet at 2, actually 3” → “So let's meet at 3.”", "“first eggs second milk” → a list"],
     "cost": "1.2 GB of graphics memory while you talk, freed after 30 idle minutes",
     "keeps": "Your dictations and their audio for 7 days, on this PC",
     "needs": ["whisper"], "keys": {}},
    {"id": "editor", "pillar": "voice", "name": "AI cleanup",
     "does": "A small model trained for this job fixes grammar, removes “um” and self-corrections, and formats lists.",
     "examples": ["Prompt mode turns rambling into a clear prompt for ChatGPT or Claude"],
     "cost": "1.7 GB of graphics memory while you use it (0.55 GB for the light model)",
     "keeps": "Nothing", "needs": ["editor"], "keys": {"llm_enabled": True}},
    {"id": "context", "pillar": "voice", "name": "Spell names from the screen",
     "does": "Reads the window you're typing into, so names and terms on screen come out spelled right.",
     "examples": ["Names like Anastasia, OllamaClient and CS2 spelled the way the chat spells them"],
     "cost": "About 5 ms, done while you speak", "keeps": "Nothing", "needs": [],
     "keys": {"context_from_window": True}},
    {"id": "screen_text", "pillar": "memory", "name": "Screen memory",
     "does": "Remembers the text of the windows you use, so you can search it or ask about it later.",
     "examples": ["“Murmur, what was that link I saw this morning?”"],
     "cost": "0.01% CPU and 10 MB of memory", "keeps": "Text only, encrypted, 14 days",
     "needs": [], "keys": {"screen_memory": True}, "privacy": "text"},
    {"id": "ocr", "pillar": "memory", "name": "Read every app", "requires": ["screen_text"],
     "does": "Also reads apps that hide their text (Claude, WhatsApp, images) with Windows' own text recognition.",
     "examples": ["Messages in the WhatsApp app become searchable"],
     "cost": "About 0.1 s per read; 110 MB while in use", "keeps": "Text only; the picture is deleted at once",
     "needs": [], "keys": {"read_hidden_text": True}, "privacy": "text"},
    {"id": "timeline", "pillar": "memory", "name": "Screenshots and Timeline", "requires": ["screen_text"],
     "does": "Keeps a screenshot whenever your screen changes. Scroll back through your day and jump to any moment.",
     "examples": ["“Murmur, what was I doing at 3 pm?” opens that moment"],
     "cost": "About 0.27 s of CPU per screenshot, at most every 5 s; up to 5 GB of disk",
     "keeps": "Screenshots for 7 days, text for 30 days, encrypted", "needs": [],
     "keys": {"memory_screenshots": True, "memory_days": 30}, "privacy": "screenshots"},
    {"id": "audio", "pillar": "memory", "name": "Audio memory", "requires": ["screen_text"],
     "does": "Remembers what is said in videos, lessons and calls playing on this PC. Never your microphone.",
     "examples": ["“Murmur, what did the teacher say about the test?”"],
     "cost": "About 0.6 s of graphics card time per 10 s of speech", "keeps": "Text only, never the audio",
     "needs": ["whisper"], "keys": {"audio_memory": True}, "privacy": "audio",
     "warning": "Other people in a call are included. Tell them, and follow your school's or company's rules."},
    {"id": "ask", "pillar": "agent", "name": "Ask Murmur",
     "does": "Start with “Murmur, …” to open apps and sites, set reminders, control music, find files, or ask a question.",
     "examples": ["“Murmur, open YouTube and set a timer for 10 minutes”", "“Murmur, find my physics homework”"],
     "cost": "Nothing while idle; questions load the Ask model for 30 s",
     "keeps": "Reminders and notes you ask it to keep", "needs": [], "keys": {"ask_mode": True},
     "optional": ["ask_model"]},
    {"id": "skills", "pillar": "agent", "name": "Skills", "requires": ["ask"],
     "does": "Teach your own shortcuts by voice. Murmur shows the steps and saves them only when you press Save.",
     "examples": ["“Murmur, when I say study mode, open Notion and YouTube”"],
     "cost": "Nothing", "keeps": "The skills you save", "needs": [], "keys": {}},
    {"id": "agent", "pillar": "agent", "name": "Agent", "requires": ["ask"],
     "does": "For requests Murmur doesn't know, your local model chains its safe actions. It never deletes, sends or types by itself.",
     "examples": ["“Murmur, open my homework and set a timer for 40 minutes”",
                  "“How much battery do I have, and pause the music”"],
     "cost": "1-6 s per request on the Ask model", "keeps": "Nothing extra",
     "needs": ["ask_model"], "keys": {"agent_tools": True}},
]

# what each model is, and how big
MODELS_INFO = {
    "whisper": {"name": "Speech recognition (Whisper large-v3-turbo)", "size_gb": 1.6},
    "editor": {"name": "Cleanup model (murmur-editor 1.5B)", "size_gb": 1.1},
    "ask_model": {"name": "Ask model (qwen3.5 9B, uses your Ollama copy if you have one)", "size_gb": 6.6},
}


def module(mid):
    return next(m for m in MODULES if m["id"] == mid)


def is_on(cfg, m):
    if m.get("core"):
        return True
    if m["id"] == "skills":
        return bool(cfg.get("ask_mode", True))
    return all(cfg.get(k) == v or (isinstance(v, bool) and bool(cfg.get(k)) == v) for k, v in m["keys"].items()
               if k != "memory_days")


def set_on(cfg, mid, on):
    """Switch a module, with what it depends on (on) or what depends on it (off). Returns the changed keys."""
    m = module(mid)
    changes = {}
    if on:
        for r in m.get("requires", []):
            changes.update(module(r)["keys"])
        changes.update(m["keys"])
    else:
        for k, v in m["keys"].items():
            if k == "memory_days":
                changes[k] = 14
            elif isinstance(v, bool):
                changes[k] = not v
        for other in MODULES:                      # switching off Screen memory also stops what builds on it
            if mid in other.get("requires", []):
                for k, v in other["keys"].items():
                    if isinstance(v, bool):
                        changes[k] = not v
    if changes:
        cfg.update(**changes)
    return changes


# ---------------------------------------------------------------- hardware
def hardware():
    """What this PC has: GPU (NVIDIA via nvidia-smi), graphics memory, RAM, CPU threads, free disk."""
    import psutil
    hw = {"gpu": None, "vram_gb": 0.0, "vram_used_gb": 0.0, "ram_gb": round(psutil.virtual_memory().total / 1e9, 1),
          "threads": psutil.cpu_count() or 1, "disk_free_gb": round(psutil.disk_usage(DATA).free / 1e9)}
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=5, creationflags=0x08000000).stdout.strip()
        if out:
            name, total, used = [x.strip() for x in out.splitlines()[0].split(",")]
            hw.update(gpu=name, vram_gb=round(float(total) / 1024, 1), vram_used_gb=round(float(used) / 1024, 1))
    except Exception:
        pass
    try:
        b = psutil.sensors_battery()
        hw["laptop"] = b is not None
    except Exception:
        hw["laptop"] = False
    return hw


def recommend(hw):
    """A setup that fits: which modules, which editor, and a one-line reason."""
    vram, ram = hw.get("vram_gb", 0), hw.get("ram_gb", 0)
    if vram >= 7.5 and ram >= 15:
        return {"modules": ["dictation", "editor", "context", "screen_text", "ask", "skills"], "editor": "murmur-editor-v3-15b",
                "tier": "strong", "why": f"With {vram:g} GB of graphics memory, everything runs fast here, Full included."}
    if vram >= 4:
        return {"modules": ["dictation", "editor", "context", "screen_text", "ask", "skills"],
                "editor": "murmur-editor-s05v4-soup-taught", "tier": "medium",
                "why": f"With {vram:g} GB of graphics memory, the light cleanup model leaves room for your games and apps."}
    return {"modules": ["dictation", "editor", "context", "ask", "skills"], "editor": "murmur-editor-s05v4-soup-taught",
            "tier": "cpu", "why": "No NVIDIA graphics card: speech runs on the processor (a little slower), "
                                  "with the light cleanup model."}


# ---------------------------------------------------------------- models present?
def models_status(cfg, llm=None):
    def whisper():
        name = re.sub(r"[^\w.-]", "-", str(cfg.get("model", "large-v3-turbo")))
        return any(name.split("-")[-1] in d or "whisper" in d for d in os.listdir(MODELS)) if os.path.isdir(MODELS) else False

    tags = []
    if llm is not None:
        try:
            import requests
            tags = [m["name"] for m in requests.get(llm.url + "/api/tags", timeout=2).json().get("models", [])]
        except Exception:
            tags = []
    editor = str(cfg.get("llm_model", ""))
    ask = str(cfg.get("ask_model", ""))
    user_has_ask = False
    try:
        from .ask import user_ollama_models_dir
        d = user_ollama_models_dir()
        name, _, tag = ask.partition(":")
        user_has_ask = os.path.exists(os.path.join(d, "manifests", "registry.ollama.ai", "library", name, tag or "latest"))
    except Exception:
        pass
    return {"whisper": whisper(),
            "editor": any(t.split(":")[0] == editor.split(":")[0] for t in tags),
            "ask_model": any(t.split(":")[0] == ask.split(":")[0] and (t.split(":")[1:] == ask.split(":")[1:] or ":" not in ask)
                             for t in tags) or user_has_ask}


def snapshot(cfg, llm=None):
    """Everything the Modules page shows."""
    have = models_status(cfg, llm)
    out = []
    for m in MODULES:
        missing = [n for n in m["needs"] if not have.get(n)]
        out.append({k: m[k] for k in ("id", "pillar", "name", "does", "examples", "cost", "keeps") if k in m} |
                   {"on": is_on(cfg, m), "core": bool(m.get("core")), "requires": m.get("requires", []),
                    "privacy": m.get("privacy", ""), "warning": m.get("warning", ""),
                    "missing": [MODELS_INFO[n] | {"id": n} for n in missing]})
    return {"pillars": PILLARS, "modules": out, "models": have}
