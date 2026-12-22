"""Save points: a copy of your project before an AI changes it, and one button to go back.

    s = SavePoints()
    p = s.create(folder, "before the new menu")
    s.compare(folder, p["id"])        # {"changed": [...], "deleted": [...], "new": [...]}
    s.restore(folder, p["id"])        # everything as it was; what is there now is saved first, so undo can be undone

How it works: every file's content is stored once (data/savepoints/<project>/files, by its SHA-256, compressed),
a save point is only a list of names. A second save point of an unchanged project costs almost nothing.
Everything stays on this PC, in a folder encrypted for your Windows account.

Rules that keep it safe:
- Links and junctions are never followed: nothing outside the project is ever read, written or deleted.
- Going back never loses anything: the present state is saved first, and a file is only removed if its content
  is really in that save point.
- Libraries and caches that tools make again (node_modules, .venv...) and files over 50 MB are left alone.
"""
import hashlib
import json
import logging
import os
import re
import stat
import threading
import time
import zlib

from .config import DATA

log = logging.getLogger("murmur.savepoints")

ROOT = os.path.join(DATA, "savepoints")
SKIP = {"node_modules", ".git", ".hg", ".svn", ".venv", "venv", "__pycache__", ".next", ".nuxt", ".svelte-kit", ".turbo", ".cache",
        ".parcel-cache", ".pytest_cache", ".mypy_cache", ".gradle", ".idea", ".vs"}
MAX_FILE = 50 * 1024 * 1024
MAX_FILES = 20000
MAX_TOTAL = 2 * 1024 ** 3


class Refused(Exception):
    """Shown to the person as it is."""


def _is_link(entry):
    return entry.is_symlink() or (entry.is_dir(follow_symlinks=False) and os.path.isjunction(entry.path))


def scan(folder):
    """{relative name: (size, mtime_ns)} of the project's own files, and the names of files that are too big."""
    files, big, total, todo = {}, [], 0, [folder]
    while todo:
        d = todo.pop()
        try:
            entries = list(os.scandir(d))
        except OSError:
            if d == folder:
                raise Refused("I can't read this folder.")
            continue
        for e in entries:
            if _is_link(e):
                continue
            if e.is_dir(follow_symlinks=False):
                if e.name.lower() not in SKIP:
                    todo.append(e.path)
                continue
            if not e.is_file(follow_symlinks=False):
                continue
            st = e.stat(follow_symlinks=False)
            rel = os.path.relpath(e.path, folder).replace("\\", "/")
            if st.st_size > MAX_FILE:
                big.append(rel)
                continue
            files[rel] = (st.st_size, st.st_mtime_ns)
            total += st.st_size
            if len(files) > MAX_FILES or total > MAX_TOTAL:
                raise Refused("This folder is too big for save points. Pick the project's own folder, not one that holds many projects.")
    return files, big


def check_folder(folder):
    """The real path of a project folder, or Refused for places that aren't one project."""
    if not folder or not os.path.isdir(folder):
        raise Refused("That folder doesn't exist.")
    p = os.path.realpath(folder)
    norm = lambda x: os.path.normcase(os.path.realpath(os.path.expandvars(x))).rstrip("\\")
    me = norm(p)
    whole = {norm(x) for x in (r"%USERPROFILE%", r"%USERPROFILE%\Desktop", r"%USERPROFILE%\Documents", r"%USERPROFILE%\Downloads",
                               r"%APPDATA%", r"%LOCALAPPDATA%")}
    if os.path.dirname(p) == p or me in whole:
        raise Refused("That's a whole drive or a personal folder, not one project. Pick the project's own folder.")
    for system in (r"%SystemRoot%", r"%ProgramFiles%", r"%ProgramFiles(x86)%", DATA):
        s = norm(system)
        if me == s or me.startswith(s + "\\"):
            raise Refused("Save points are only for your own projects, not for system folders.")
    return p


