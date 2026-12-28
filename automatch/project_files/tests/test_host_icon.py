"""The desktop icon, in a temporary folder: never your real desktop.

    python3 tests/test_host_icon.py
"""
import os
import re
import shutil
import subprocess
from pathlib import Path

import sample
from sample import check

APP = sample.copy_app()

import desktop_icon as icon  # noqa: E402

desk = Path(os.environ["AUTOMATCH_DESKTOP"])
check("nothing there yet", not icon.there() and icon.other() == "")
check("it is made", icon.put(True, None) == "" and icon.there()
      and [f.name for f in desk.iterdir()] == ["Automatch.desktop"])
text = (desk / "Automatch.desktop").read_text()
check("it opens a terminal, with our picture", "Terminal=true" in text
      and str(APP / "icons" / "automatch.png") in text
      and (APP / "icons" / "automatch.png").exists() and (APP / "icons" / "automatch.ico").exists())

# another copy's icon is only replaced when you say so
theirs = APP.parent / "theirs" / "LINUX_START_HERE.sh"
theirs.parent.mkdir()
theirs.write_text("")
ours, icon.START = icon.START, theirs
icon.make()
icon.START = ours
asked = []
check("another copy's icon is noticed", icon.other() == str(theirs.parent) and not icon.there())
icon.put(True, lambda folder: asked.append(folder))
check("...and kept when you say no", asked == [str(theirs.parent)] and icon.other())
icon.remove()
check("...and never taken away", icon.other() == str(theirs.parent))
icon.put(True, lambda folder: True)
check("...replaced when you say yes", icon.there() and icon.other() == "")

# a folder with every awkward letter in its name still starts
odd = APP.parent / "my $HOME `x` 100% \"jobs\" b\\n café"
odd.mkdir()
icon.START = odd / "LINUX_START_HERE.sh"
icon.START.write_text('printf "started in %s" "$(dirname "$0")"')
icon.make()
check("a folder with spaces and signs is read back", icon.there())
line = next(x for x in (desk / "Automatch.desktop").read_text().splitlines()
            if x.startswith("Exec="))[5:]
# what a desktop does with it: undo the text's own escapes, then the ones inside quotes
said = re.sub(r"\\(.)", r"\1", line.partition(" ")[2].replace("\\\\", "\\")[1:-1])
cmd = [line.partition(" ")[0], said.replace("%%", "%")]
check("...and starts", subprocess.run(cmd, capture_output=True, text=True).stdout.strip()
      == f"started in {odd}")
icon.START = ours
desk_file = desk / "Automatch.desktop"
shutil.rmtree(desk)
check("no desktop folder: it says so", "no desktop folder" in icon.put(True, None))
# without the override: the desktop this computer names, and the apps menu
del os.environ["AUTOMATCH_DESKTOP"]
os.environ["XDG_DATA_HOME"] = str(APP.parent / "data")
real, icon.folder = icon.folder, lambda: APP.parent / "Schreibtisch"
(APP.parent / "Schreibtisch").mkdir()
check("on Linux it is in the apps menu too", icon.make() == "" and all(
    f.exists() for f in icon.places()) and len(icon.places()) == 2)
icon.remove()
check("...and leaves both", not any(f.exists() for f in icon.places()))
icon.folder = real
shutil.rmtree(APP.parent, ignore_errors=True)
sample.done()
