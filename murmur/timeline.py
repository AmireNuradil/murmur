"""Murmur Timeline: scroll back through your day (Full edition: screenshots + their text; Light: the text).

Open it from the tray, Hub > Memory, or "Murmur, show my timeline" / "Murmur, what was I doing at 3 pm".
- The strip at the bottom is your day: one colour per app. Click or drag on it to scrub; Left/Right step,
  Home/End jump, Ctrl+F searches. A search result jumps to that moment.
- Delete this hour / this day removes text and screenshots for good.
Everything is read from data/memory on this PC; the timeline itself is never recorded.
"""
import colorsys
import datetime
import hashlib
import os
import time
import tkinter as tk
from tkinter import messagebox

from PIL import Image, ImageTk

BG, PANEL, FG, DIM, ACC = "#141417", "#1e1e23", "#ececf1", "#8b8b96", "#f2f2f5"


def app_color(app):
    """A stable, calm colour per app."""
    h = int(hashlib.md5((app or "?").encode()).hexdigest()[:6], 16) / 0xFFFFFF
    r, g, b = colorsys.hls_to_rgb(h, 0.58, 0.45)
    return "#%02x%02x%02x" % (int(r * 255), int(g * 255), int(b * 255))


def nice_app(app):
    a = (app or "").lower().replace(".exe", "").replace(".root", "")
    return {"chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox", "whatsapp": "WhatsApp", "telegram": "Telegram",
            "code": "VS Code", "explorer": "Explorer", "winword": "Word", "excel": "Excel", "powerpnt": "PowerPoint",
            "claude": "Claude", "discord": "Discord", "steam": "Steam", "windowsterminal": "Terminal"}.get(a, a.capitalize())


def day_items(memory, day):
    """Everything stored on a day (datetime.date), oldest first. Screenshots, plus text entries that have no
    screenshot near them (Light edition, or apps read without one)."""
    start = time.mktime(day.timetuple())
    end = start + 86400
    frames = memory.frames(start, end)
    items = [dict(f, kind="frame") for f in frames]
    fts = [f["ts"] for f in frames]
    import bisect
    for e in memory.entries(start, end):
        i = bisect.bisect_left(fts, e["ts"])
        near = any(0 <= j < len(fts) and abs(fts[j] - e["ts"]) < 60 for j in (i - 1, i))   # a screenshot shows it
        if not near or (e["title"] or "").startswith("🔊"):     # what was heard always gets its own entry
            items.append(dict(e, kind="text"))
    items.sort(key=lambda x: x["ts"])
    return items


