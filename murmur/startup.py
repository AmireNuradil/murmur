"""Start-with-Windows shortcut (in the user's Startup folder)."""
import os
import subprocess

from .config import DATA, ROOT
from .launch import shortcut_target

LNK = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup\Murmur.lnk")


def make_shortcut(path, description="Murmur voice dictation"):
    target, args = shortcut_target()
    icon = os.path.join(DATA, "murmur.ico")
    ps = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:MURMUR_LNK);"
        "$s.TargetPath=$env:MURMUR_TARGET;$s.Arguments=$env:MURMUR_ARGS;"
        "$s.WorkingDirectory=$env:MURMUR_ROOT;$s.Description=$env:MURMUR_DESC;"
        "if(Test-Path $env:MURMUR_ICON){$s.IconLocation=$env:MURMUR_ICON};$s.Save()"
    )
    env = dict(os.environ, MURMUR_LNK=path, MURMUR_TARGET=target, MURMUR_ARGS=args,
               MURMUR_ROOT=ROOT, MURMUR_DESC=description, MURMUR_ICON=icon)
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                   env=env, creationflags=0x08000000, check=False)


def is_enabled():
    return os.path.exists(LNK)


def set_enabled(on):
    # launched as "pythonw -m murmur": security software such as Kaspersky blocks the mic for
    # Python started with a script path, but allows module launches. Rewritten each start so
    # it always points at this install.
    if on:
        make_shortcut(LNK)
    elif not on and is_enabled():
        os.remove(LNK)
