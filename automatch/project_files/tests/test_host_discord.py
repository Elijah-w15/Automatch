"""Setup's Discord steps against a stand-in for Discord that gives its real answers.
Nothing touches the network.

    python3 tests/test_host_discord.py
"""
import contextlib
import io
import json
import shutil
import urllib.error

import sample
from sample import check

APP = sample.copy_app()

import setup  # noqa: E402

assert setup.HERE == APP                       # never the real folder
says, asked = {}, []


def answer(req, timeout=0):
    path = req.full_url.split("/v10")[1]
    asked.append((path, json.loads(req.data) if req.data else None))
    code, body = says.get(path, (404, {}))
    if code != 200:
        raise urllib.error.HTTPError(req.full_url, code, "", {},
                                     io.BytesIO(json.dumps(body).encode()))
    return contextlib.closing(io.BytesIO(json.dumps(body).encode()))


setup.urllib.request.urlopen = answer
ME = {"/users/@me": (200, {"id": "42", "username": "JobBot"})}
says.update(ME)
bot, bad = setup.bot_check("t")
check("a working token gives the name and the invite", bad == "" and bot["name"] == "JobBot"
      and "client_id=42&scope=bot" in bot["invite"])
check("the invite asks for messages, files and history", int(
    bot["invite"].split("permissions=")[1]) == 1 << 11 | 1 << 15 | 1 << 16)
check("what Discord doesn't say stays unknown", bot["intent"] is bot["servers"] is None)
for flags, on in ((0, False), (1 << 19, True), (1 << 18, True), (1 << 15, False)):
    says["/applications/@me"] = (200, {"flags": flags})
    check(f"Message Content Intent is read right ({flags})",
          setup.bot_check("t")[0]["intent"] is on)
says["/users/@me/guilds"] = (200, [{"id": "7", "name": "Jobs"}])
check("the bot's servers are listed", setup.bot_check("t")[0]["servers"] == ["Jobs"])
says["/users/@me"] = (401, {})
check("a refused token names its step", setup.bot_check("t") == (
    {}, f"Discord doesn't accept this token. Click Reset Token and copy it again "
        f"(step {setup.STEP['token']})."))
says["/users/@me"] = (503, {})
check("trouble at Discord isn't called a bad token", "503" in setup.bot_check("t")[1])

says["/users/@me/channels"] = (200, {"id": "9"})
says["/channels/9/messages"] = (200, {})
check("a message that arrives has no problem", setup.hello("t", "1", "", "x") == ""
      and asked[-2] == ("/users/@me/channels", {"recipient_id": "1"}))
for code, step in ((50278, "server"), (50007, "invite"), (50035, "id"), (10013, "id")):
    says["/channels/9/messages"] = (403, {"code": code, "message": "no"})
    check(f"error {code} points at the right step",
          f"{setup.STEP[step]}" in setup.hello("t", "1", "", "x"))
says["/channels/9/messages"] = (403, {"code": 1, "message": "Something new"})
check("an unknown answer is passed on", "Something new" in setup.hello("t", "1", "", "x"))


def offline(req, timeout=0):
    raise urllib.error.URLError("no route")


setup.urllib.request.urlopen = offline
check("no internet is said plainly", "online" in setup.bot_check("t")[1]
      and "online" in setup.hello("t", "1", "", "x"))
check("letters no token has don't crash it", setup.bot_check("t\u00e9\n")[1] != "")

# the terminal walks through the same steps
setup.urllib.request.urlopen = answer
says.update(ME)
says["/channels/9/messages"] = (200, {})
setup._install_cli = lambda: True
setup.other_install = lambda: ""
setup.ask_secret = lambda q: "tok"
setup.ask_yn = lambda *a: False
setup.input = lambda q="": "123" if "USER ID" in q else ""
out = io.StringIO()
with contextlib.redirect_stdout(out):
    setup.step_discord()