class Timeline:
    def __init__(self, root, memory, cfg=None):
        self.root, self.memory, self.cfg = root, memory, cfg
        self.win = None
        self.items, self.i = [], 0
        self.day = datetime.date.today()
        self._photo = None
        self._drag = False

    # ------------------------------------------------------------------ window
    def show(self, at=None):
        """Open (or raise) the timeline; `at` = a timestamp to jump to."""
        if self.win is None or not self.win.winfo_exists():
            self._build()
        self.win.deiconify()
        self.win.lift()
        self.win.focus_force()
        if at:
            self.day = datetime.date.fromtimestamp(at)
        self.load_day(self.day, at)

    def _build(self):
        w = self.win = tk.Toplevel(self.root, bg=BG)
        w.title("Murmur Timeline")
        w.geometry("1180x800")
        w.minsize(760, 520)
        try:
            w.iconbitmap(os.path.join(os.path.dirname(self.memory.dir), "murmur.ico"))
        except Exception:
            pass
        top = tk.Frame(w, bg=BG, padx=14, pady=10)
        top.pack(fill="x")
        self._btn(top, "◀", lambda: self.shift_day(-1)).pack(side="left")
        self.day_lbl = tk.Label(top, text="", bg=BG, fg=FG, font=("Segoe UI Semibold", 13), width=22)
        self.day_lbl.pack(side="left", padx=6)
        self._btn(top, "▶", lambda: self.shift_day(1)).pack(side="left")
        self._btn(top, "Today", lambda: self.load_day(datetime.date.today(), time.time())).pack(side="left", padx=(10, 0))
        self.q = tk.Entry(top, bg=PANEL, fg=FG, insertbackground=FG, relief="flat", font=("Segoe UI", 11), width=34)
        self.q.pack(side="right", ipady=5, padx=(8, 0))
        self.q.bind("<Return>", lambda e: self.search())
        tk.Label(top, text="Search", bg=BG, fg=DIM, font=("Segoe UI", 10)).pack(side="right")

        body = tk.Frame(w, bg=BG)
        body.pack(fill="both", expand=True, padx=14)
        self.results = tk.Listbox(body, bg=PANEL, fg=FG, selectbackground="#34343c", relief="flat", highlightthickness=0,
                                  font=("Segoe UI", 10), width=46, activestyle="none")
        self.results.bind("<<ListboxSelect>>", self._pick_result)
        self._hits = []
        self.view = tk.Canvas(body, bg="#0c0c0e", highlightthickness=0)
        self.view.pack(side="left", fill="both", expand=True)
        self.view.bind("<Configure>", lambda e: self._render())

        self.info = tk.Label(w, text="", bg=BG, fg=FG, font=("Segoe UI", 11), anchor="w", padx=14)
        self.info.pack(fill="x", pady=(8, 2))
        self.text = tk.Text(w, bg=PANEL, fg=FG, relief="flat", height=6, wrap="word", font=("Segoe UI", 10),
                            padx=10, pady=6, insertwidth=0)
        self.text.pack(fill="x", padx=14)
        self.strip = tk.Canvas(w, bg=BG, height=66, highlightthickness=0)
        self.strip.pack(fill="x", padx=14, pady=(10, 4))
        self.strip.bind("<Button-1>", self._scrub)
        self.strip.bind("<B1-Motion>", self._scrub)
        self.strip.bind("<Configure>", lambda e: self._draw_strip())
        bottom = tk.Frame(w, bg=BG, padx=14, pady=8)
        bottom.pack(fill="x")
        self.count_lbl = tk.Label(bottom, text="", bg=BG, fg=DIM, font=("Segoe UI", 9))
        self.count_lbl.pack(side="left")
        self.legend = tk.Frame(bottom, bg=BG)
        self.legend.pack(side="left", padx=(16, 0))
        self._btn(bottom, "Delete this day", self.delete_day).pack(side="right")
        self._btn(bottom, "Delete this hour", self.delete_hour).pack(side="right", padx=(0, 8))
        self._btn(bottom, "Open image", self.open_image).pack(side="right", padx=(0, 8))
        self._btn(bottom, "Copy text", self.copy_text).pack(side="right", padx=(0, 8))
        for k, fn in (("<Left>", lambda e: self.step(-1)), ("<Right>", lambda e: self.step(1)),
                      ("<Home>", lambda e: self.go(0)), ("<End>", lambda e: self.go(len(self.items) - 1)),
                      ("<Control-f>", lambda e: self.q.focus_set()), ("<Escape>", lambda e: self.win.withdraw())):
            w.bind(k, fn)
        self.q.bind("<Left>", lambda e: None)
        w.protocol("WM_DELETE_WINDOW", w.withdraw)

    def _btn(self, parent, label, cmd):
        b = tk.Label(parent, text=label, bg=PANEL, fg=FG, font=("Segoe UI", 10), padx=12, pady=5, cursor="hand2")
        b.bind("<Enter>", lambda e: b.config(bg="#2c2c34"))
        b.bind("<Leave>", lambda e: b.config(bg=PANEL))
        b.bind("<ButtonRelease-1>", lambda e: cmd())
        return b

    # ------------------------------------------------------------------ data
    def load_day(self, day, at=None):
        self.day = day
        self.items = day_items(self.memory, day)
        today = datetime.date.today()
        label = "Today" if day == today else "Yesterday" if day == today - datetime.timedelta(days=1) else day.strftime("%A")
        self.day_lbl.config(text=f"{label}, {day.strftime('%d %b %Y')}")
        frames = sum(1 for x in self.items if x["kind"] == "frame")
        self.count_lbl.config(text=f"{frames} screenshots · {len(self.items) - frames} text entries" if self.items else
                              "Nothing stored on this day." + ("" if (self.cfg is None or self.cfg.get("screen_memory"))
                                                              else "  Screen memory is off (Hub → Memory)."))
        for c in self.legend.winfo_children():
            c.destroy()
        from collections import Counter
        for app, _ in Counter(x["app"] for x in self.items).most_common(6):
            tk.Label(self.legend, text="■", bg=BG, fg=app_color(app), font=("Segoe UI", 10)).pack(side="left")
            tk.Label(self.legend, text=nice_app(app), bg=BG, fg=DIM, font=("Segoe UI", 9)).pack(side="left", padx=(1, 10))
        if not self.items:
            self.i = 0
            self._render()
            self._draw_strip()
            return
        if at:
            import bisect
            ts = [x["ts"] for x in self.items]
            j = bisect.bisect_right(ts, at) - 1
            self.i = max(0, min(len(self.items) - 1, j))
        else:
            self.i = len(self.items) - 1
        self._render()
        self._draw_strip()

    def shift_day(self, d):
        days = self.memory.days_with_data()
        cur = self.day.isoformat()
        older = [x for x in days if x < cur]
        newer = sorted(x for x in days if x > cur)
        nxt = (older[0] if older else None) if d < 0 else (newer[0] if newer else None)
        if nxt:
            self.load_day(datetime.date.fromisoformat(nxt))

    def step(self, d):
        self.go(self.i + d)

    def go(self, i):
        if self.items:
            self.i = max(0, min(len(self.items) - 1, i))
            self._render()
            self._draw_marker()

    # ------------------------------------------------------------------ drawing
    def _render(self):
        c = self.view
        c.delete("all")
        W, H = max(1, c.winfo_width()), max(1, c.winfo_height())
        if not self.items:
            c.create_text(W // 2, H // 2, text="Nothing here yet", fill=DIM, font=("Segoe UI", 14))
            self.info.config(text="")
            self._set_text("")
            return
        it = self.items[self.i]
        when = datetime.datetime.fromtimestamp(it["ts"]).strftime("%H:%M:%S")
        self.info.config(text=f"{when}   ·   {nice_app(it['app'])}   ·   {it['title'][:120]}")
        if it["kind"] == "frame" and os.path.exists(it["path"]):
            try:
                img = Image.open(it["path"])
                img.thumbnail((W, H))
                self._photo = ImageTk.PhotoImage(img)
                c.create_image(W // 2, H // 2, image=self._photo)
            except Exception:
                c.create_text(W // 2, H // 2, text="(screenshot unreadable)", fill=DIM, font=("Segoe UI", 12))
            self._set_text(self.memory.frame_text(it["id"]))
        else:
            c.create_text(30, 30, text=it.get("text", "")[:3000], fill=FG, font=("Segoe UI", 11), anchor="nw",
                          width=W - 60)
            self._set_text(it.get("text", ""))

    def _set_text(self, t):
        self.text.config(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", t or "")
        self.text.config(state="disabled")

    def _span(self):
        t0 = self.items[0]["ts"] - 120
        t1 = max(self.items[-1]["ts"] + 120, t0 + 600)
        return t0, t1

    def _x(self, ts):
        t0, t1 = self._span()
        W = max(1, self.strip.winfo_width())
        return 8 + (ts - t0) / (t1 - t0) * (W - 16)

    def _draw_strip(self):
        s = self.strip
        s.delete("all")
        if not self.items:
            return
        t0, t1 = self._span()
        for k, it in enumerate(self.items):
            nxt = self.items[k + 1]["ts"] if k + 1 < len(self.items) else it["ts"] + 60
            end = min(nxt, it["ts"] + 300)                      # a gap over 5 min stays empty
            x0, x1 = self._x(it["ts"]), max(self._x(end), self._x(it["ts"]) + 2)
            s.create_rectangle(x0, 18, x1, 44, fill=app_color(it["app"]), width=0)
        hour = datetime.datetime.fromtimestamp(t0).replace(minute=0, second=0, microsecond=0)
        step = 1 if (t1 - t0) < 6 * 3600 else 2 if (t1 - t0) < 14 * 3600 else 3
        while hour.timestamp() <= t1:
            if hour.timestamp() >= t0:
                x = self._x(hour.timestamp())
                s.create_line(x, 46, x, 51, fill=DIM)
                s.create_text(x, 52, text=hour.strftime("%H:00"), fill=DIM, font=("Segoe UI", 8), anchor="n")
            hour += datetime.timedelta(hours=step)
        self._draw_marker()

    def _draw_marker(self):
        s = self.strip
        s.delete("marker")
        if not self.items:
            return
        x = self._x(self.items[self.i]["ts"])
        s.create_line(x, 10, x, 48, fill=ACC, width=2, tags="marker")
        s.create_polygon(x - 6, 4, x + 6, 4, x, 12, fill=ACC, outline="", tags="marker")

    def _scrub(self, e):
        if not self.items:
            return
        t0, t1 = self._span()
        W = max(1, self.strip.winfo_width())
        ts = t0 + (e.x - 8) / (W - 16) * (t1 - t0)
        import bisect
        j = bisect.bisect_left([x["ts"] for x in self.items], ts)
        cands = [k for k in (j - 1, j) if 0 <= k < len(self.items)]
        self.go(min(cands, key=lambda k: abs(self.items[k]["ts"] - ts)))

    # ------------------------------------------------------------------ search
    def search(self):
        q = self.q.get().strip()
        hits, self._hits = (self.memory.search(q, limit=200) if q else []), []
        for h in sorted(hits, key=lambda h: -h["ts"]):          # one result per moment, newest first
            if any(o["app"] == h["app"] and o["title"] == h["title"] and abs(o["ts"] - h["ts"]) < 300 for o in self._hits):
                continue
            self._hits.append(h)
            if len(self._hits) >= 60:
                break
        self.results.delete(0, "end")
        if not q:
            self.results.pack_forget()
            return
        self.results.pack(side="right", fill="y", padx=(10, 0), before=self.view)
        if not self._hits:
            self.results.insert("end", "  No matches")
            return
        for h in self._hits:
            t = datetime.datetime.fromtimestamp(h["ts"])
            day = "" if t.date() == datetime.date.today() else t.strftime("%d %b ")
            snip = h["snippet"].replace("\n", " ")
            k = snip.find("[")
            snip = ("…" + snip[k - 20:] if k > 25 else snip).replace("[", "").replace("]", "")[:80]
            self.results.insert("end", f"  {day}{t:%H:%M} · {nice_app(h['app'])} · {snip}")

    def _pick_result(self, e):
        sel = self.results.curselection()
        if not sel or sel[0] >= len(self._hits):
            return
        ts = self._hits[sel[0]]["ts"]
        day = datetime.date.fromtimestamp(ts)
        if day != self.day:
            self.load_day(day, ts + 1)
        frames = [k for k, x in enumerate(self.items) if x["kind"] == "frame" and abs(x["ts"] - ts) < 120]
        if frames:                                     # the screenshot of that moment, if there is one
            self.go(min(frames, key=lambda k: abs(self.items[k]["ts"] - ts)))
        else:
            import bisect
            j = bisect.bisect_right([x["ts"] for x in self.items], ts + 1) - 1
            self.go(max(0, j))

    # ------------------------------------------------------------------ actions
    def copy_text(self):
        t = self.text.get("1.0", "end").strip()
        if t:
            self.win.clipboard_clear()
            self.win.clipboard_append(t)

    def open_image(self):
        if self.items and self.items[self.i]["kind"] == "frame":
            os.startfile(self.items[self.i]["path"])

    def delete_hour(self):
        if not self.items:
            return
        t = datetime.datetime.fromtimestamp(self.items[self.i]["ts"]).replace(minute=0, second=0, microsecond=0)
        if messagebox.askyesno("Murmur", f"Delete everything from {t:%H:00}–{t:%H:59} on {t:%d %b}?\n"
                               "Text and screenshots are removed for good.", parent=self.win):
            self.memory.delete_range(t.timestamp(), t.timestamp() + 3600)
            self.load_day(self.day, t.timestamp())

    def delete_day(self):
        if self.items and messagebox.askyesno("Murmur", f"Delete everything from {self.day:%d %b %Y}?\n"
                                              "Text and screenshots are removed for good.", parent=self.win):
            start = time.mktime(self.day.timetuple())
            self.memory.delete_range(start, start + 86400)
            self.load_day(self.day)
