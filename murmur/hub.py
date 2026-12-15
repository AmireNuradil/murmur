"""The Hub window: stats, history, dictionary, snippets, styles, settings."""
import datetime
import difflib
import re
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from .config import STYLES
from . import startup, winapi
from .history import audio_path

PAD = 10


def _parse_pairs(text, sep):
    out = {}
    for line in text.splitlines():
        if sep in line:
            k, v = line.split(sep, 1)
            if k.strip():
                out[k.strip()] = v.strip().replace("\\n", "\n")
    return out


def _dump_pairs(d, sep):
    return "\n".join(f"{k} {sep} {str(v).replace(chr(10), chr(92) + 'n')}" for k, v in d.items())


class Hub:
    def __init__(self, ctl):
        self.ctl = ctl
        self.cfg = ctl.cfg
        self.win = None

    def show(self, tab=None):
        if self.win is not None and self.win.winfo_exists():
            self.win.deiconify()
            self.win.lift()
            self.win.focus_force()
            self._refresh_home()
            self._refresh_history()
        else:
            self._build()
        if tab == "memory":
            self.nb.select(self.mem_tab)
            self.mem_q.focus_set()

    # ------------------------------------------------------------------ build
    def _build(self):
        w = self.win = tk.Toplevel(self.ctl.root)
        w.title("Murmur — Hub")
        w.geometry("880x790")
        w.minsize(700, 480)
        try:
            w.iconphoto(True, self.ctl.tray_photo())
        except Exception:
            pass
        style = ttk.Style(w)
        try:
            style.theme_use("vista")
        except Exception:
            pass
        style.configure("Big.TLabel", font=("Segoe UI", 22, "bold"))
        style.configure("Cap.TLabel", font=("Segoe UI", 9), foreground="#666")
        style.configure("H.TLabel", font=("Segoe UI", 12, "bold"))

        nb = self.nb = ttk.Notebook(w)
        nb.pack(fill="both", expand=True, padx=PAD, pady=PAD)
        self._tab_home(nb)
        self._tab_history(nb)
        self._tab_dictionary(nb)
        self._tab_snippets(nb)
        self._tab_styles(nb)
        self._tab_memory(nb)
        self._tab_about(nb)
        self._tab_skills(nb)
        self._tab_settings(nb)

    # ------------------------------------------------------------------ home
    def _tab_home(self, nb):
        f = ttk.Frame(nb, padding=PAD * 2)
        nb.add(f, text="  Home  ")
        ttk.Label(f, text="Murmur", style="Big.TLabel").pack(anchor="w")
        ttk.Label(f, text="Unlimited, private voice dictation. Everything runs on this laptop.",
                  style="Cap.TLabel").pack(anchor="w", pady=(0, 8))
        from .config import edition
        ed = ttk.Frame(f)
        ed.pack(anchor="w", pady=(0, 14))
        ttk.Label(ed, text="Edition:").pack(side="left")
        self.ed_var = tk.StringVar(value=edition(self.cfg))

        def pick():
            want = self.ed_var.get()
            self.ed_var.set(edition(self.cfg))            # stays until the switch is confirmed
            self.ctl.set_edition(want)
        ttk.Radiobutton(ed, text="Light: dictation, Ask, text memory", value="light", variable=self.ed_var,
                        command=pick).pack(side="left", padx=(8, 0))
        ttk.Radiobutton(ed, text="Full: + screenshots & Timeline, reads every app, agent", value="full",
                        variable=self.ed_var, command=pick).pack(side="left", padx=(12, 0))
        self.stats_frame = ttk.Frame(f)
        self.stats_frame.pack(fill="x")
        self.status_lbl = ttk.Label(f, text="", justify="left")
        self.status_lbl.pack(anchor="w", pady=16)
        hk = (f"Hold  {self.cfg.get('hotkey_dictate')}  → talk, release to insert\n"
              f"Double-tap  {self.cfg.get('hotkey_dictate')}  → hands-free (press again to finish)\n"
              f"Hold  {self.cfg.get('hotkey_command')}  → Command Mode (select text first to edit it)\n"
              f"{self.cfg.get('hotkey_cancel')}  → cancel     ·     {self.cfg.get('hotkey_paste_last')}  → paste last\n"
              f"Mouse rear side button  → start / stop talking\n"
              f"Mouse front side button → Enter (while talking: finish & send)\n"
              f"Say “new line” / “new paragraph”, “scratch that”, or end with “press enter” to send.")
        ttk.Label(f, text="How to use", style="H.TLabel").pack(anchor="w", pady=(8, 4))
        ttk.Label(f, text=hk, justify="left", font=("Consolas", 10)).pack(anchor="w")
        ask = ("“Murmur, what was that link I saw this morning?”   → answer from your screen memory\n"
               "“Murmur, open YouTube / Telegram / that page from this morning”\n"
               "“Murmur, google …”   ·   “Murmur, reply that I'll be late”  → draft, press Insert\n"
               "“Murmur, remind me in 10 minutes to …”  ·  “Murmur, pause the music / next song / volume 30”\n"
               "“Murmur, find my physics homework”  ·  “Murmur, when I say study mode, open …”  → a skill\n"
               "“Murmur, remember that …” / “Murmur, forget …”   (also in Russian: “Мурмур, …”)")
        ttk.Label(f, text="Ask Murmur (start a dictation with “Murmur, …”)", style="H.TLabel").pack(anchor="w", pady=(12, 4))
        ttk.Label(f, text=ask, justify="left", font=("Segoe UI", 10)).pack(anchor="w")
        self._refresh_home()

    def _refresh_home(self):
        for c in self.stats_frame.winfo_children():
            c.destroy()
        st = self.ctl.history.stats()
        for i, (val, cap) in enumerate([(f"{st['words']:,}", "words dictated"),
                                        (st["sessions"], "dictations"),
                                        (st["wpm"], "words / minute"),
                                        (f"{st['saved_minutes']} min", "saved vs typing")]):
            box = ttk.Frame(self.stats_frame, padding=(0, 0, 36, 0))
            box.grid(row=0, column=i, sticky="w")
            ttk.Label(box, text=str(val), style="Big.TLabel").pack(anchor="w")
            ttk.Label(box, text=cap, style="Cap.TLabel").pack(anchor="w")
        llm = self.ctl.llm
        llm_state = ("on — " + self.cfg.get("llm_model")) if (self.cfg.get("llm_enabled") and llm.available(quick=True)) \
            else ("enabled, but Ollama is not reachable (basic cleanup used)" if self.cfg.get("llm_enabled") else "off")
        self.status_lbl.config(text=f"Speech model:  {self.ctl.stt.describe()}\nAI cleanup:  {llm_state}")

    # ------------------------------------------------------------------ history
    def _tab_history(self, nb):
        f = ttk.Frame(nb, padding=PAD)
        nb.add(f, text="  History  ")
        top = ttk.Frame(f)
        top.pack(fill="x")
        ttk.Label(top, text="Search:").pack(side="left")
        self.q = tk.StringVar()
        e = ttk.Entry(top, textvariable=self.q, width=40)
        e.pack(side="left", padx=6)
        self.q.trace_add("write", lambda *_: self._refresh_history())
        ttk.Button(top, text="Refresh", command=self._refresh_history).pack(side="right")

        pw = ttk.PanedWindow(f, orient="vertical")
        pw.pack(fill="both", expand=True, pady=PAD)
        cols = ("when", "app", "style", "audio", "text")
        tv = self.tv = ttk.Treeview(pw, columns=cols, show="headings", height=6)
        for c, wd in zip(cols, (110, 100, 70, 44, 500)):
            tv.heading(c, text="" if c == "audio" else c.title())
            tv.column(c, width=wd, stretch=(c == "text"), anchor="center" if c == "audio" else "w")
        tv.bind("<<TreeviewSelect>>", self._on_select)
        tv.bind("<Double-1>", lambda e: self._play())
        pw.add(tv, weight=3)

        detail = ttk.Frame(pw)
        pw.add(detail, weight=3)
        btns = ttk.Frame(detail)
        btns.pack(fill="x", side="bottom", pady=(4, 0))
        ttk.Button(btns, text="Copy", command=self._copy_sel).pack(side="left")
        ttk.Button(btns, text="Copy raw", command=lambda: self._copy_sel(raw=True)).pack(side="left", padx=6)
        ttk.Button(btns, text="Learn from my fix", command=self._learn).pack(side="left")
        ttk.Button(btns, text="Delete", command=self._delete_sel).pack(side="right")
        ttk.Button(btns, text="Clear all history", command=self._clear_all).pack(side="right", padx=6)
        head = ttk.Frame(detail)
        head.pack(fill="x")
        self.play_btn = ttk.Button(head, text="▶ Play", width=9, command=self._play, state="disabled")
        self.play_btn.pack(side="left")
        self.diff_lbl = ttk.Label(head, text="Select a dictation to review it", style="Cap.TLabel")
        self.diff_lbl.pack(side="left", padx=PAD)
        ttk.Label(detail, text="What you said → what was typed   (red = removed, green = added)",
                  style="Cap.TLabel").pack(anchor="w", pady=(6, 0))
        self.diff = tk.Text(detail, height=4, wrap="word", font=("Segoe UI", 10), relief="flat", bg="#fafafa")
        self.diff.tag_configure("del", foreground="#c62828", overstrike=True)
        self.diff.tag_configure("ins", foreground="#1b7f3b", background="#e6f4ea")
        self.diff.configure(state="disabled")
        self.diff.pack(fill="both", expand=True)
        ttk.Label(detail, text="Final text (edit and press “Learn from my fix” to teach Murmur):",
                  style="Cap.TLabel").pack(anchor="w", pady=(6, 0))
        self.detail = tk.Text(detail, height=3, wrap="word", font=("Segoe UI", 10))
        self.detail.pack(fill="both", expand=True)
        self.raw_lbl = ttk.Label(detail, text="", style="Cap.TLabel", wraplength=800, justify="left")
        self.raw_lbl.pack(anchor="w", pady=4)
        self._rows = {}
        self._refresh_history()

    def _refresh_history(self):
        if not hasattr(self, "tv"):
            return
        q = self.q.get().lower().strip()
        self.tv.delete(*self.tv.get_children())
        self._rows = {}
        items = self.ctl.history.all()
        for idx in range(len(items) - 1, -1, -1):
            e = items[idx]
            if q and q not in (e.get("text", "") + " " + e.get("raw", "")).lower():
                continue
            when = datetime.datetime.fromtimestamp(e.get("ts", 0)).strftime("%d %b %H:%M")
            iid = self.tv.insert("", "end", values=(when, e.get("app", ""),
                                                     e.get("style", e.get("mode", "")),
                                                     "▶" if audio_path(e.get("audio")) else "",
                                                     e.get("text", "").replace("\n", " ⏎ ")[:300]))
            self._rows[iid] = (idx, e)
            if len(self._rows) >= 1000:
                break

    def _selected(self):
        sel = self.tv.selection()
        return self._rows.get(sel[0]) if sel else None

    def _on_select(self, _=None):
        r = self._selected()
        if not r:
            return
        _, e = r
        self._stop()
        self.detail.delete("1.0", "end")
        self.detail.insert("1.0", e.get("text", ""))
        extra = f"{e.get('stt_seconds', '?')}s speech + {e.get('llm_seconds', 0)}s AI" if e.get("stt_seconds") else ""
        self.raw_lbl.config(text=extra)
        self.play_btn.config(state="normal" if audio_path(e.get("audio")) else "disabled", text="▶ Play")
        self._show_diff(e.get("raw", ""), e.get("text", ""), e)

    def _show_diff(self, said, typed, e):
        """Word-level changes from what Whisper heard to what was typed."""
        tok = lambda s: re.findall(r"\S+|\n", s)
        key = lambda w: re.sub(r"[^\w]", "", w.lower())
        a, b = tok(said), tok(typed)
        sm = difflib.SequenceMatcher(None, [key(x) for x in a], [key(x) for x in b], autojunk=False)
        d = self.diff
        d.configure(state="normal")
        d.delete("1.0", "end")
        removed = added = 0

        def put(words, tag=()):
            for w in words:
                d.insert("end", w if w == "\n" else w + " ", tag)
        for op, i1, i2, j1, j2 in sm.get_opcodes():
            if op == "equal":
                put(b[j1:j2])
            else:
                spoken = [w for w in a[i1:i2] if key(w)]
                if spoken:
                    put(spoken, "del")
                    removed += len(spoken)
                if j2 > j1:
                    put(b[j1:j2], "ins")
                    added += sum(1 for w in b[j1:j2] if key(w))
        d.configure(state="disabled")
        from .cleanup import kept_share, FILLERS_SHOWN
        fillers = sum(1 for w in a if key(w) in FILLERS_SHOWN) - sum(1 for w in b if key(w) in FILLERS_SHOWN)
        secs = f"{e.get('duration', 0):.0f}s · " if e.get("duration") else ""
        if not said.strip() or e.get("style") == "ask":
            self.diff_lbl.config(text=secs + ("Ask mode: the card showed an answer" if e.get("style") == "ask" else ""))
            return
        keep = kept_share(typed, said)
        self.diff_lbl.config(text=f"{secs}meaning kept {100 * keep:.0f}%"
                                  f"{' · ' + str(max(0, fillers)) + ' fillers removed' if fillers > 0 else ''} · "
                                  f"{removed} words removed · {added} added"
                                  + ("   ⚠ check this one" if keep < 0.6 else ""))

    def _play(self):
        import winsound
        r = self._selected()
        p = audio_path(r[1].get("audio")) if r else ""
        if not p:
            return
        if self.play_btn.cget("text").startswith("■"):
            self._stop()
            return
        winsound.PlaySound(p, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        self.play_btn.config(text="■ Stop")
        ms = int(1000 * (r[1].get("duration") or 1)) + 300
        self.win.after(ms, lambda: self.play_btn.winfo_exists() and self.play_btn.config(text="▶ Play"))

    def _stop(self):
        import winsound
        winsound.PlaySound(None, 0)
        if hasattr(self, "play_btn") and self.play_btn.winfo_exists():
            self.play_btn.config(text="▶ Play")

    def _copy_sel(self, raw=False):
        r = self._selected()
        if r:
            winapi.set_clipboard_text(r[1].get("raw" if raw else "text", ""), private=False)

    def _delete_sel(self):
        r = self._selected()
        if not r:
            return
        items = self.ctl.history.all()
        del items[r[0]]
        self.ctl.history.rewrite(items)
        self._refresh_history()

    def _clear_all(self):
        if messagebox.askyesno("Murmur", "Delete ALL history? This cannot be undone.", parent=self.win):
            self.ctl.history.rewrite([])
            self._refresh_history()
            self._refresh_home()

    def _learn(self):
        """Diff the original output vs your corrected version -> new dictionary words + replacements."""
        r = self._selected()
        if not r:
            return
        before = r[1].get("text", "")
        after = self.detail.get("1.0", "end").strip()
        a, b = re.findall(r"[\w'’.-]+", before), re.findall(r"[\w'’.-]+", after)
        learned = []
        reps = dict(self.cfg.get("replacements") or {})
        vocab = list(self.cfg.get("dictionary") or [])
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, [x.lower() for x in a],
                                                           [x.lower() for x in b]).get_opcodes():
            if tag == "replace" and (i2 - i1) <= 4 and (j2 - j1) <= 4:
                wrong, right = " ".join(a[i1:i2]).strip(".,"), " ".join(b[j1:j2]).strip(".,")
                if wrong and right and wrong.lower() != right.lower():
                    reps[wrong] = right
                    if right not in vocab:
                        vocab.append(right)
                    learned.append(f"{wrong} → {right}")
        if not learned and before.lower() == after.lower() and before != after:
            learned.append("(capitalisation only — nothing to learn)")
        self.cfg.update(replacements=reps, dictionary=vocab)
        items = self.ctl.history.all()
        items[r[0]]["text"] = after
        self.ctl.history.rewrite(items)
        self._load_dictionary()
        messagebox.showinfo("Murmur", "Learned:\n" + ("\n".join(learned) or "nothing new"), parent=self.win)

    # ------------------------------------------------------------------ dictionary
    def _tab_dictionary(self, nb):
        f = ttk.Frame(nb, padding=PAD)
        nb.add(f, text="  Dictionary  ")
        f.columnconfigure(0, weight=1)
        f.columnconfigure(1, weight=1)
        f.rowconfigure(1, weight=1)
        ttk.Label(f, text="Words & names (one per line) — names, jargon, brands.\nThese bias recognition AND the AI spelling.",
                  style="Cap.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(f, text="Auto-replace:  heard -> correct  (one per line)", style="Cap.TLabel").grid(
            row=0, column=1, sticky="w", padx=(PAD, 0))
        self.dict_txt = tk.Text(f, wrap="none", font=("Consolas", 10))
        self.dict_txt.grid(row=1, column=0, sticky="nsew")
        self.rep_txt = tk.Text(f, wrap="none", font=("Consolas", 10))
        self.rep_txt.grid(row=1, column=1, sticky="nsew", padx=(PAD, 0))
        ttk.Button(f, text="Save", command=self._save_dictionary).grid(row=2, column=1, sticky="e", pady=PAD)
        self.sugg = ttk.Frame(f)
        self.sugg.grid(row=2, column=0, sticky="w", pady=PAD)
        self._load_dictionary()
        self._suggest_words()

    def _suggest_words(self):
        """Learning with your OK: words you dictate often that aren't in the dictionary yet."""
        from .history import suggest_terms
        for c in self.sugg.winfo_children():
            c.destroy()
        try:
            words = suggest_terms(self.ctl.history.all(), self.cfg.get("dictionary"), self.cfg.get("replacements"),
                                  limit=6)
        except Exception:
            words = []
        hidden = set(self.cfg.get("dictionary_ignored") or [])
        words = [w for w in words if w not in hidden]
        if not words:
            return
        ttk.Label(self.sugg, text="You say these often. Add to the dictionary?", style="Cap.TLabel").pack(side="left")

        def add(w):
            cur = [x for x in self.dict_txt.get("1.0", "end").splitlines() if x.strip()]
            self.dict_txt.delete("1.0", "end")
            self.dict_txt.insert("1.0", "\n".join(cur + [w]))
            self._save_dictionary()
            self._suggest_words()

        def ignore(w):
            self.cfg.update(dictionary_ignored=list(hidden | {w}))
            self._suggest_words()
        for w in words:
            b = ttk.Button(self.sugg, text="+ " + w, command=lambda w=w: add(w))
            b.pack(side="left", padx=(6, 0))
            b.bind("<Button-3>", lambda e, w=w: ignore(w))         # right-click: never suggest this one

    def _load_dictionary(self):
        if not hasattr(self, "dict_txt"):
            return
        self.dict_txt.delete("1.0", "end")
        self.dict_txt.insert("1.0", "\n".join(self.cfg.get("dictionary") or []))
        self.rep_txt.delete("1.0", "end")
        self.rep_txt.insert("1.0", _dump_pairs(self.cfg.get("replacements") or {}, "->"))

    def _save_dictionary(self):
        words = [w.strip() for w in self.dict_txt.get("1.0", "end").splitlines() if w.strip()]
        self.cfg.update(dictionary=list(dict.fromkeys(words)),
                        replacements=_parse_pairs(self.rep_txt.get("1.0", "end"), "->"))
        self._toast("Dictionary saved")

    # ------------------------------------------------------------------ snippets
    def _tab_snippets(self, nb):
        f = ttk.Frame(nb, padding=PAD)
        nb.add(f, text="  Snippets  ")
        ttk.Label(f, text="Say the trigger phrase and it expands.   Format:  trigger => expansion   "
                          "(use \\n for a line break)", style="Cap.TLabel").pack(anchor="w")
        self.snip_txt = tk.Text(f, wrap="none", font=("Consolas", 10))
        self.snip_txt.pack(fill="both", expand=True, pady=PAD)
        self.snip_txt.insert("1.0", _dump_pairs(self.cfg.get("snippets") or {}, "=>"))
        ttk.Button(f, text="Save", command=self._save_snippets).pack(anchor="e")

    def _save_snippets(self):
        self.cfg.update(snippets=_parse_pairs(self.snip_txt.get("1.0", "end"), "=>"))
        self._toast("Snippets saved")

    # ------------------------------------------------------------------ styles
    def _tab_styles(self, nb):
        f = ttk.Frame(nb, padding=PAD)
        nb.add(f, text="  Styles  ")
        f.columnconfigure(0, weight=1)
        f.columnconfigure(1, weight=1)
        f.rowconfigure(2, weight=1)
        row = ttk.Frame(f)
        row.grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(row, text="Default style:").pack(side="left")
        self.def_style = tk.StringVar(value=self.cfg.get("default_style"))
        ttk.Combobox(row, textvariable=self.def_style, values=STYLES, state="readonly", width=12).pack(side="left", padx=6)
        ttk.Label(row, text="   neutral · formal · casual · code · prompt (for AI chats) · verbatim (no AI)", style="Cap.TLabel").pack(side="left")
        ttk.Label(f, text="By app:  program.exe = style", style="Cap.TLabel").grid(row=1, column=0, sticky="w", pady=(PAD, 0))
        ttk.Label(f, text="By window title (browser tabs):  keyword = style", style="Cap.TLabel").grid(
            row=1, column=1, sticky="w", padx=(PAD, 0), pady=(PAD, 0))
        self.app_txt = tk.Text(f, wrap="none", font=("Consolas", 10))
        self.app_txt.grid(row=2, column=0, sticky="nsew")
        self.app_txt.insert("1.0", _dump_pairs(self.cfg.get("app_styles") or {}, "="))
        self.title_txt = tk.Text(f, wrap="none", font=("Consolas", 10))
        self.title_txt.grid(row=2, column=1, sticky="nsew", padx=(PAD, 0))
        self.title_txt.insert("1.0", _dump_pairs(self.cfg.get("title_styles") or {}, "="))
        bottom = ttk.Frame(f)
        bottom.grid(row=3, column=0, columnspan=2, sticky="ew", pady=PAD)
        self.cur_app = ttk.Label(bottom, text="", style="Cap.TLabel")
        self.cur_app.pack(side="left")
        ttk.Button(bottom, text="Save", command=self._save_styles).pack(side="right")
        last = self.ctl.last_ctx or {}
        if last.get("app"):
            self.cur_app.config(text=f"Last app you dictated into: {last['app']}")

    def _save_styles(self):
        apps = {k.lower(): v.lower() for k, v in _parse_pairs(self.app_txt.get("1.0", "end"), "=").items()}
        titles = {k.lower(): v.lower() for k, v in _parse_pairs(self.title_txt.get("1.0", "end"), "=").items()}
        bad = [v for v in list(apps.values()) + list(titles.values()) if v not in STYLES]
        if bad:
            messagebox.showerror("Murmur", f"Unknown style(s): {', '.join(set(bad))}\nUse: {', '.join(STYLES)}", parent=self.win)
            return
        self.cfg.update(default_style=self.def_style.get(), app_styles=apps, title_styles=titles)
        self._toast("Styles saved")

    # ------------------------------------------------------------------ settings
    # ------------------------------------------------------------------ memory
    def _tab_memory(self, nb):
        mem = self.ctl.memory
        f = self.mem_tab = ttk.Frame(nb, padding=PAD)
        nb.add(f, text="  Memory  ")
        top = ttk.Frame(f)
        top.pack(fill="x")
        self.mem_on = tk.BooleanVar(value=bool(self.cfg.get("screen_memory")))

        def toggle():
            self.cfg.update(screen_memory=bool(self.mem_on.get()))
            self._mem_status()
        ttk.Checkbutton(top, text="Remember the text I see on screen", variable=self.mem_on,
                        command=toggle).pack(side="left")
        ttk.Button(top, text="Delete everything", command=self._mem_forget).pack(side="right")
        ttk.Button(top, text="Open Timeline", command=lambda: self.ctl.show_timeline()).pack(side="right", padx=4)
        ttk.Button(top, text="Pause 1 hour", command=lambda: (mem.pause(60), self._mem_status())).pack(side="right", padx=4)
        self.ocr_on = tk.BooleanVar(value=bool(self.cfg.get("read_hidden_text")))
        ttk.Checkbutton(f, text="Read apps that hide their text (Claude, WhatsApp) with Windows OCR",
                        variable=self.ocr_on, command=lambda: self.cfg.update(read_hidden_text=bool(self.ocr_on.get()))
                        ).pack(anchor="w", pady=(4, 0))
        self.shots_on = tk.BooleanVar(value=bool(self.cfg.get("memory_screenshots")))
        ttk.Checkbutton(f, text="Full: keep screenshots when the screen changes, for the Timeline "
                                f"({self.cfg.get('frames_days', 7)} days / {self.cfg.get('frames_max_gb', 5)} GB)",
                        variable=self.shots_on, command=lambda: self.cfg.update(memory_screenshots=bool(self.shots_on.get()))
                        ).pack(anchor="w", pady=(2, 0))
        self.audio_on = tk.BooleanVar(value=bool(self.cfg.get("audio_memory")))
        ttk.Checkbutton(f, text="Remember what is SAID in videos, lessons and calls playing on this PC (text only)",
                        variable=self.audio_on, command=lambda: self.cfg.update(audio_memory=bool(self.audio_on.get()))
                        ).pack(anchor="w", pady=(2, 0))
        ttk.Label(f, text="Stays on this PC, encrypted for your Windows account · never password fields, private/incognito "
                          "windows, sign-in pages or password managers · nothing while you're away · text deleted after "
                          + str(self.cfg.get("memory_days", 14)) + " days. OCR screenshots are deleted at once; full-screen "
                          "games are skipped. Audio memory never uses your microphone and never keeps audio; others in a "
                          "call are included, so tell them and follow your school's rules.",
                  style="Cap.TLabel", wraplength=800).pack(anchor="w", pady=(4, 0))
        self.mem_stat = ttk.Label(f, style="Cap.TLabel")
        self.mem_stat.pack(anchor="w", pady=(2, PAD))
        row = ttk.Frame(f)
        row.pack(fill="x")
        self.mem_q = ttk.Entry(row)
        self.mem_q.pack(side="left", fill="x", expand=True)
        self.mem_q.bind("<Return>", lambda e: self._mem_search())
        ttk.Button(row, text="Search", command=self._mem_search).pack(side="left", padx=(4, 0))
        box = ttk.Frame(f)
        box.pack(fill="both", expand=True, pady=(PAD, 0))
        self.mem_out = tk.Text(box, wrap="word", font=("Segoe UI", 10), relief="flat", bg="#fafafa")
        sb = ttk.Scrollbar(box, command=self.mem_out.yview)
        self.mem_out.configure(yscrollcommand=sb.set, state="disabled")
        sb.pack(side="right", fill="y")
        self.mem_out.pack(side="left", fill="both", expand=True)
        self.mem_out.tag_configure("head", font=("Segoe UI", 9), foreground="#666")
        self.mem_out.tag_configure("hit", background="#fff3a0")
        self._mem_status()

    # ------------------------------------------------------------------ about me
    def _tab_skills(self, nb):
        from . import skills as S
        f = ttk.Frame(nb, padding=PAD)
        nb.add(f, text="  Skills  ")
        ttk.Label(f, text="Your voice shortcuts. Teach one: “Murmur, when I say study mode, open Notion and YouTube and set a "
                          "timer for 25 minutes” → press Save on the card. Run it: “Murmur, study mode”. Steps can open "
                          "sites, apps and folders, search, set timers, and control music and volume.",
                  style="Cap.TLabel", wraplength=820).pack(anchor="w")
        cols = ("steps",)
        self.skill_tree = ttk.Treeview(f, columns=cols, show="tree headings", height=14)
        self.skill_tree.heading("#0", text="Say “Murmur, …”")
        self.skill_tree.heading("steps", text="What it does")
        self.skill_tree.column("#0", width=200, stretch=False)
        self.skill_tree.column("steps", width=600)
        btns = ttk.Frame(f)
        btns.pack(side="bottom", fill="x", pady=(PAD, 0))
        self.skill_tree.pack(fill="both", expand=True, pady=PAD)
        store = S.Skills(getattr(self.ctl, "reminders", None))

        def refresh():
            self.skill_tree.delete(*self.skill_tree.get_children())
            for s in store.load():
                self.skill_tree.insert("", "end", iid=s["name"], text=s["name"],
                                       values=(" → ".join(S.describe(x) for x in s["steps"]),))

        def chosen():
            sel = self.skill_tree.selection()
            return next((s for s in store.load() if s["name"] == sel[0]), None) if sel else None

        def run():
            s = chosen()
            if s:
                threading.Thread(target=store.run, args=(s,), daemon=True).start()

        def delete():
            s = chosen()
            if s and messagebox.askyesno("Murmur", f"Delete the skill “{s['name']}”?", parent=self.win):
                store.delete(s["name"])
                refresh()
        ttk.Button(btns, text="Delete", command=delete).pack(side="right")
        ttk.Button(btns, text="Run", command=run).pack(side="right", padx=(0, PAD))
        ttk.Button(btns, text="Refresh", command=refresh).pack(side="left")
        refresh()

    def _tab_about(self, nb):
        from . import ask
        f = ttk.Frame(nb, padding=PAD)
        nb.add(f, text="  About me  ")
        ttk.Label(f, text="Things Ask mode knows about you, one per line. Add by voice: “Murmur, remember that …” · "
                          "remove: “Murmur, forget …” or delete the line here. Only you add notes; they stay on this PC.",
                  style="Cap.TLabel", wraplength=800).pack(anchor="w")
        self.about_txt = tk.Text(f, wrap="word", font=("Segoe UI", 10), height=16, undo=True)
        self.about_txt.pack(fill="both", expand=True, pady=PAD)
        self.about_txt.insert("1.0", "\n".join(ask.read_notes()))

        def save():
            notes = [l.strip().lstrip("-• ").strip() for l in self.about_txt.get("1.0", "end").splitlines()]
            ask.write_notes([n for n in notes if n])
            self._toast("Saved")
        ttk.Button(f, text="Save", command=save).pack(anchor="e")

    def _mem_status(self):
        mem = self.ctl.memory
        try:
            st = mem.stats()
        except Exception as e:
            st = {"entries": 0, "mb": 0, "since": None}
        state = "on" if self.cfg.get("screen_memory") else "off"
        if self.cfg.get("screen_memory") and mem.paused_until > datetime.datetime.now().timestamp():
            state = "paused until " + datetime.datetime.fromtimestamp(mem.paused_until).strftime("%H:%M")
        since = datetime.datetime.fromtimestamp(st["since"]).strftime("%d %b %H:%M") if st.get("since") else "—"
        self.mem_stat.configure(text=f"Memory is {state} · {st['entries']} {'entry' if st['entries'] == 1 else 'entries'} since {since} · {st['mb']} MB")

    def _mem_search(self):
        q = self.mem_q.get().strip()
        out = self.mem_out
        out.configure(state="normal")
        out.delete("1.0", "end")
        hits = self.ctl.memory.search(q) if q else []
        if q and not hits:
            out.insert("end", "Nothing found." + ("" if self.cfg.get("screen_memory") else
                                                  "  (Memory is off — tick the box above to start remembering.)"))
        for h in hits:
            when = datetime.datetime.fromtimestamp(h["ts"]).strftime("%a %d %b %H:%M")
            out.insert("end", f"{when} · {h['app']} · {h['title'][:90]}\n", "head")
            for i, part in enumerate(re.split(r"\[|\]", h["snippet"])):
                out.insert("end", part, "hit" if i % 2 else ())
            out.insert("end", "\n\n")
        out.configure(state="disabled")
        self._mem_status()

    def _mem_forget(self):
        if messagebox.askyesno("Murmur", "Delete everything Murmur remembered from your screen?\n"
                                         "This cannot be undone.", parent=self.win):
            self.ctl.memory.forget_all()
            self._mem_status()
            self._toast("Screen memory deleted")

    def _tab_settings(self, nb):
        outer = ttk.Frame(nb, padding=PAD)
        nb.add(outer, text="  Settings  ")
        # scrollable area (the settings list is taller than the window); Save stays visible below
        ttk.Button(outer, text="Save settings", command=self._save_settings).pack(side="bottom", anchor="e", pady=(PAD, 0))
        canvas = tk.Canvas(outer, highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        f = ttk.Frame(canvas)
        canvas.create_window((0, 0), window=f, anchor="nw")
        f.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Enter>", lambda e: canvas.bind_all(
            "<MouseWheel>", lambda ev: canvas.yview_scroll(int(-ev.delta / 120), "units")))
        canvas.bind("<Leave>", lambda e: canvas.unbind_all("<MouseWheel>"))
        self.vars = {}
        r = 0

        def section(title):
            nonlocal r
            ttk.Label(f, text=title, style="H.TLabel").grid(row=r, column=0, columnspan=3, sticky="w", pady=(PAD, 2))
            r += 1

        def entry(key, label, width=28, values=None, hint=""):
            nonlocal r
            ttk.Label(f, text=label).grid(row=r, column=0, sticky="w", padx=(0, PAD))
            v = tk.StringVar(value="" if self.cfg.get(key) is None else str(self.cfg.get(key)))
            if values is not None:
                wdg = ttk.Combobox(f, textvariable=v, values=values, width=width)
            else:
                wdg = ttk.Entry(f, textvariable=v, width=width)
            wdg.grid(row=r, column=1, sticky="w", pady=2)
            if hint:
                ttk.Label(f, text=hint, style="Cap.TLabel").grid(row=r, column=2, sticky="w", padx=PAD)
            self.vars[key] = v
            r += 1

        def check(key, label):
            nonlocal r
            v = tk.BooleanVar(value=bool(self.cfg.get(key)))
            ttk.Checkbutton(f, text=label, variable=v).grid(row=r, column=0, columnspan=3, sticky="w", pady=1)
            self.vars[key] = v
            r += 1

        section("Hotkeys")
        entry("hotkey_dictate", "Dictate (hold / double-tap)", hint="e.g. ctrl+windows, rctrl, f9, ctrl+space")
        entry("hotkey_command", "Command Mode (hold)")
        entry("hotkey_paste_last", "Paste last transcript")
        section("Mouse side buttons")
        check("mouse_buttons", "Use the mouse side buttons (they stop doing Back/Forward while Murmur runs)")
        entry("mouse_dictate_button", "Start / stop talking", values=["x1", "x2"], width=8,
              hint="x1 = rear button (near your palm), x2 = front button")
        entry("mouse_enter_button", "Enter / finish & send", values=["x1", "x2"], width=8)
        section("Speech")
        entry("whisper_model", "GPU model", values=["large-v3-turbo", "large-v3", "distil-large-v3", "medium", "small"],
              hint="turbo = best speed/accuracy")
        entry("whisper_model_cpu", "CPU fallback model", values=["small", "base", "medium", "distil-large-v3"])
        entry("device", "Device", values=["auto", "cuda", "cpu"])
        entry("language", "Language", hint="auto, or en / ru / de / …")
        self.langs_var = tk.StringVar(value=", ".join(self.cfg.get("languages") or []))
        ttk.Label(f, text="Only detect these").grid(row=r, column=0, sticky="w")
        ttk.Entry(f, textvariable=self.langs_var, width=28).grid(row=r, column=1, sticky="w", pady=2)
        ttk.Label(f, text="e.g. en, ru  (helps short clips)", style="Cap.TLabel").grid(row=r, column=2, sticky="w", padx=PAD)
        r += 1
        mics = [f"{i}: {n}" for i, n in self.ctl.microphones()]
        cur = self.cfg.get("microphone")
        mic_val = next((m for m in mics if m.startswith(f"{cur}:")), "default") if cur is not None else "default"
        self.mic_var = tk.StringVar(value=mic_val)
        ttk.Label(f, text="Microphone").grid(row=r, column=0, sticky="w")
        ttk.Combobox(f, textvariable=self.mic_var, values=["default"] + mics, width=42, state="readonly").grid(
            row=r, column=1, columnspan=2, sticky="w", pady=2)
        r += 1
        section("AI cleanup (Ollama, local)")
        check("llm_enabled", "Polish text with the local AI (fillers, self-corrections, lists, punctuation)")
        entry("polish", "Editing", values=["smart", "light"], width=10,
              hint="smart = understands what you mean and writes it clearly · light = minimal edits")
        entry("llm_model", "Ollama model", hint="murmur-editor-v3-15b (trained for Murmur, fast) · murmur-editor-s05v4-soup-taught (lightest)")
        section("Mode")
        entry("dictation_mode", "Mode", values=["prompt", "everyday"], width=10,
              hint="prompt = speech becomes a clear AI prompt · everyday = normal dictation")
        entry("hotkey_mode_toggle", "Switch mode hotkey", width=14, hint="also: right-click the indicator, or the tray menu")
        section("Behaviour")
        entry("insert_method", "Insert text by", values=["paste", "type"], hint="use 'type' if an app blocks paste")
        check("remove_fillers", "Remove um / uh (basic mode)")
        check("spoken_newlines", "Say “new line” / “new paragraph” for line breaks")
        check("add_trailing_space", "Add a space after each dictation")
        check("restore_clipboard", "Restore my clipboard after pasting")
        check("sounds", "Sounds")
        entry("indicator_position", "Speaking indicator position", width=14,
              values=["bottom", "top", "left", "right", "bottom-left", "bottom-right", "top-left", "top-right"])
        check("show_idle_pill", "Show a tiny idle marker when not recording (click it: last dictation · right-click: move it)")
        check("popup_when_no_textbox", "If no text box is selected, show the text with Copy / Insert instead")
        check("ask_mode", "Ask mode: start with “Murmur, …” to ask, open apps/sites/pages, search, or write a reply instead of typing")
        check("agent_tools", "Agent (Full): for requests Murmur doesn't know, your local model chains its safe tools "
                             "(open, search, timers, music, files, screen memory). Never deletes, sends or types by itself")
        check("context_from_window", "Use the text of the window you dictate into to spell names and terms right (nothing is stored or sent)")
        entry("mic_keep_warm_seconds", "Keep the mic ready after talking", width=8,
              hint="seconds · the next press starts instantly · -1 = always ready, 0 = off")
        check("keep_history", "Keep history")
        self.startup_var = tk.BooleanVar(value=startup.is_enabled())
        ttk.Checkbutton(f, text="Start Murmur when Windows starts", variable=self.startup_var).grid(
            row=r, column=0, columnspan=3, sticky="w", pady=1)
        r += 1

    def _save_settings(self):
        new = {}
        for k, v in self.vars.items():
            new[k] = v.get().strip() if isinstance(v, tk.StringVar) else bool(v.get())
        for k in ("hotkey_dictate", "hotkey_command", "hotkey_paste_last"):
            try:
                winapi.parse_hotkey(new[k])
            except ValueError as e:
                messagebox.showerror("Murmur", str(e), parent=self.win)
                return
        new["languages"] = [x.strip() for x in self.langs_var.get().split(",") if x.strip()]
        mic = self.mic_var.get()
        new["microphone"] = None if mic == "default" else int(mic.split(":", 1)[0])
        reload_model = any(new[k] != self.cfg.get(k) for k in ("whisper_model", "whisper_model_cpu", "device"))
        new["start_with_windows"] = bool(self.startup_var.get())
        self.cfg.update(**new)
        startup.set_enabled(new["start_with_windows"])
        self.ctl.settings_changed(reload_model=reload_model)
        self._toast("Settings saved" + (" — reloading speech model…" if reload_model else ""))

    def _toast(self, msg):
        self.ctl.overlay.flash(msg)