text = out.getvalue()
check("the terminal shows every step", all(
    f"{n}. {title}" in text for n, (key, title, *_) in enumerate(setup.discord_steps(), 1)
    if key != "test") and "client_id=42" in text and "messaged you" in text)
check("the review is the last step, and off unless asked for",
      list(setup.STEP)[-1] == "review" and setup.STEP["review"] == 10
      and not setup.source_on("review"))
setup.ask_yn = lambda q, *a: "review" in q
with contextlib.redirect_stdout(io.StringIO()):
    setup.step_discord()
check("...a yes turns it on", setup.source_on("review"))
setup.set_source("review", False)
check("the login is saved", "DISCORD_BOT_TOKEN=tok" in setup.ENV.read_text()
      and "DISCORD_USER_ID=123" in setup.ENV.read_text())

# starting again starts what you chose, and replaces only a bot with the same login
import start  # noqa: E402

ran, opened = [], []
LOGINS = {"same1": "DISCORD_BOT_TOKEN=tok", "other2": "DISCORD_BOT_TOKEN=tok2"}


def run(cmd, **k):
    ran.append([str(x) for x in cmd])
    out = ("\n".join(LOGINS) if cmd[1] == "ps" else
           f"PATH=/bin\n{LOGINS[cmd[2]]}\n" if cmd[1] == "inspect" else "")
    return type("Done", (), {"returncode": 0, "stdout": out})


class Popen:
    """The bot, on for three looks; !edit is sent at the first one."""
    def __init__(self, cmd, **k):
        self.cmd, self.returncode, self.left = [str(x) for x in cmd], 0, 3
        (opened if "docker" not in self.cmd else ran).append(self.cmd)

    def poll(self):
        if "docker" not in self.cmd:
            return None
        self.left -= 1
        if self.left == 2 and edit:
            start.ASKED.write_text("search")
        return 0 if self.left < 0 else None


def started(*args):
    ran.clear()
    opened.clear()
    start.sys.argv = ["start.py", *args]
    with contextlib.redirect_stdout(io.StringIO()):
        start.main()
    return " ".join(next(c for c in ran if c[:2] == ["docker", "compose"]))


edit = False
start.subprocess.run, start.subprocess.Popen = run, Popen
start.time.sleep = lambda s: None
start.webbrowser.open = lambda url: True
start.sys.stdin = type("Terminal", (), {"isatty": staticmethod(lambda: True)})
for f in (start.PROFILE, start.RESUME, setup.RESUME_TEMPLATE):
    f.write_text("x")
check("with a bot set up, starting again starts the bot", started().endswith("--rm bot"))
check("...after stopping the one with the same login, and no other",
      [c for c in ran if c[:2] == ["docker", "rm"]] == [["docker", "rm", "-f", "same1"]])
check("no window opens by itself", opened == [])
edit = True
started("--bot")
check("!edit opens the setup window, once", len(opened) == 1
      and opened[0][1].endswith("setup_window.py") and opened[0][2] == "--bot-on")
edit = False
start.ASKED.write_text("old")
started()
check("a request left from last time opens nothing", opened == [])
check("--once is a plain run", started("--once").endswith("automatch run")
      and not any(c[:2] == ["docker", "rm"] for c in ran))
start.sys.stdin.isatty = lambda: False
check("a scheduled run is a plain run", started().endswith("automatch run"))
check("the automatch command starts the bot", started("--bot").endswith("--rm bot"))
start.sys.stdin.isatty = lambda: True
setup.set_bot(False)
check("changing your mind stops the bot from starting, and keeps its login",
      started().endswith("automatch run") and "DISCORD_BOT_TOKEN=tok" in setup.ENV.read_text())
setup.set_bot(True)
check("...and back", started().endswith("--rm bot"))
check("no step is left with a blank to fill in", not any(
    c in " ".join(x) for _, _, x, _ in setup.discord_steps() for c in "{}"))
shutil.rmtree(APP.parent, ignore_errors=True)
sample.done()
