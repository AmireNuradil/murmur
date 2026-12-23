"""A hidden browser that can be used like a person uses one: real clicks and typing, and it describes the page
as text. Uses the Edge that comes with Windows, headless, with a throwaway profile. Nothing shows on screen.

It only opens apps on this PC: when one leads to a website outside, that isn't opened (and is noted), nothing is
ever downloaded, and it knows none of your logins.

    with Browser() as b:
        page = b.page("http://127.0.0.1:8000/")
        print(page.look())                 # [1] text box "New task"   [2] button "Add"
        print(page.act("click", 2))        # what changed
"""
import base64
import itertools
import json
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import time
from urllib.parse import urlsplit

EDGE = [os.path.expandvars(p) for p in (r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
                                        r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe")]


def on_this_pc(url):
    """True for files and servers on this PC."""
    u = urlsplit(url)
    if u.scheme in ("about", "data", "blob", "file", "chrome-error"):
        return u.scheme != "file" or u.netloc in ("", "localhost")
    host = (u.hostname or "").lower()
    return u.scheme in ("http", "https") and (host in ("localhost", "127.0.0.1", "::1") or host.endswith(".localhost"))


class _Socket:
    """Just enough WebSocket (RFC 6455) for the browser's control port on this PC."""

    def __init__(self, url):
        u = urlsplit(url)
        self.s = socket.create_connection((u.hostname, u.port), timeout=30)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f"GET {u.path} HTTP/1.1\r\nHost: {u.netloc}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                        f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        self.buf = b""
        while b"\r\n\r\n" not in self.buf:
            self.buf += self.s.recv(4096)
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise ConnectionError(head[:200])

    def _read(self, n):
        while len(self.buf) < n:
            d = self.s.recv(65536)
            if not d:
                raise ConnectionError("browser closed")
            self.buf += d
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, text, op=1):
        d = text.encode() if isinstance(text, str) else text
        n = len(d)
        head = bytes([0x80 | op]) + (bytes([0x80 | n]) if n < 126 else
                                     bytes([0x80 | 126]) + struct.pack(">H", n) if n < 65536 else
                                     bytes([0x80 | 127]) + struct.pack(">Q", n))
        mask = os.urandom(4)
        self.s.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(d)))

    def recv(self, timeout):
        """One message, or None if nothing came in time."""
        self.s.settimeout(timeout)
        if not self.buf:
            try:
                d = self.s.recv(65536)
            except (TimeoutError, socket.timeout, BlockingIOError):
                return None
            if not d:
                raise ConnectionError("browser closed")
            self.buf += d
        self.s.settimeout(30)
        msg = b""
        while True:
            a, b = self._read(2)
            n = b & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            d = self._read(n)
            op = a & 0x0F
            if op == 9:
                self.send(d, 10)
                return None
            if op == 8:
                raise ConnectionError("browser closed")
            msg += d
            if a & 0x80:
                return msg.decode("utf-8", "replace")


def _remove_profile(d):
    """Delete a throwaway profile; its owner note goes last, so what is still in use now can be cleaned up later."""
    try:
        for e in list(os.scandir(d)):
            if e.is_dir(follow_symlinks=False):
                shutil.rmtree(e.path, ignore_errors=True)
            elif e.name != "owner.txt":
                try:
                    os.remove(e.path)
                except OSError:
                    pass
        if set(os.listdir(d)) <= {"owner.txt"}:
            shutil.rmtree(d, ignore_errors=True)
    except OSError:
        pass
    return not os.path.exists(d)


def clean_up_leftovers():
    """Hidden browsers and their throwaway profiles that a killed Murmur left behind. Each profile says which process
    owns it (Edge itself can't be asked: it restarts itself, so its parent is always gone)."""
    try:
        import psutil
        tmp = tempfile.gettempdir()
        dead = []
        for name in os.listdir(tmp):
            d = os.path.join(tmp, name)
            if not name.startswith("murmur-browser-") or not os.path.isdir(d):
                continue
            try:
                with open(os.path.join(d, "owner.txt")) as f:
                    pid, born = f.read().split()
                if psutil.pid_exists(int(pid)) and abs(psutil.Process(int(pid)).create_time() - float(born)) < 2:
                    continue
            except (OSError, ValueError):
                if time.time() - os.path.getmtime(d) < 3600:       # no note: only if it's surely old
                    continue
            except psutil.Error:
                pass
            dead.append(d)
        if not dead:
            return
        marks = [os.path.normcase(d) for d in dead]
        for p in psutil.process_iter(["name"]):
            if (p.info["name"] or "").lower() == "msedge.exe":
                try:
                    line = os.path.normcase(" ".join(p.cmdline()))
                    if any(m in line for m in marks):
                        p.kill()
                except psutil.Error:
                    continue
        time.sleep(0.5)
        for d in dead:
            _remove_profile(d)
    except Exception:
        pass


