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
    return _apps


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
