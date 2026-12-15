"""Things Ask mode can DO (besides answering), all local:

- open:  "Murmur, open YouTube / Telegram / that Kubernetes page from this morning" -> a site, an app from
         the Start menu, or a link from screen memory. Opening is harmless and easy to undo, so it just happens.
- search: "Murmur, google how to ..." -> opens a web search in your browser.
Writing text (reply / draft / translate) lives in ask.py: it is shown on the card and only goes into the
app when you press Insert.
"""
import difflib
import glob
import logging
import os
import re
import urllib.parse

log = logging.getLogger(__name__)

SITES = {
    "youtube": "https://www.youtube.com", "ютуб": "https://www.youtube.com", "ютюб": "https://www.youtube.com",
    "google": "https://www.google.com", "гугл": "https://www.google.com",
    "gmail": "https://mail.google.com", "почта": "https://mail.google.com", "mail": "https://mail.google.com",
    "github": "https://github.com", "гитхаб": "https://github.com",
    "chatgpt": "https://chatgpt.com", "чат gpt": "https://chatgpt.com", "чатгпт": "https://chatgpt.com",
    "claude": "https://claude.ai", "клод": "https://claude.ai",
    "translate": "https://translate.google.com", "переводчик": "https://translate.google.com",
    "google translate": "https://translate.google.com",
    "maps": "https://maps.google.com", "карты": "https://maps.google.com", "google maps": "https://maps.google.com",
    "drive": "https://drive.google.com", "google drive": "https://drive.google.com", "диск": "https://drive.google.com",
    "docs": "https://docs.google.com", "google docs": "https://docs.google.com",
    "calendar": "https://calendar.google.com", "календарь": "https://calendar.google.com",
    "wikipedia": "https://www.wikipedia.org", "википедия": "https://ru.wikipedia.org",
    "reddit": "https://www.reddit.com", "реддит": "https://www.reddit.com",
    "twitter": "https://x.com", "x": "https://x.com", "твиттер": "https://x.com",
    "instagram": "https://www.instagram.com", "инстаграм": "https://www.instagram.com", "инста": "https://www.instagram.com",
    "vk": "https://vk.com", "вк": "https://vk.com", "вконтакте": "https://vk.com",
    "netflix": "https://www.netflix.com", "twitch": "https://www.twitch.tv", "твич": "https://www.twitch.tv",
    "kaspi": "https://kaspi.kz", "каспи": "https://kaspi.kz",
    "hugging face": "https://huggingface.co", "huggingface": "https://huggingface.co",
}

# Windows' own apps (not in the Start menu as shortcuts)
BUILTIN = {
    "calculator": "calc.exe", "калькулятор": "calc.exe", "notepad": "notepad.exe", "блокнот": "notepad.exe",
    "paint": "mspaint.exe", "file explorer": "explorer.exe", "explorer": "explorer.exe", "files": "explorer.exe",
    "проводник": "explorer.exe", "task manager": "taskmgr.exe", "диспетчер задач": "taskmgr.exe",
    "settings": "ms-settings:", "настройки": "ms-settings:", "параметры": "ms-settings:",
    "terminal": "wt.exe", "терминал": "wt.exe", "command prompt": "cmd.exe", "snipping tool": "ms-screenclip:",
    "downloads": os.path.join(os.path.expanduser("~"), "Downloads"), "загрузки": os.path.join(os.path.expanduser("~"), "Downloads"),
    "documents": os.path.join(os.path.expanduser("~"), "Documents"), "документы": os.path.join(os.path.expanduser("~"), "Documents"),
    "desktop": os.path.join(os.path.expanduser("~"), "Desktop"), "рабочий стол": os.path.join(os.path.expanduser("~"), "Desktop"),
}

# how Whisper writes app names in Russian -> the name on the shortcut
RU_NAMES = {
    "телеграм": "telegram", "телеграмм": "telegram", "хром": "chrome", "гугл хром": "chrome", "дискорд": "discord",
    "стим": "steam", "спотифай": "spotify", "ворд": "word", "эксель": "excel", "повер поинт": "powerpoint",
    "ватсап": "whatsapp", "вотсап": "whatsapp", "зум": "zoom", "обс": "obs", "эдж": "edge", "фотошоп": "photoshop",
    "вс код": "visual studio code", "виэс код": "visual studio code", "ноушен": "notion", "олама": "ollama",
}
SKIP_LNK = re.compile(r"(?i)uninstall|удал|readme|help|website|documentation|release notes|license|support|manual")


def _norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", s.lower())).strip()


_apps = None


def start_menu_apps():
    """{normalized name: shortcut path} from both Start menus (cached for this session)."""
    global _apps
    if _apps is None:
        _apps = {}
        roots = [os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), r"Microsoft\Windows\Start Menu\Programs"),
                 os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs")]
        for root in roots:
            for p in glob.glob(os.path.join(root, "**", "*.lnk"), recursive=True) + \
                    glob.glob(os.path.join(root, "**", "*.url"), recursive=True):
                name = os.path.splitext(os.path.basename(p))[0]
                if not SKIP_LNK.search(name):
                    _apps.setdefault(_norm(name), p)
        for name, aumid in _store_apps():       # Microsoft Store apps (WhatsApp, Claude…) have no shortcut file
            if not SKIP_LNK.search(name):
                _apps.setdefault(_norm(name), "shell:AppsFolder\\" + aumid)
    return _apps


