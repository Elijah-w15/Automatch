#!/usr/bin/env python3
"""automatch entry point: scrape -> score -> rank in Docker, open the results.

First run (no profile or resume yet) opens the setup wizard. Editing your
questions or resume re-judges by itself on the next run; weights, threshold
and filters only re-rank.

  python3 start.py             the whole run; with the Discord bot set up, the bot
  python3 start.py --bot       the bot (what the `automatch` command does)
  python3 start.py --once      one run without the bot (a scheduled run does this)
  python3 start.py --cookies   only check and repair the saved site logins
  python3 start.py --setup     open the setup wizard again
"""
import sys

if sys.version_info < (3, 10):
    sys.exit("automatch needs Python 3.10+; you have "
             + sys.version.split()[0])

import os
import subprocess
import time
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROFILE = HERE / "config" / "profile.yaml"
RESUME = HERE / "config" / "resume.txt"
ASKED = HERE / "output" / ".open-setup"     # the bot's !edit (core/bot.py open_setup)
FIX = HERE / "output" / ".fix-logins"       # the bot found a dead login (fix_logins)
FIXING = HERE / "output" / ".fixing-logins"

# Windows installs no python3.exe ("python3" there hits the Store stub)
PY = "python" if os.name == "nt" else "python3"


def wizard() -> bool:
    """The setup wizard: a window when this computer can show one, else the
    same questions in the terminal (setup_window.py decides, and lists the exit
    codes). True = start the Discord bot, False = a normal run. Leaves when
    there is nothing to run now."""
    rc = subprocess.run([sys.executable, str(HERE / "setup_window.py")]).returncode
    if rc == 2:        # saved, but something still has to be installed
        print(f"\nfinish what setup listed, then run:  {PY} start.py")
    if rc in (2, 3):   # 3: saved, "Save and close"
        sys.exit(0)
    if rc not in (0, 4):
        sys.exit(1)    # cancelled
    return rc == 4


def stop_old_bot() -> None:
    """Stop a bot that is still on with the same login, whichever folder started it:
    two of them answer everything twice. A bot with another login is left alone."""
    import setup
    mine = "DISCORD_BOT_TOKEN=" + setup._env().get("DISCORD_BOT_TOKEN", "")

    def ask(*cmd):
        return subprocess.run(["docker", *cmd], capture_output=True, text=True).stdout
    for c in ask("ps", "-q", "--filter", "label=com.docker.compose.service=bot").split():
        if mine in ask("inspect", c, "--format",
                       "{{range .Config.Env}}{{println .}}{{end}}").splitlines():
            print("stopping the bot that was still on")
            ask("rm", "-f", c)


def run_bot(cmd: list, env: dict) -> int:
    """The bot, until it stops. Docker can't open a window or a browser, so the bot
    leaves a file for what it needs from this computer: the setup window (`!edit`),
    or a new login for a job site."""
    for f in (ASKED, FIX, FIXING):
        f.unlink(missing_ok=True)
    bot, window, seen = subprocess.Popen(cmd, cwd=HERE, env=env), None, None
    fixer = None
    while bot.poll() is None:
        try:
            now = ASKED.stat().st_mtime if ASKED.exists() else None
            if now and now != seen and (window is None or window.poll() is not None):
                window = subprocess.Popen(
                    [sys.executable, str(HERE / "setup_window.py"), "--bot-on"])
            seen = now or seen
            if fixer is None and FIX.exists():
                how = FIX.read_text(encoding="utf-8").strip()
                FIXING.touch()              # before FIX goes: the bot looks at both
                FIX.unlink()
                fixer = subprocess.Popen(
                    [sys.executable, str(HERE / "get_cookies.py"),
                     "--setup" if how == "window" else "--no-open"], cwd=HERE)
            elif fixer is not None and fixer.poll() is not None:
                fixer = None
                FIXING.unlink(missing_ok=True)
            time.sleep(0.5)
        except KeyboardInterrupt:       # Docker got it too; let it finish
            bot.wait()
            return 0
        except OSError:                 # the file went away while looking
            pass
    return bot.returncode


def refresh_logins() -> None:
    """Check the saved site logins and repair a dead one (get_cookies.py), out
    here because Docker can't open a browser. A login that can't be repaired
    shows a message saying what failed and why; it never stops a run. Does
    nothing when no site that needs a login is switched on."""
    cmd = [sys.executable, str(HERE / "get_cookies.py")]
    if not sys.stdin.isatty() or os.environ.get("AUTOMATCH_NO_WAIT"):
        cmd.append("--no-open")        # a scheduled run must not open windows
    try:
        subprocess.run(cmd, cwd=HERE, timeout=1500)
    except (OSError, subprocess.SubprocessError) as e:
        print(f"  couldn't check the site logins ({e.__class__.__name__}); "
              "going on without them")


def main() -> None:
    args = sys.argv[1:]
    # yours BEFORE docker can create it as root on a fresh download
    (HERE / "output").mkdir(exist_ok=True)
    if "--cookies" in args or "--login" in args:
        refresh_logins()
        return
    bot = False
    if "--setup" in args or not PROFILE.exists() or not RESUME.exists():
        print("opening the setup wizard\n")
        bot = wizard()
    elif "--bot" in args or "--once" not in args and sys.stdin.isatty():
        import setup
        bot = "--bot" in args or setup.bot_wanted()
    refresh_logins()

    # compose fills in ${UID}/${GID} from the environment, but shells don't
    # export them; the real ids make the output files yours
    env = dict(os.environ)
    if hasattr(os, "getuid"):
        env.setdefault("UID", str(os.getuid()))
        env.setdefault("GID", str(os.getgid()))
    what = (["--profile", "advanced", "run", "--build", "--rm", "bot"] if bot else
            ["run", "--build", "--rm", "automatch", "run"])
    if bot:
        print("starting the Discord bot. the first start takes a few minutes. "
              "keep this\nterminal open. it messages you in Discord when it is on; "
              "then send it !match.\n")
    try:
        if bot:
            stop_old_bot()
            rc = run_bot(["docker", "compose", *what], env)
        else:
            rc = subprocess.run(["docker", "compose", *what], cwd=HERE,
                                env=env).returncode
    except FileNotFoundError:
        sys.exit(f"docker isn't installed; run:  {PY} start.py --setup")
    if rc != 0 and bot:
        sys.exit("\nthe bot is off; the message above says why. to check and repair your "
                 f"setup:  {PY} start.py --setup")
    if rc != 0:
        sys.exit("the run failed; see the messages above "
                 f"({PY} start.py --setup re-checks your setup)")
    if not bot:
        webbrowser.open((HERE / "output" / "matches.html").as_uri())


if __name__ == "__main__":
    main()
