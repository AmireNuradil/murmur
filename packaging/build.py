"""Build the folder the Murmur installer installs, then (if Inno Setup is installed) MurmurSetup.exe.

    .venv\\Scripts\\python packaging\\build.py            folder + self-test + Setup
    .venv\\Scripts\\python packaging\\build.py --no-setup  folder + self-test only

build/Murmur/
    python/          Murmur's own Python (python.org's signed pythonw.exe, the standard library, tkinter,
                     and the libraries from requirements.txt, minus NVIDIA's 1 GB of CUDA files, which
                     Murmur downloads only on PCs with an NVIDIA card)
    murmur/          the app
    installed.json   tells Murmur it is installed: data goes to %LOCALAPPDATA%\\Murmur
    murmur.ico, LICENSE

Nothing personal goes in: no data/, no models, no training files. The script refuses to build if it finds any.
"""
import compileall
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "build", "Murmur")
BASE = sys.base_prefix                                  # the python.org install the .venv was made from
VENV_SP = os.path.join(ROOT, ".venv", "Lib", "site-packages")

STDLIB_SKIP = {"test", "idlelib", "ensurepip", "lib2to3", "turtledemo", "site-packages", "__pycache__", "venv", "pydoc_data"}
SITE_SKIP = {"nvidia", "pip", "setuptools", "_distutils_hack", "distutils-precedence.pth", "pyflakes", "__pycache__",
             "pyinstaller", "PyInstaller", "pyinstaller_hooks_contrib", "altgraph", "pefile"}
APP_SKIP = {"__pycache__"}
PERSONAL = ("history.jsonl", "config.json", "USER.md", "real_exam.py", "personal_pairs.json", "api.json")


def ignore(skip):
    def f(folder, names):
        out = {n for n in names if n in skip or n.endswith((".pyc", ".pyo")) or n == "direct_url.json"}
        out |= {n for n in names if n.startswith("nvidia_") and n.endswith(".dist-info")}
        if any(n.split("-")[0].lower() in {s.lower() for s in skip} and n.endswith(".dist-info") for n in names):
            out |= {n for n in names if n.endswith(".dist-info") and n.split("-")[0].lower() in {s.lower() for s in skip}}
        return out
    return f


def version():
    ns = {}
    with open(os.path.join(ROOT, "murmur", "__init__.py"), encoding="utf-8") as f:
        exec(f.read(), ns)
    return ns["__version__"]


def build_folder():
    if os.path.exists(OUT):
        shutil.rmtree(OUT)
    py = os.path.join(OUT, "python")
    os.makedirs(py)
    for f in ("python.exe", "pythonw.exe", "python3.dll", "python312.dll", "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt"):
        shutil.copy2(os.path.join(BASE, f), py)
    shutil.copytree(os.path.join(BASE, "DLLs"), os.path.join(py, "DLLs"),
                    ignore=lambda d, names: {n for n in names if n.startswith("_test")})
    shutil.copytree(os.path.join(BASE, "Lib"), os.path.join(py, "Lib"), ignore=ignore(STDLIB_SKIP))
    shutil.copytree(os.path.join(BASE, "tcl"), os.path.join(py, "tcl"),
                    ignore=lambda d, names: {n for n in names if n in ("tix8.4.3", "demos")})
    shutil.copytree(VENV_SP, os.path.join(py, "Lib", "site-packages"), ignore=ignore(SITE_SKIP))
    # isolated: this Python sees only its own folders and the app, never the PC's own Python or PYTHONPATH
    with open(os.path.join(py, "python312._pth"), "w", encoding="utf-8") as f:
        f.write("Lib\nDLLs\n..\nimport site\n")
    shutil.copytree(os.path.join(ROOT, "murmur"), os.path.join(OUT, "murmur"), ignore=ignore(APP_SKIP))
    shutil.copy2(os.path.join(HERE, "murmur.ico"), OUT)
    shutil.copy2(os.path.join(ROOT, "LICENSE"), OUT)
    with open(os.path.join(OUT, "installed.json"), "w", encoding="utf-8") as f:
        json.dump({"version": version()}, f)
    for d, _, names in os.walk(OUT):
        leak = [n for n in names if n in PERSONAL]
        if leak:
            raise SystemExit(f"refusing to build: personal file {leak} in {d}")
    # faster first start; paths inside the compiled files are relative, not this PC's build folder
    compileall.compile_dir(OUT, quiet=1, workers=0, stripdir=OUT)
    privacy_scan()
    size = sum(os.path.getsize(os.path.join(d, n)) for d, _, ns in os.walk(OUT) for n in ns)
    print(f"build/Murmur: {size / 1e6:.0f} MB")


def privacy_scan():
    """Refuse to ship anything that contains this PC's home folder path or user name in a path."""
    home = os.path.expanduser("~")
    needles = {home.encode(), home.replace("\\", "/").encode(), home.replace("\\", "\\\\").encode(),
               home.encode("utf-16-le")}
    hits = []
    for d, _, names in os.walk(OUT):
        for n in names:
            with open(os.path.join(d, n), "rb") as f:
                blob = f.read()
            if any(x in blob for x in needles):
                hits.append(os.path.relpath(os.path.join(d, n), OUT))
    if hits:
        raise SystemExit(f"refusing to build: {len(hits)} files contain your home folder path, e.g. {hits[:5]}")
    print("privacy scan: no home folder paths")


def selftest():
    """Run the built Murmur's self-test with a throwaway data folder (no windows, no microphone)."""
    import tempfile
    data = tempfile.mkdtemp(prefix="murmur-selftest-")
    out = os.path.join(data, "selftest.json")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "VIRTUAL_ENV"))}
    env["MURMUR_DATA"] = data
    r = subprocess.run([os.path.join(OUT, "python", "python.exe"), "-m", "murmur.selftest", out], cwd=OUT, env=env,
                       timeout=180)
    res = json.load(open(out, encoding="utf-8")) if os.path.exists(out) else {"ok": False}
    shutil.rmtree(data, ignore_errors=True)
    print("self-test:", "passed" if r.returncode == 0 and res.get("ok") else "FAILED", json.dumps(res.get("checks"), default=str)[:600])
    if not res.get("ok"):
        raise SystemExit(res.get("error", "self-test failed"))


def iscc():
    for p in (shutil.which("iscc"), r"%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe", r"%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"):
        if p and os.path.exists(os.path.expandvars(p)):
            return os.path.expandvars(p)
    return None


def build_setup():
    exe = iscc()
    if not exe:
        print("Inno Setup isn't installed, so no MurmurSetup.exe (the folder is ready). Get it with:\n"
              "  winget install --id JRSoftware.InnoSetup -e --scope user")
        return
    subprocess.run([exe, f"/DAppVersion={version()}", os.path.join(HERE, "murmur.iss")], check=True)


if __name__ == "__main__":
    build_folder()
    selftest()
    privacy_scan()                                        # again: nothing the self-test wrote may leak either
    if "--no-setup" not in sys.argv:
        build_setup()