def _store_apps():
    """(name, AppUserModelID) of Store apps from Windows' own list (Get-StartApps, ~2 s, once per session)."""
    import json
    import subprocess
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
                              "Get-StartApps | Where-Object { $_.AppID -like '*!*' } | ConvertTo-Json -Compress"],
                             capture_output=True, timeout=20, creationflags=0x08000000).stdout.decode("utf-8", "replace")
        rows = json.loads(out or "[]")
        rows = [rows] if isinstance(rows, dict) else rows
        return [(r["Name"], r["AppID"]) for r in rows if r.get("Name") and r.get("AppID")]
    except Exception as e:
        log.debug("Store apps unavailable: %s", e)
        return []


def prefetch():
    """Build the app list in the background so the first 'open …' is instant."""
    import threading
    threading.Thread(target=start_menu_apps, daemon=True, name="apps-prefetch").start()


# opened in the browser when the app isn't installed
WEB_APPS = {"notion": "https://www.notion.so", "ноушен": "https://www.notion.so", "spotify": "https://open.spotify.com",
            "спотифай": "https://open.spotify.com", "discord": "https://discord.com/app", "дискорд": "https://discord.com/app",
            "whatsapp": "https://web.whatsapp.com", "ватсап": "https://web.whatsapp.com", "вотсап": "https://web.whatsapp.com",
            "telegram": "https://web.telegram.org", "телеграм": "https://web.telegram.org", "slack": "https://app.slack.com",
            "figma": "https://www.figma.com", "zoom": "https://app.zoom.us", "outlook": "https://outlook.live.com",
            "teams": "https://teams.microsoft.com", "canva": "https://www.canva.com", "steam": "https://store.steampowered.com"}


def find_anything(target):
    """An installed app first, then a known site, then the app's website. None if nothing matches."""
    return find_app(target) or find_site(target) or WEB_APPS.get(_norm(target))


def find_app(target):
    t = _norm(RU_NAMES.get(_norm(target), target))
    if not t:
        return None
    if t in BUILTIN:
        return BUILTIN[t]
    apps = start_menu_apps()
    if t in apps:
        return apps[t]
    words = t.split()
    # every spoken word is in the name ("code" -> "Visual Studio Code"): prefer the shortest such name
    hits = [n for n in apps if all(re.search(r"\b" + re.escape(w), n) for w in words)]
    if hits:
        return apps[min(hits, key=len)]
    close = difflib.get_close_matches(t, list(apps), n=1, cutoff=0.8)
    return apps[close[0]] if close else None


def find_site(target):
    t = _norm(target)
    t = re.sub(r"^(the |сайт |site )", "", t)
    if t in SITES:
        return SITES[t]
    m = re.search(r"\b([a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|org|net|io|ai|dev|ru|kz|app|co|tv|me|gg))\b", target.lower())
    if m:
        return "https://" + m.group(1)
    t2 = re.sub(r"\s+(dot)\s+", ".", t)                      # "github dot com"
    if re.fullmatch(r"[a-z0-9-]+\.[a-z]{2,}", t2):
        return "https://" + t2
    return None


def find_remembered_link(target, memory, keywords, time_window):
    """A page from screen memory: 'that Kubernetes page from this morning'."""
    if memory is None:
        return None
    words = keywords(target)
    if not words:
        return None
    since, until, _ = time_window(target)
    for hit in memory.find_links(words, since, until):
        return hit
    return None


def open_target(where):
    os.startfile(where)
    log.info("Ask mode: opened %s", where if where.startswith("http") or where.endswith(".exe") or ":" in where[:12]
             else os.path.basename(where))


def search_url(query):
    return "https://www.google.com/search?q=" + urllib.parse.quote_plus(query)


# ---------------------------------------------------------------- media and volume (media keys, like a keyboard)
import ctypes
import time

VK = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "mute": 0xAD, "volume_down": 0xAE, "volume_up": 0xAF}