class SavePoints:
    def __init__(self, root=None):
        self.root = root or ROOT
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ where things are
    def _dir(self, folder):
        key = hashlib.sha256(os.path.normcase(folder).encode("utf-8")).hexdigest()[:16]
        return os.path.join(self.root, key)

    def _object(self, d, sha):
        return os.path.join(d, "files", sha[:2], sha)

    def _points(self, d):
        try:
            names = sorted(n for n in os.listdir(os.path.join(d, "points")) if n.endswith(".json"))
        except OSError:
            return []
        return names

    def _load(self, d, pid):
        if not re.fullmatch(r"[0-9-]+", str(pid)):
            raise Refused("There is no such save point.")
        try:
            with open(os.path.join(d, "points", pid + ".json"), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            raise Refused("There is no such save point.")

    # ------------------------------------------------------------------ save
    def create(self, folder, label="", auto=False):
        """Save the project as it is now. With auto=True: None if nothing changed since the last save point."""
        folder = check_folder(folder)
        with self._lock:
            d = self._dir(folder)
            os.makedirs(os.path.join(d, "points"), exist_ok=True)
            os.makedirs(os.path.join(d, "files"), exist_ok=True)
            from .history import protect
            protect(self.root)
            protect(d)
            protect(os.path.join(d, "files"))
            protect(os.path.join(d, "points"))
            names = self._points(d)
            last = self._load(d, names[-1][:-5])["files"] if names else {}
            found, big = scan(folder)
            files, missed = {}, []
            for rel, (size, mtime) in found.items():
                old = last.get(rel)
                if old and old[1] == size and old[2] == mtime and os.path.exists(self._object(d, old[0])):
                    files[rel] = old                            # not touched since the last save point
                    continue
                sha = self._store(d, os.path.join(folder, rel))
                if sha:
                    files[rel] = [sha, size, mtime]
                else:
                    missed.append(rel)
            same = {r: f[0] for r, f in files.items()} == {r: f[0] for r, f in last.items()}
            if auto and names and same:
                return None
            now = time.time()
            pid = time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + f"-{int(now * 1000) % 1000:03d}"
            while os.path.exists(os.path.join(d, "points", pid + ".json")):
                pid += "0"
            p = {"id": pid, "ts": now, "label": label[:200], "auto": bool(auto), "folder": folder, "files": files, "missed": missed, "big": big}
            tmp = os.path.join(d, "points", pid + ".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(p, f, ensure_ascii=False)
            os.replace(tmp, os.path.join(d, "points", pid + ".json"))
            log.info("save point: %d files%s", len(files), " (auto)" if auto else "")
            return self._short(p)

    def _store(self, d, path):
        """Keep a file's content. Its SHA-256, or None if it can't be read right now."""
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            return None
        sha = hashlib.sha256(data).hexdigest()
        o = self._object(d, sha)
        if not os.path.exists(o):
            os.makedirs(os.path.dirname(o), exist_ok=True)
            tmp = f"{o}.{threading.get_ident()}.tmp"
            with open(tmp, "wb") as f:
                f.write(zlib.compress(data, 1))
            os.replace(tmp, o)
        return sha

    def _content(self, d, sha):
        with open(self._object(d, sha), "rb") as f:
            data = zlib.decompress(f.read())
        if hashlib.sha256(data).hexdigest() != sha:
            raise OSError("the saved copy is damaged")
        return data

    # ------------------------------------------------------------------ look
    def _short(self, p):
        return {k: p[k] for k in ("id", "ts", "label", "auto", "folder")} | {"count": len(p["files"]), "missed": p["missed"], "big": p["big"]}

    def list(self, folder):
        """This project's save points, newest first."""
        d = self._dir(check_folder(folder))
        with self._lock:
            return [self._short(self._load(d, n[:-5])) for n in reversed(self._points(d))]

    def projects(self):
        """Folders that have save points, the most recently saved first."""
        out = []
        for key in os.listdir(self.root) if os.path.isdir(self.root) else []:
            d = os.path.join(self.root, key)
            names = self._points(d)
            if names:
                try:
                    p = self._load(d, names[-1][:-5])
                except Refused:
                    continue
                out.append({"folder": p["folder"], "name": os.path.basename(p["folder"]), "last": p["ts"], "points": len(names),
                            "exists": os.path.isdir(p["folder"])})
        return sorted(out, key=lambda x: -x["last"])

    def compare(self, folder, pid):
        """What is different now, compared with a save point."""
        folder = check_folder(folder)
        d = self._dir(folder)
        with self._lock:
            old = self._load(d, pid)["files"]
            now, big = scan(folder)
            changed = []
            for rel, f in old.items():
                if rel in now and (now[rel][0], now[rel][1]) != (f[1], f[2]):
                    if now[rel][0] != f[1] or self._hash(os.path.join(folder, rel)) != f[0]:
                        changed.append(rel)
            return {"changed": sorted(changed), "deleted": sorted(r for r in old if r not in now and r not in big),
                    "new": sorted(r for r in now if r not in old)}

    @staticmethod
    def _hash(path):
        try:
            with open(path, "rb") as f:
                return hashlib.sha256(f.read()).hexdigest()
        except OSError:
            return ""

    # ------------------------------------------------------------------ go back
    def restore(self, folder, pid):
        """Make the project what it was. The present state becomes a save point first ("before going back")."""
        folder = check_folder(folder)
        d = self._dir(folder)
        with self._lock:
            goal = self._load(d, pid)["files"]
            for rel in goal:                                   # never leave the project, whatever the list says
                full = os.path.normpath(os.path.join(folder, rel))
                if not os.path.normcase(full).startswith(os.path.normcase(folder.rstrip("\\") + "\\")):
                    raise Refused("This save point is damaged.")
            for rel, f in goal.items():
                if not os.path.exists(self._object(d, f[0])):
                    raise Refused("A saved copy is missing, so I changed nothing.")
            safety = self.create(folder, "Before going back")
            kept = self._load(d, safety["id"])["files"]
            diff = self.compare(folder, pid)
            done, failed = {"restored": [], "removed": []}, []
            for rel in diff["changed"] + diff["deleted"]:
                try:
                    if rel in diff["changed"] and rel not in kept:
                        raise OSError("couldn't save the present version first")
                    self._write(d, folder, rel, goal[rel])
                    done["restored"].append(rel)
                except OSError as e:
                    failed.append({"file": rel, "why": str(e)})
            for rel in diff["new"]:
                path = os.path.join(folder, rel)
                try:
                    if rel not in kept or self._hash(path) != kept[rel][0]:
                        raise OSError("not saved, so I left it")
                    self._writable(path)
                    os.remove(path)
                    done["removed"].append(rel)
                except OSError as e:
                    failed.append({"file": rel, "why": str(e)})
            log.info("went back to a save point: %d restored, %d removed, %d failed", len(done["restored"]), len(done["removed"]), len(failed))
            return done | {"failed": failed, "undo": safety["id"]}

    def _write(self, d, folder, rel, f):
        path = os.path.join(folder, rel)
        parent = os.path.dirname(path)
        at = parent
        while len(at) > len(folder):                           # a folder that became a link points out of the project
            if os.path.islink(at) or os.path.isjunction(at):
                raise OSError("its folder is a link now, so I left it")
            at = os.path.dirname(at)
        data = self._content(d, f[0])
        os.makedirs(parent, exist_ok=True)
        if os.path.exists(path):
            self._writable(path)
        tmp = path + ".murmur-tmp"
        try:
            with open(tmp, "wb") as out:
                out.write(data)
            os.utime(tmp, ns=(f[2], f[2]))
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)

    @staticmethod
    def _writable(path):
        if not os.access(path, os.W_OK):
            os.chmod(path, stat.S_IWRITE)

    # ------------------------------------------------------------------ tidy up
    def prune(self, auto_days=7, keep=200):
        """Automatic save points go after a week (one stays); yours stay, up to `keep` per project. Then unused copies go."""
        n = 0
        with self._lock:
            for key in os.listdir(self.root) if os.path.isdir(self.root) else []:
                d = os.path.join(self.root, key)
                names = self._points(d)
                old, limit = [], time.time() - auto_days * 86400
                for i, name in enumerate(names[:-1]):          # the newest always stays
                    try:
                        p = self._load(d, name[:-5])
                    except Refused:
                        continue
                    if (p["auto"] and p["ts"] < limit) or i < len(names) - keep:
                        old.append(name)
                for name in old:
                    os.remove(os.path.join(d, "points", name))
                    n += 1
                if old:
                    self._drop_unused(d)
        return n

    def _drop_unused(self, d):
        try:
            used = {f[0] for n in self._points(d) for f in self._load(d, n[:-5])["files"].values()}
        except Refused:
            return                                             # a list I can't read: keep every copy
        for a, _, names in os.walk(os.path.join(d, "files")):
            for name in names:
                if name not in used:
                    os.remove(os.path.join(a, name))

    def delete_project(self, folder):
        """Forget a project's save points. The project itself isn't touched."""
        import shutil
        with self._lock:
            d = self._dir(os.path.realpath(folder))
            if os.path.isdir(d):
                shutil.rmtree(d)
                return True
        return False