class Browser:
    def __init__(self):
        exe = next((p for p in EDGE if os.path.exists(p)), None)
        if not exe:
            raise RuntimeError("Microsoft Edge not found")
        self.dir = tempfile.mkdtemp(prefix="murmur-browser-")
        try:
            import psutil
            with open(os.path.join(self.dir, "owner.txt"), "w") as f:
                f.write(f"{os.getpid()} {psutil.Process().create_time()}")
        except Exception:
            pass
        self.proc = subprocess.Popen(
            [exe, "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={self.dir}", "--no-first-run",
             "--no-default-browser-check", "--disable-extensions", "--disable-sync", "--mute-audio", "--disable-gpu",
             "--disable-background-networking", "--disable-component-update", "--window-size=1100,800", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x08000000)
        port_file = os.path.join(self.dir, "DevToolsActivePort")
        for _ in range(150):
            time.sleep(0.1)
            try:
                with open(port_file) as f:
                    port, path = f.read().split()
                break
            except (OSError, ValueError):
                continue
        else:
            self.close()
            raise RuntimeError("the hidden browser did not start")
        self.port = int(port)
        self.ws = _Socket(f"ws://127.0.0.1:{port}{path}")
        self._ids = itertools.count(1)
        self._pages = {}
        self.call("Browser.setDownloadBehavior", {"behavior": "deny"})

    def call(self, method, params=None, session=None, timeout=20):
        i = next(self._ids)
        m = {"id": i, "method": method, "params": params or {}}
        if session:
            m["sessionId"] = session
        self.ws.send(json.dumps(m))
        end = time.time() + timeout
        while time.time() < end:
            r = self._pump(0.5, i)
            if r is not None:
                if "error" in r:
                    raise RuntimeError(f"{method}: {r['error'].get('message')}")
                return r["result"]
        raise TimeoutError(method)

    def _pump(self, timeout, want=None):
        raw = self.ws.recv(timeout)
        if raw is None:
            return None
        m = json.loads(raw)
        if "id" in m:
            return m if m["id"] == want else None
        p = self._pages.get(m.get("sessionId"))
        if p:
            p._event(m["method"], m.get("params", {}))
        return None

    def idle(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            self._pump(max(0.01, end - time.time()))

    def page(self, url):
        """A new page in its own fresh profile: no cookies or saved data from earlier pages."""
        ctx = self.call("Target.createBrowserContext")["browserContextId"]
        tid = self.call("Target.createTarget", {"url": "about:blank", "browserContextId": ctx, "width": 1100, "height": 800})["targetId"]
        sid = self.call("Target.attachToTarget", {"targetId": tid, "flatten": True})["sessionId"]
        p = self._pages[sid] = Page(self, sid, ctx, tid)
        for d in ("Page", "Runtime"):
            self.call(d + ".enable", session=sid)
        self.call("Fetch.enable", {"patterns": [{"urlPattern": "*", "resourceType": "Document"}]}, sid)
        self.call("Emulation.setDeviceMetricsOverride", {"width": 1100, "height": 760, "deviceScaleFactor": 1, "mobile": False}, sid)
        self.call("Browser.setDownloadBehavior", {"behavior": "deny", "browserContextId": ctx})
        p.open(url)
        return p

    def close(self):
        try:
            self.call("Browser.close", timeout=3)
        except Exception:
            pass
        try:
            self.proc.wait(5)
        except Exception:
            subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"], capture_output=True)
        try:
            self.ws.s.close()
        except Exception:
            pass
        for _ in range(10):
            if _remove_profile(self.dir):
                break
            time.sleep(0.3)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


# Describes what a person would see: one line per line on the page, things you can use get a [number].
LOOK = r"""(() => {
  const out = []; let line = [];
  const nl = () => { if (line.length) { out.push(line.join(' ').trim()); line = []; } };
  const q = s => '"' + String(s || '').replace(/\s+/g, ' ').trim().slice(0, 90) + '"';
  const exact = s => '"' + String(s || '').replace(/\n/g, ' / ').replace(/"/g, "'").slice(0, 200) + '"';      // spaces at the end count
  const rgb = c => { const m = /rgba?\(([^)]+)\)/.exec(c); if (!m) return null; const p = m[1].split(/[ ,\/]+/).map(Number); return [p[0], p[1], p[2], p[3] === undefined ? 1 : p[3]]; };
  const back = e => { for (; e; e = e.parentElement) { const s = getComputedStyle(e); if (s.backgroundImage !== 'none') return null; const c = rgb(s.backgroundColor); if (c && c[3] > 0.5) return c; } return [255, 255, 255, 1]; };
  const lum = c => { const f = v => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }; return .2126 * f(c[0]) + .7152 * f(c[1]) + .0722 * f(c[2]); };
  const unreadable = e => { const a = rgb(getComputedStyle(e).color), b = back(e); if (!a || !b) return false; const x = lum(a), y = lum(b); return a[3] < .1 || (Math.max(x, y) + .05) / (Math.min(x, y) + .05) < 1.25; };
  const covered = e => { const r = e.getBoundingClientRect(); const x = r.x + r.width / 2, y = r.y + r.height / 2; if (x < 0 || y < 0 || x > innerWidth || y > innerHeight) return false; const t = document.elementFromPoint(x, y); return t && t !== e && !e.contains(t) && !t.contains(e) && !(t.closest('label') && t.closest('label').control === e); };
  const label = e => e.getAttribute('aria-label') || (e.labels && e.labels[0] && [...e.labels[0].childNodes].filter(n => n.nodeType === 3 || (n.nodeType === 1 && !n.contains(e))).map(n => n.textContent).join(' ').trim()) || e.placeholder || e.title || e.name || e.id || '';
  let n = 0; window.__w = {};
  const num = e => { window.__w[++n] = e; return '[' + n + ']'; };
  const usable = e => (e.disabled ? ' (disabled)' : '') + (covered(e) ? ' (covered by something else)' : '');
  const walk = e => {
    if (e.nodeType === 3) { const t = e.textContent.replace(/\s+/g, ' '); if (t.trim()) { const p = e.parentElement, s = getComputedStyle(p); let v = t.trim();
        if (s.textDecorationLine.includes('line-through')) v += ' (crossed out)'; if (unreadable(p)) v += ' (INVISIBLE to a person: text has the same colour as its background)'; line.push(v); } return; }
    if (e.nodeType !== 1 || /^(SCRIPT|STYLE|TEMPLATE|NOSCRIPT|HEAD|OPTION)$/.test(e.tagName)) return;
    const s = getComputedStyle(e);
    if (s.display === 'none' || s.visibility === 'hidden' || +s.opacity === 0) return;
    if (e.tagName === 'LABEL' && e.control && e.contains(e.control)) { walk(e.control); return; }      // its words are the field's name already
    const T = e.tagName, r = e.getBoundingClientRect(), block = !/^(inline|contents)/.test(s.display);
    if (T === 'INPUT' || T === 'TEXTAREA') {
      const k = e.type; if (k === 'hidden') return;
      if (k === 'checkbox' || k === 'radio') line.push(`${num(e)} ${k} ${label(e) ? q(label(e)) : ''} (${e.checked ? 'on' : 'off'})${usable(e)}`);
      else if (/^(button|submit|reset)$/.test(k)) line.push(`${num(e)} button ${q(e.value || k)}${usable(e)}`);
      else line.push(`${num(e)} ${k === 'textarea' ? 'text area' : k === 'text' ? 'text box' : k + ' box'} ${q(label(e))} containing ${exact(k === 'password' ? '*'.repeat(e.value.length) : e.value)}${usable(e)}`);
      return; }
    if (T === 'SELECT') { line.push(`${num(e)} list ${q(label(e))} set to ${q(e.selectedOptions[0] && e.selectedOptions[0].text)}, choices: ${[...e.options].map(o => o.text).join(' / ')}${usable(e)}`); return; }
    if (T === 'IMG' || T === 'svg') { if (T === 'IMG' && e.complete && !e.naturalWidth) line.push(`(broken image ${q(e.alt)})`); else if (r.width) line.push(`(picture ${q(e.alt || e.getAttribute('aria-label') || '')})`); return; }
    const ptr = s.cursor === 'pointer' && !(e.parentElement && getComputedStyle(e.parentElement).cursor === 'pointer');
    const act = T === 'BUTTON' || (T === 'A' && e.hasAttribute('href')) || e.getAttribute('role') === 'button' || e.hasAttribute('onclick') || (ptr && T !== 'LABEL');
    if (act && r.width && r.height) {
      if (block && s.display !== 'inline-block') nl();
      const inner = e.querySelector('input,select,button,textarea');
      if (!inner) { const w = (e.innerText || '').trim(), t = (w.length > 2 ? w : '') || e.getAttribute('aria-label') || e.title || w; line.push(`${num(e)} ${T === 'A' ? 'link' : T === 'BUTTON' ? 'button' : 'clickable'} ${t ? q(t) : '(empty)'}${t && unreadable(e) ? ' (INVISIBLE to a person: text has the same colour as its background)' : ''}${usable(e)}`); if (block && s.display !== 'inline-block' && T !== 'BUTTON') nl(); return; } }
    if (block && s.display !== 'inline-block') nl();
    for (const c of e.childNodes) walk(c);
    if (T === 'TD' || T === 'TH') line.push('|');
    if (block && s.display !== 'inline-block') nl();
  };
  if (!document.body) return { title: '', look: 'empty page', lines: [] };
  walk(document.body); nl();
  const hex = c => c ? '#' + c.slice(0, 3).map(v => v.toString(16).padStart(2, '0')).join('') : 'picture';
  const b = back(document.body), d = b && lum(b) < .2;
  return { title: document.title, look: `${d ? 'dark' : 'light'} page (background ${hex(b)})`, lines: out };
})()"""


class Page:
    def __init__(self, browser, sid, ctx, frame):
        self.b, self.sid, self.ctx, self.frame = browser, sid, ctx, frame
        self.notes = []              # pop-ups and errors since the last look
        self.point = None            # where the last click went, for the picture
        self._loaded = False

    def _event(self, method, p):
        if method == "Page.loadEventFired":
            self._loaded = True
        elif method == "Fetch.requestPaused":
            url, ok = p["request"]["url"], p.get("frameId") != self.frame or on_this_pc(p["request"]["url"])
            if not ok:
                self.notes.append(f"it wanted to open another website ({url[:120]}); I stayed in the app")
            self.b.ws.send(json.dumps({"id": next(self.b._ids), "sessionId": self.sid, "method": "Fetch." + ("continueRequest" if ok else "failRequest"),
                                       "params": {"requestId": p["requestId"]} | ({} if ok else {"errorReason": "Aborted"})}))
        elif method == "Page.windowOpen":
            self.notes.append(f"it opened a new tab: {p.get('url', '')[:120]}")
        elif method == "Page.javascriptDialogOpening":
            self.notes.append(f'a pop-up said: "{p.get("message", "")[:200]}"')
            self.b.ws.send(json.dumps({"id": next(self.b._ids), "method": "Page.handleJavaScriptDialog", "sessionId": self.sid,
                                       "params": {"accept": True, "promptText": p.get("defaultPrompt", "") or "test"}}))
        elif method == "Runtime.exceptionThrown":
            d = p["exceptionDetails"]
            text = (d.get("exception") or {}).get("description") or d.get("text", "")
            self.notes.append("the page's code crashed: " + text.split("\n")[0][:200])
        elif method == "Runtime.consoleAPICalled" and p.get("type") == "error":
            self.notes.append("error in the console: " + " ".join(str(a.get("value", a.get("description", ""))) for a in p["args"])[:200])

    def call(self, method, params=None, timeout=20):
        return self.b.call(method, params, self.sid, timeout)

    def js(self, code, wait=False):
        r = self.call("Runtime.evaluate", {"expression": code, "returnByValue": True, "awaitPromise": wait})
        if "exceptionDetails" in r:
            raise RuntimeError((r["exceptionDetails"].get("exception") or {}).get("description", "js error"))
        return r["result"].get("value")

    def open(self, url):
        if not on_this_pc(url):
            raise ValueError("Murmur only checks apps that run on this PC")
        self._loaded = False
        self.call("Page.navigate", {"url": url})
        self._settle()

    def reload(self):
        self._loaded = False
        self.call("Page.reload")
        self._settle()

    def _settle(self):
        end = time.time() + 10
        while not self._loaded and time.time() < end:
            self.b.idle(0.05)
        self.b.idle(0.25)

    def look(self):
        d = self.js(LOOK)
        return d["lines"], d["look"], d["title"]

    def act(self, do, target=0, text=""):
        """Do one thing like a person would. Returns '' or why it could not be done."""
        self.point = None
        if do in ("click", "type", "choose"):
            r = self.js("(() => { const e = (window.__w || {})[%d]; if (!e || !e.isConnected) return null;"
                        " e.scrollIntoView({block: 'center'}); const r = e.getBoundingClientRect();"
                        " return [r.x + r.width / 2, r.y + r.height / 2, e.tagName, e.type || '', !!e.disabled]; })()" % int(target))
            if not r:
                return f"there is no [{target}] on the page"
            x, y, tag, kind, off = r
            self.point = (round(x), round(y))
            if off:
                return f"[{target}] is disabled, so nothing can be done with it"
        if do == "choose" or (do == "click" and tag == "SELECT"):
            ok = self.js("(() => { const e = window.__w[%d]; const w = %s.toLowerCase().trim(); const o = [...(e.options || [])].find(o => o.text.toLowerCase().trim() === w)"
                         " || [...(e.options || [])].find(o => o.text.toLowerCase().includes(w)); if (!o || !w) return false; e.value = o.value;"
                         " e.dispatchEvent(new Event('input', {bubbles: true})); e.dispatchEvent(new Event('change', {bubbles: true})); return true; })()"
                         % (int(target), json.dumps(text)))
            if not ok:
                names = self.js("[...(window.__w[%d].options || [])].map(o => o.text).join(' / ')" % int(target))
                return f"[{target}] is a list: use choose with one of its entries as text: {names}"
        elif do in ("click", "type"):
            if do == "type" and (tag not in ("INPUT", "TEXTAREA") or kind in ("checkbox", "radio", "button", "submit")):
                return f"[{target}] is not something you can type in"
            m = {"x": x, "y": y, "button": "left", "clickCount": 1}
            for t in ("mouseMoved", "mousePressed", "mouseReleased"):
                self.call("Input.dispatchMouseEvent", dict(m, type=t))
            if do == "type":
                self.js("(() => { const e = window.__w[%d]; e.focus(); if (e.select) e.select(); })()" % int(target))
                if kind in ("date", "time", "color", "range", "month", "datetime-local"):
                    self.js("(() => { const e = window.__w[%d]; e.value = %s; e.dispatchEvent(new Event('input', {bubbles: true})); e.dispatchEvent(new Event('change', {bubbles: true})); })()" % (int(target), json.dumps(text)))
                elif text:
                    self.call("Input.insertText", {"text": text})
                else:
                    self._key("Delete", 46)
                got = self.js("(window.__w[%d] || {}).value" % int(target))
                if text and got == "" and kind == "number":
                    return f"[{target}] is a number box: the browser only lets a person type numbers there, so it stayed empty"
        elif do == "enter":
            self._key("Enter", 13, "\r")
        elif do == "wait":
            self.b.idle(2.0)
        elif do == "reload":
            self.reload()
        else:
            return f"unknown action {do}"
        self.b.idle(0.35)
        return ""

    def picture(self):
        """What the page looks like now, as a JPEG."""
        return base64.b64decode(self.call("Page.captureScreenshot", {"format": "jpeg", "quality": 72})["data"])

    def _key(self, key, code, text=""):
        k = {"key": key, "code": key, "windowsVirtualKeyCode": code}
        self.call("Input.dispatchKeyEvent", dict(k, type="keyDown", **({"text": text} if text else {})))
        self.call("Input.dispatchKeyEvent", dict(k, type="keyUp"))

    def take_notes(self):
        out, self.notes = self.notes, []
        return out

    def close(self):
        self.b._pages.pop(self.sid, None)
        try:
            self.b.call("Target.disposeBrowserContext", {"browserContextId": self.ctx})
        except Exception:
            pass