MEDIA = [  # (regex on the request, action)
    (r"^(?:pause|resume|unpause|stop)(?: the)?(?: music| video| song| playback| it| the music)?$|"
     r"^play(?: the)? (?:music|video|song)$|^play$|^(?:music|video) (?:pause|play)$|"
     r"^(?:пауза|поставь на паузу|сними с паузы|продолжи(?: музыку| видео)?|включи музыку|останови(?: музыку| видео)?|"
     r"выключи музыку|стоп)$", "play_pause"),
    (r"^(?:next|skip)(?: (?:the )?(?:song|track|video))?$|^(?:следующ\w*|дальше|пропусти)(?: \w+)?$", "next"),
    (r"^(?:previous|go back(?: a)?|last)(?: (?:song|track|video))$|^previous$|^(?:предыдущ\w*|назад)(?: \w+)?$", "previous"),
    (r"^(?:un)?mute(?: (?:the )?(?:sound|volume|audio))?$|^(?:выключи|включи) звук$|^без звука$|^звук$", "mute"),
    (r"^(?:turn (?:it |the (?:volume|sound|music) )?up|volume up|louder|make it louder|громче|сделай громче|прибавь(?: звук)?)$", "volume_up"),
    (r"^(?:turn (?:it |the (?:volume|sound|music) )?down|volume down|quieter|softer|make it quieter|тише|сделай тише|убавь(?: звук)?)$", "volume_down"),
]
SET_VOLUME = re.compile(r"(?i)^(?:set (?:the )?)?(?:volume|sound|громкость|звук)(?: to| на)?\s+(\d{1,3})\s*(?:%|percent|процент\w*)?$|"
                        r"^(?:сделай|поставь) (?:громкость|звук) (?:на )?(\d{1,3})\s*(?:%|процент\w*)?$")


def _press(vk, times=1):
    user32 = ctypes.windll.user32
    for _ in range(times):
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, 2, 0)        # KEYEVENTF_KEYUP
        if times > 1:
            time.sleep(0.004)


def media_command(text):
    """'pause the music', 'next song', 'громче', 'volume 30' -> (action, value) or None."""
    t = re.sub(r"[.!?,]+$", "", text.strip().lower())
    t = re.sub(r"^(?:please |can you |could you |пожалуйста,? )", "", t)
    t = re.sub(r"^(?:turn|put|make) (?:the )?(volume|sound) (?:up |down )?(?=to |at )", r"\1 ", t).replace(" at ", " to ")
    m = SET_VOLUME.match(t)
    if m:
        return "set_volume", max(0, min(100, int(m.group(1) or m.group(2))))
    for rx, act in MEDIA:
        if re.match(rx, t):
            return act, None
    return None


def run_media(action, value=None):
    """Media keys work with Spotify, YouTube in the browser, the Windows player… One volume step is 2%."""
    if action == "set_volume":
        _press(VK["volume_down"], 50)                  # to 0, then up in 2% steps
        _press(VK["volume_up"], round(value / 2))
    elif action in ("volume_up", "volume_down"):
        _press(VK[action], 5)                          # 10%
    else:
        _press(VK[action])
    log.info("Ask mode: media %s %s", action, "" if value is None else value)


# ---------------------------------------------------------------- finding your files by name
FILE_ROOTS = [os.path.join(os.path.expanduser("~"), d) for d in ("Desktop", "Documents", "Downloads", "OneDrive", "Pictures",
                                                                 "Videos", "Music")]
SKIP_DIRS = re.compile(r"(?i)^(?:\.|node_modules$|__pycache__$|\.?venv$|site-packages$|appdata$|\$recycle|cache|"
                       r"ollama-models$|models$|out$|build$|dist$|target$)")
FIND = re.compile(r"(?i)^(?:please\s+)?(?:find|where is|where's|locate|search (?:my )?(?:files|computer|pc) for|"
                  r"найди(?: мне)?|где(?: лежит| мой| моя| мои| моё)?)\s+(?!out\b|что\b|как\b)(?:the |my |a |файл\w* |документ\w* |мой |мою |моё |мои )*(.+)$")
FILE_WORDS = re.compile(r"(?i)\b(?:file|files|document|doc|pdf|folder|photo|picture|image|video|presentation|"
                        r"файл\w*|документ\w*|папк\w*|фото\w*|картинк\w*|видео|презентаци\w*)\b")


def find_files(words, roots=None, limit=8, budget_s=2.5, max_depth=5):
    """Files whose NAME contains the spoken words (any order; Russian stems too). Newest and best matches first.
    Only names are read, never contents; stops after `budget_s` seconds."""
    def stem(w):
        w = w.lower()
        return w[:max(4, len(w) - 2)] if re.search(r"[а-яё]", w) and len(w) > 5 else w.rstrip("s") if len(w) > 4 else w
    stems = [stem(w) for w in words if len(w) >= 2]
    if not stems:
        return []
    t0, hits = time.time(), []
    for root in roots or FILE_ROOTS:
        if not os.path.isdir(root):
            continue
        base_depth = root.rstrip("\\/").count(os.sep)
        for d, dirs, files in os.walk(root):
            if time.time() - t0 > budget_s:
                break
            depth = d.count(os.sep) - base_depth
            dirs[:] = [x for x in dirs if not SKIP_DIRS.match(x)] if depth < max_depth else []
            for name in files + dirs:
                low = _norm(re.sub(r"[_\-.]+", " ", name))
                score = sum(1 for s in stems if s in low)
                if score:
                    p = os.path.join(d, name)
                    try:
                        mt = os.path.getmtime(p)
                    except OSError:
                        continue
                    hits.append((score, mt, p))
    hits.sort(key=lambda h: (-h[0], -h[1]))
    best = hits[0][0] if hits else 0
    need = len(stems) if best == len(stems) else max(1, best)
    return [p for s, mt, p in hits if s >= need][:limit]


def show_in_folder(path):
    import subprocess
    subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
