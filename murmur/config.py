"""Settings storage. Everything lives in murmur/data/config.json (created on first run)."""
import copy
import json
import os
import threading
import time

PKG = os.path.dirname(os.path.abspath(__file__))          # the murmur package (its ui/ and model files)
ROOT = os.path.dirname(PKG)
INSTALLED = os.path.exists(os.path.join(ROOT, "installed.json"))    # written by the installer (packaging/build.py)
# Your data: the project's data/ folder when run from source, %LOCALAPPDATA%\Murmur when installed
# (kept when Murmur is updated or uninstalled, unless you choose to delete it). MURMUR_DATA overrides both.
DATA = os.environ.get("MURMUR_DATA") or (
    os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Murmur") if INSTALLED else os.path.join(ROOT, "data"))
MODELS = os.path.join(DATA, "models")
CONFIG_PATH = os.path.join(DATA, "config.json")
HISTORY_PATH = os.path.join(DATA, "history.jsonl")
LOG_PATH = os.path.join(DATA, "murmur.log")

STYLES = ["neutral", "formal", "casual", "code", "prompt", "verbatim"]
CONFIG_VERSION = 3

DEFAULTS = {
    # --- hotkeys (hold to talk; double-tap for hands-free; Esc cancels) ---
    "hotkey_dictate": "ctrl+windows",
    "hotkey_command": "ctrl+windows+alt",
    "hotkey_paste_last": "ctrl+alt+shift+v",
    "hotkey_cancel": "esc",
    "tap_threshold": 0.30,        # presses shorter than this are "taps"
    "double_tap_window": 0.45,    # two taps within this = hands-free mode
    "max_record_seconds": 900,
    # mouse side buttons: x1 = rear ("Back"), x2 = front ("Forward")
    "mouse_buttons": True,
    "mouse_dictate_button": "x1",   # click = start, click again = stop & insert
    "mouse_enter_button": "x2",
    "mouse_passthrough_fullscreen": True,   # in fullscreen games/videos the side buttons work as normal
    "mouse_fullscreen_apps": [         # ...except in these: people write in them, also in full screen
        "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe", "zen.exe", "claude.exe", "chatgpt.exe",
        "code.exe", "cursor.exe", "windowsterminal.exe", "notepad.exe", "obsidian.exe", "notion.exe", "slack.exe", "discord.exe",
        "telegram.exe", "whatsapp.exe", "whatsapp.root.exe", "winword.exe", "powerpnt.exe", "excel.exe", "outlook.exe", "onenote.exe"],
    "mouse_passthrough_apps": ["cs2.exe", "valorant.exe", "dota2.exe", "r5apex.exe", "fortniteclient-win64-shipping.exe",
                               "overwatch.exe", "leagueoflegends.exe", "minecraft.exe", "javaw.exe"],     # click = Enter; while talking = stop, insert AND send

    # --- speech recognition ---
    "device": "auto",                         # auto | cuda | cpu
    "whisper_model": "large-v3-turbo",        # used on GPU
    "whisper_model_cpu": "small",             # used if GPU is unavailable
    "compute_type_gpu": "int8_float16",       # ~0.9 GB VRAM (float16 = ~1.6 GB)
    "language": "auto",                       # auto, or a code like "en", "ru"
    "languages": [],                          # restrict auto-detect, e.g. ["en", "ru"]
    "whisper_rescue": True,                   # retry very quiet/whispered audio without VAD
    "microphone": None,                       # None = system default

    # --- AI cleanup (local LLM through Ollama) ---
    "llm_enabled": True,
    "llm_url": "http://127.0.0.1:11435",          # Murmur's OWN Ollama server (never shared)
    "user_ollama_url": "http://127.0.0.1:11434",  # your Ollama: only read, to stay out of its way
    "llm_model": "murmur-editor-v3-15b",
    "llm_keep_alive": "5m",       # AI model leaves VRAM after 5 idle minutes
    "llm_guest_keep_alive": "60s",  # ...or after 1 minute while your own models are loaded
    "llm_gpu_need_mb": 2600,      # editor uses the GPU only if this much VRAM is free, else CPU
    "whisper_idle_unload_min": 30,  # speech model leaves the GPU after 30 idle minutes (0 = never)
    "llm_preload_on_press": True, # start loading the AI the moment you press the hotkey
    "llm_timeout": 12,

    # --- formatting ---
    "polish": "smart",             # smart = understands intent & rewrites clearly | light = minimal edits
    "default_style": "neutral",
    # prompt  = everything you say becomes a clear prompt for an AI (Murmur's main job)
    # everyday = normal dictation with per-app tone (casual / formal / code), never rewritten as a prompt
    "dictation_mode": "prompt",
    "hotkey_mode_toggle": "ctrl+alt+m",
    "remove_fillers": True,
    "spoken_newlines": True,       # "new line" / "new paragraph"
    "press_enter_phrases": ["press enter"],  # say at the end to auto-send
    "add_trailing_space": False,

    # per-app tone (process name -> style) and window-title keywords (for browsers)
    "app_styles": {
        "slack.exe": "casual", "discord.exe": "casual", "telegram.exe": "casual",
        "whatsapp.exe": "casual", "signal.exe": "casual", "ms-teams.exe": "casual",
        "teams.exe": "casual", "messenger.exe": "casual",
        "outlook.exe": "formal", "olk.exe": "formal", "thunderbird.exe": "formal",
        "winword.exe": "formal", "powerpnt.exe": "formal",
        "code.exe": "code", "cursor.exe": "code", "windsurf.exe": "code",
        "windowsterminal.exe": "code", "wt.exe": "code", "pycharm64.exe": "code",
        "idea64.exe": "code", "devenv.exe": "code", "zed.exe": "code",
        "chatgpt.exe": "prompt", "claude.exe": "prompt", "perplexity.exe": "prompt",
    },
    "title_styles": {
        "gmail": "formal", "outlook": "formal", "linkedin": "formal",
        "slack": "casual", "discord": "casual", "whatsapp": "casual",
        "telegram": "casual", "messenger": "casual", "instagram": "casual",
        "github": "code", "stack overflow": "code",
        "chatgpt": "prompt", "claude": "prompt", "gemini": "prompt", "perplexity": "prompt",
        "copilot": "prompt", "deepseek": "prompt", "grok": "prompt", "mistral": "prompt",
    },

    # --- personal vocabulary ---
    "dictionary": ["Murmur", "Ollama", "Claude", "ChatGPT", "faster-whisper"],
    "replacements": {},            # "misheard phrase": "correct phrase"
    "snippets": {
        "insert shrug": "¯\\_(ツ)_/¯",
        "my sign off": "Best regards,\nYour Name",
    },

    # --- behaviour ---
    "insert_method": "paste",      # paste | type
    "restore_clipboard": True,
    "sounds": True,
    "show_idle_pill": True,
    "popup_when_no_textbox": True,     # nowhere to type (desktop, a list had focus): show a Copy / Insert card
    "ask_mode": True,                  # start a dictation with "Murmur, ..." to ask instead of type
    "ask_model": "qwen3.5:9b-q4_K_M",  # your own Ollama model, hard-linked into Murmur's private server
    "check_enabled": False,            # Check: Murmur uses an app your AI made and shows what really happened
    "savepoint_folders": [],           # projects that get a save point by themselves when something changed
    "savepoint_minutes": 5,
    "ask_keep_alive": "30s",           # unload it this soon after answering
    "keep_audio": True,                # keep recordings for History > review (local only)
    "audio_keep_days": 7,              # ...for this many days
    "audio_max_mb": 500,               # ...and at most this much disk
    "read_hidden_text": False,
    "agent_tools": False,
    "memory_screenshots": False,   # Full: keep screenshots of the screen when it changes (timeline), OCR their text
    "frames_seconds": 5,
    "frames_days": 7,
    "frames_max_gb": 5,
    "frames_quality": 60,
    "frames_width": 1600,
    "frames_min_change": 1.5,
    "frames_ocr": True,
    "voice_replies": False,        # Voice replies module: read answers out loud
    "voice_engine": "windows",     # windows | kokoro (optional download, English) | server (your own)
    "voice_windows_en": "",        # a Windows voice id ("" = the first English one)
    "voice_windows_ru": "",
    "voice_kokoro": "af_heart",
    "voice_server": {},            # {url, key, model, voice}: an OpenAI-style /v1/audio/speech server
    "voice_speed": 1.0,
    "voice_enabled": True,         # Dictation module: hotkeys + mouse buttons + speech model (off = none of it loads)
    "skills_enabled": True,        # Skills module
    "audio_memory": False,         # remember what is SAID in what plays on this PC (text only); its own opt-in          # Full: requests Murmur doesn't know go to your model with Murmur's safe tools         # Full: OCR apps that hide their text (screenshot deleted at once, text kept)
    "screen_memory": False,            # remember the text you saw (local, encrypted, opt-in) — Modules: Screen memory
    "memory_days": 14,                 # delete remembered text after this many days
    "memory_active_seconds": 45,       # re-read the window you stay in at most this often
    "memory_exclude_titles": [],       # windows whose title contains any of these are never remembered
    "context_from_window": True,       # read the focused window's text to spell names/terms right (never stored)
    "mic_keep_warm_seconds": 60,       # keep the mic open this long after a dictation: next press is instant (-1 = always)
    "mic_preroll_seconds": 0.3,        # with a warm mic, include this much audio from just before the press
    "indicator_position": "bottom",   # bottom | top | left | right | bottom-left | bottom-right | top-left | top-right
    "keep_history": True,
    "history_days": 7,                 # the text of a dictation is deleted after this many days (numbers stay)
    "start_with_windows": True,
}


# One switch for the whole app. Full = Light + everything heavier (each can still be changed on its own).
EDITIONS = {
    "light": {"memory_screenshots": False, "read_hidden_text": False, "agent_tools": False},
    "full": {"screen_memory": True, "memory_screenshots": True, "read_hidden_text": True, "agent_tools": True,
             "memory_days": 30},
}
FULL_WARNING = ("Murmur Full keeps screenshots of the screen you're on whenever it changes (about every 5 s while "
                "you work, slower for videos), reads their text, and lets your local model chain actions.\n\n"
                "Everything stays on this PC in a folder encrypted for your Windows account. Password managers, "
                "private/incognito windows, sign-in pages and full-screen games are skipped. Screenshots are deleted "
                "after 7 days (or past 5 GB); text after 30 days. Pause or delete any hour from the tray or the Timeline.\n\n"
                "Switch to Full?")


def edition(cfg):
    return "full" if cfg.get("memory_screenshots") and cfg.get("agent_tools") else "light"


def apply_edition(cfg, name):
    cfg.update(**EDITIONS[name])


class Config:
    def __init__(self):
        self._lock = threading.RLock()
        os.makedirs(DATA, exist_ok=True)
        os.makedirs(MODELS, exist_ok=True)
        self.data = self._load()

    def _load(self):
        data = copy.deepcopy(DEFAULTS)
        choices = os.path.join(ROOT, "setup_choices.json")      # what you picked in the installer, used once
        if not os.path.exists(CONFIG_PATH) and os.path.exists(choices):
            try:
                with open(choices, encoding="utf-8") as f:
                    data.update({k: v for k, v in json.load(f).items() if k in ("start_with_windows",)})
            except Exception:
                pass
        user = None
        if os.path.exists(CONFIG_PATH):
            raw = self._read()
            try:
                user = json.loads(raw)
                data.update(user)
                if user.get("config_version", 1) < 2:
                    # v2: add the new AI-prompt app mappings without touching the user's own entries
                    for key in ("app_styles", "title_styles"):
                        merged = dict(DEFAULTS[key])
                        merged.update(user.get(key) or {})
                        data[key] = merged
                if user.get("config_version", 1) < 3 and user.get("llm_url") in (None, "http://127.0.0.1:11434"):
                    # v3: Murmur's editor moved to its own private Ollama server
                    data["llm_url"] = DEFAULTS["llm_url"]
            except Exception:
                user = None
                os.replace(CONFIG_PATH, CONFIG_PATH + ".broken")
        data["config_version"] = CONFIG_VERSION
        if data != user:                         # reading your settings doesn't rewrite the file for nothing
            self._write(data)
        return data

    @staticmethod
    def _read():
        """The settings file. Another program (antivirus, backup) may lock it for a moment: that must
        never count as broken settings, which would reset everything to the defaults."""
        for attempt in range(20):
            try:
                with open(CONFIG_PATH, "rb") as f:
                    return f.read()
            except OSError:
                if attempt == 19:
                    raise
                time.sleep(0.1)

    def _write(self, data):
        tmp = CONFIG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.replace(tmp, CONFIG_PATH)

    def reload(self):
        with self._lock:
            self.data = self._load()

    def save(self):
        with self._lock:
            self._write(self.data)

    def get(self, key, default=None):
        with self._lock:
            return self.data.get(key, DEFAULTS.get(key, default))

    def __getitem__(self, key):
        return self.get(key)

    def update(self, **kw):
        with self._lock:
            self.data.update(kw)
            self._write(self.data)
