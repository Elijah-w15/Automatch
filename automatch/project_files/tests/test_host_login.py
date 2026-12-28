"""The login helper against a pretend site on this machine, with a real browser
in the background (no window). Nothing of yours is used: its own temporary
profile, its own temporary settings folder. Run on the host, not in Docker:

    python3 tests/test_host_login.py
"""
import http.server
import sys
import tempfile
import threading
import time
import os
from pathlib import Path

import sample
from sample import check

root = sample.setup()
os.environ["AUTOMATCH_BROWSER"] = tempfile.mkdtemp(prefix="automatch-browser-")

import get_cookies as gc  # noqa: E402

GOOD = "signed-in-123"
state = {"account": True, "visits": 0}
real = dict(gc.SITES["waas"])


class Site(http.server.BaseHTTPRequestHandler):
    """Works like the real one. A signed-out visitor of the jobs page is sent to the
    public home page, with a visitor's cookie, and stays signed out there. Only the
    account's own page signs in: by itself while state['account'] remembers you, else it
    shows a form."""

    def do_GET(self):
        jar = self.headers.get("Cookie") or ""
        state["visits"] += "Sec-Fetch-Mode" not in self.headers
        page, _, _ = self.path.partition("?")
        go, cookie = "", ""
        if page == "/authenticate":
            go = "/companies" if state["account"] else "/form?x"
            cookie = GOOD if state["account"] else ""
        elif page == "/companies" and f"_bf_session_key={GOOD}" not in jar:
            go, cookie = "/home", "just-a-visitor"
        self.send_response(302 if go else 200)
        if go:
            self.send_header("Location", go)
        if cookie:
            self.send_header("Set-Cookie", f"_bf_session_key={cookie}; Path=/")
        self.end_headers()
        self.wfile.write(b"<html>hi</html>")

    def log_message(self, *a):
        pass


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
threading.Thread(target=srv.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{srv.server_port}"
gc.SITES["waas"].update(domain="127.0.0.1", signin=url + "/authenticate",
                        form=url + "/form?", check=url + "/companies")
gc.QUIET_WAIT, gc.POLL = 12, 0.3
check("the real site is entered by its sign-in page, not by its public pages",
      real["signin"].startswith("https://account.ycombinator.com/authenticate?")
      and real["signin"] != real["check"])

if not gc.find_browser():
    print("  skipped: no Chrome, Edge, Brave or Chromium on this machine")
    sample.done()

ok, why = gc.refresh("waas", "no-open")
check(f"a new login is taken with no window ({why})", ok)
check("it is saved", GOOD in (gc.session_store.get("waas") or ""))
ok, why = gc.refresh("waas", "no-open")
check("the next run finds it still works", ok and why == "the saved login works")

import shutil  # noqa: E402
# expired for real: the saved one AND the one in automatch's own browser
shutil.rmtree(os.environ["AUTOMATCH_BROWSER"])
gc.session_store.put("waas", "_bf_session_key=expired")
ok, why = gc.refresh("waas", "no-open")
check("a dead login is repaired by itself", ok and "by itself" in why)

state["account"] = False
gc.session_store.put("waas", "_bf_session_key=expired")
shutil.rmtree(os.environ["AUTOMATCH_BROWSER"])
state["visits"] = 0
gc.QUIET_WAIT = 30
began = time.monotonic()
ok, why = gc.refresh("waas", "no-open")
check("signed out of the account too: it doesn't wait for nothing",
      time.monotonic() - began < 15)
check("a visitor's cookie is not mistaken for a login", not ok
      and "sign in again" in why and gc.session_store.get("waas").endswith("expired"))
check("the site is not hammered while waiting", state["visits"] <= 3)

# the bot can't open a browser: start.py does it, and says when it is done
import start  # noqa: E402

folder = Path(tempfile.mkdtemp(prefix="automatch-start-"))
(folder / "output").mkdir()
start.HERE = folder
start.ASKED, start.FIX, start.FIXING = (folder / "output" / x for x in (
    ".open-setup", ".fix-logins", ".fixing-logins"))
(folder / "get_cookies.py").write_text(
    "import sys, time, pathlib\ntime.sleep(1)\n"
    "with open('asked.txt', 'a') as f: f.write(sys.argv[1] + ' ')\n")
bot = f"""
import pathlib, sys, time
fix, busy = pathlib.Path({str(start.FIX)!r}), pathlib.Path({str(start.FIXING)!r})
time.sleep(1)
for how in ("quiet", "window"):
    fix.write_text(how)
    while fix.exists(): time.sleep(.05)
    assert busy.exists()
    while busy.exists(): time.sleep(.05)
sys.exit(7)
"""
code = start.run_bot([sys.executable, "-c", bot], dict(os.environ))
check("start.py gets the login for the bot, quietly first, then with a window",
      code == 7 and (folder / "asked.txt").read_text() == "--no-open --setup ")
shutil.rmtree(folder, ignore_errors=True)

srv.shutdown()
srv.server_close()
ok, why = gc.refresh("waas", "no-open")
check("no network: says so, keeps the login", not ok and "reached" in why
      and gc.session_store.get("waas").endswith("expired"))
gc.find_browser = lambda: None
gc.signs_in = lambda *a: False
ok, why = gc.refresh("waas", "no-open")
check("no browser: says what to install", not ok and "Install" in why)
text = gc.LOG.read_text() if gc.LOG.exists() else ""
check("the log never holds a login", GOOD not in text)
check("off by default, so nobody is asked for a login they don't use",
      gc.switched_on() == [])
shutil.rmtree(root, ignore_errors=True)
shutil.rmtree(os.environ["AUTOMATCH_BROWSER"], ignore_errors=True)
sample.done()
