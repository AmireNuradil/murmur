"""How Murmur starts its own parts (the app window, the mouse helper, Murmur itself) as separate processes:
`pythonw -m murmur.<part>`, from source and installed alike (the installed Murmur carries its own Python).
Module launches, not script paths: some security software blocks the microphone for Python started with a
script path but allows module launches. Python's own signed pythonw.exe also isn't flagged by antivirus the
way bundled one-file executables are."""
import os
import sys

from .config import ROOT


def _pythonw():
    exe = sys.executable
    if exe.lower().endswith("python.exe"):
        w = exe[:-10] + "pythonw.exe"
        if os.path.exists(w):
            return w
    return exe


def command(part="", *args):
    """`part` is "" for Murmur itself, or "ui" / "mouse"."""
    return [_pythonw(), "-m", "murmur" + ("." + part if part else "")] + [str(a) for a in args]


def shortcut_target():
    """(program, arguments) for Start menu and Startup shortcuts."""
    cmd = command()
    return cmd[0], " ".join(cmd[1:])


CWD = ROOT
