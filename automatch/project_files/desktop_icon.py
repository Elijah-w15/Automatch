"""The Automatch icon on your desktop. A click opens a terminal and starts automatch
there: the Discord bot if you set one up, otherwise a run. It opens the same start
file you clicked the first time, so there is nothing to install and nothing to type.

    Linux    Automatch.desktop, on the desktop and in the apps menu
    Windows  Automatch.lnk, a normal shortcut on the desktop
"""
import os
import re
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
WINDOWS = os.name == "nt"
START = HERE.parent / ("WINDOWS_START_HERE.cmd" if WINDOWS else "LINUX_START_HERE.sh")
NAME = "Automatch.lnk" if WINDOWS else "Automatch.desktop"


def _ask(*cmd, **env) -> str:
    """What a command prints, "" when it fails or isn't there."""
    try:
        r = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace",
                           timeout=30, env={**os.environ, **env})
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _powershell(script: str, **env) -> str:
    # utf-8, or a folder like C:\Users\José comes back garbled
    return _ask("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                "[Console]::OutputEncoding = [Text.Encoding]::UTF8; " + script, **env)


def _windows_desktop() -> str:
    """Where Windows keeps the desktop: OneDrive often moves it."""
    import ctypes
    out = ctypes.create_unicode_buffer(1024)
    ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, out)    # 0x10: the desktop
    return out.value


def folder() -> Path:
    """The desktop, whatever this computer calls it. AUTOMATCH_DESKTOP is for trying
    things out: the icon goes there and nowhere else."""
    if os.environ.get("AUTOMATCH_DESKTOP"):
        return Path(os.environ["AUTOMATCH_DESKTOP"])
    said = _windows_desktop() if WINDOWS else _ask("xdg-user-dir", "DESKTOP")
    return Path(said) if said else Path.home() / "Desktop"


def places() -> list:
    """Every file the icon is made of. Some Linux desktops show no icons at all, so
    there it goes in the apps menu too."""
    out = [folder() / NAME]
    if not WINDOWS and not os.environ.get("AUTOMATCH_DESKTOP"):
        data = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
        out.append(Path(data) / "applications" / NAME)
    return out


def _quoted(path) -> str:
    """A path the way the Exec line of a .desktop file wants it."""
    text = re.sub(r'(["`$\\])', r"\\\1", str(path)).replace("%", "%%")
    return '"' + text.replace("\\", "\\\\") + '"'


def _linux_text() -> str:
    return ("[Desktop Entry]\n"
            "Type=Application\n"
            "Name=Automatch\n"
            "Comment=Opens a terminal and starts Automatch\n"
            f"Exec=sh {_quoted(START)}\n"
            f"Icon={HERE / 'icons' / 'automatch.png'}\n"
            "Terminal=true\n"
            "Categories=Utility;\n")


def _starts(file: Path) -> str:
    """The start file this icon opens, "" if it can't be read."""
    if WINDOWS:
        return _powershell("(New-Object -ComObject WScript.Shell)"
                           ".CreateShortcut($env:AM_ICON).TargetPath", AM_ICON=str(file))
    try:
        m = re.search(r'(?m)^Exec=sh "(.+)"$', file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return re.sub(r"\\(.)", r"\1", m[1].replace("\\\\", "\\")).replace("%%", "%") if m else ""


def there() -> bool:
    """Is there an icon that starts this copy?"""
    return any(f.exists() and _starts(f) == str(START) for f in places())


def other() -> str:
    """The folder of another copy that has the icon now, "" if none has."""
    for f in places():
        starts = _starts(f) if f.exists() else ""
        if starts and starts != str(START) and Path(starts).exists():
            return str(Path(starts).parent)
    return ""


def make() -> str:
    """Put the icon there. Returns what went wrong, "" if it worked."""
    try:
        desk, *menu = places()
        if WINDOWS:
            _powershell(
                "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:AM_ICON); "
                "$s.TargetPath = $env:AM_START; $s.WorkingDirectory = $env:AM_FOLDER; "
                "$s.IconLocation = $env:AM_PICTURE; $s.Save()",
                AM_ICON=str(desk), AM_START=str(START), AM_FOLDER=str(START.parent),
                AM_PICTURE=str(HERE / "icons" / "automatch.ico"))
            return "" if desk.exists() else "Windows didn't let the shortcut be made"
        for f in menu:
            f.parent.mkdir(parents=True, exist_ok=True)
        done = []
        for f in (desk, *menu):
            if not f.parent.is_dir():       # a computer without a desktop folder
                continue
            f.write_text(_linux_text(), encoding="utf-8")
            f.chmod(0o755)
            done.append(f)
        if desk in done and shutil.which("gio"):    # else the first click asks if it's safe
            _ask("gio", "set", str(desk), "metadata::trusted", "true")
        return "" if done else f"there is no desktop folder ({desk.parent})"
    except OSError as e:
        return str(e)


def remove() -> None:
    """Take this copy's icon away. Another copy's stays."""
    for f in places():
        if f.exists() and _starts(f) == str(START):
            f.unlink(missing_ok=True)


def put(wanted: bool, replace) -> str:
    """Make it or take it away, whichever you ticked. `replace(folder)` is asked first
    when the icon there starts another copy. Returns what went wrong."""
    if not wanted:
        remove()
        return ""
    taken = other()
    return make() if not taken or replace(taken) else ""
