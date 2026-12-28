#!/usr/bin/env python3
"""Keeps the logins of the job sites that need one working, by itself.

Today that is one site: Work at a Startup. Runs on your computer, not inside
Docker. The setup wizard runs it once with you; after that `automatch` and
`python3 start.py` run it before every scrape. By hand:

    python3 get_cookies.py              # check, and repair if needed
    python3 get_cookies.py --setup      # sign in again from scratch
    python3 get_cookies.py --no-open    # never open a window (scheduled runs)

automatch signs in through ITS OWN browser window, with its own profile in
the .browser/ folder here. Your everyday browser, its passwords and its other
logins are never read. You sign in once, in that window, on the site's own
page; automatch never sees or stores your password.

Each time, it stops at the first of these that works:

  1. The saved login still signs in: nothing to do.
  2. Open that browser profile in the background (no window) on the site's
     sign-in page. That account outlives the site's own login by months, so
     the page signs you back in without asking: save the new login.
  3. Open the window and wait for you to sign in.
  4. Nothing worked: a message says which site, what failed and why, and
     where the log is. The run goes on without that site.

A login is always TESTED against the site before it is saved. It is kept in
config/sessions.env (core/session_store.py), which is never committed.

Standard library only. Needs Chrome, Edge, Brave or Chromium installed (every
Windows PC has Edge).
"""
import base64
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from core import paths, session_store  # noqa: E402  (standard library only)

BROWSER_DIR = Path(os.environ.get("AUTOMATCH_BROWSER", HERE / ".browser"))
LOG = paths.LOGS / "logins.log"
QUIET_WAIT = 40       # seconds the background try may take
WINDOW_WAIT = 300     # seconds the window waits for you to sign in
POLL = 2

# name -> what a login looks like.
#   needed  the cookie a login must carry
#   signin  the page opened to get one. It has to be the account's own sign-in page:
#           the site sends a signed-out visitor to its public home page, and nothing
#           ever signs you in there
#   form    where that page ends up when the account is signed out too
#   check   a page only a signed-in visitor gets (anyone else is redirected)
SITES = {
    "waas": {
        "label": "Work at a Startup",
        "domain": "workatastartup.com",
        "needed": "_bf_session_key",
        "signin": "https://account.ycombinator.com/authenticate?continue="
                  "https%3A%2F%2Fwww.workatastartup.com%2Fcompanies",
        "form": "https://account.ycombinator.com/?",
        "check": "https://www.workatastartup.com/companies",
    },
}


class LoginError(Exception):
    """Something a person can act on. The text is shown to them as it is."""


def log(msg: str, show: bool = True) -> None:
    """Every step goes to output/logs/logins.log. Never a cookie's value."""
    if show:
        print(msg, flush=True)
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except OSError:
        pass


# ------------------------------------------------------------ the browser ----
def find_browser() -> str | None:
    """A Chromium-type browser on this machine. AUTOMATCH_BROWSER_EXE wins."""
    own = os.environ.get("AUTOMATCH_BROWSER_EXE")
    if own:
        return own if Path(own).exists() else shutil.which(own)
    if os.name == "nt":
        roots = [os.environ.get(k) for k in
                 ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
        for rel in (r"Google\Chrome\Application\chrome.exe",
                    r"Microsoft\Edge\Application\msedge.exe",
                    r"BraveSoftware\Brave-Browser\Application\brave.exe"):
            for root in roots:
                if root and (Path(root) / rel).exists():
                    return str(Path(root) / rel)
        return None
    if sys.platform == "darwin":
        for app in ("Google Chrome", "Brave Browser", "Microsoft Edge", "Chromium"):
            p = Path(f"/Applications/{app}.app/Contents/MacOS/{app}")
            if p.exists():
                return str(p)
    for name in ("google-chrome", "google-chrome-stable", "brave-browser",
                 "microsoft-edge", "microsoft-edge-stable", "chromium",
                 "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found
    return None


def has_screen() -> bool:
    return bool(os.name == "nt" or sys.platform == "darwin"
                or os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


class Browser:
    """automatch's own browser, driven over its local debugging connection
    (127.0.0.1 only, a random port, open only while this runs)."""

    def __init__(self, exe: str, url: str, window: bool):
        BROWSER_DIR.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            BROWSER_DIR.chmod(0o700)
        self.sock, self.n, self.proc = None, 0, None
        port_file = BROWSER_DIR / "DevToolsActivePort"
        if self._connect(port_file):         # a window from last time is still up
            self.call("Target.createTarget", url=url)
            return
        port_file.unlink(missing_ok=True)
        # the tabs of last time: some browsers open them all again
        shutil.rmtree(BROWSER_DIR / "Default" / "Sessions", ignore_errors=True)
        cmd = [exe, f"--user-data-dir={BROWSER_DIR}", "--remote-debugging-port=0",
               "--no-first-run", "--no-default-browser-check",
               "--password-store=basic"]
        if not window:
            cmd.append("--headless=new")
        self.proc = subprocess.Popen(cmd + [url], stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL,
                                     stdin=subprocess.DEVNULL)
        end = time.monotonic() + 30
        while time.monotonic() < end:
            if self._connect(port_file):
                return
            time.sleep(0.3)
        self.close()
        raise LoginError(f"the browser ({Path(exe).name}) did not start")

    def _connect(self, port_file: Path) -> bool:
        try:
            port, ws_path = port_file.read_text(encoding="utf-8").split()[:2]
            s = socket.create_connection(("127.0.0.1", int(port)), timeout=10)
        except (OSError, ValueError):
            return False
        try:
            key = base64.b64encode(os.urandom(16)).decode()
            s.sendall((f"GET {ws_path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                       "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                       f"Sec-WebSocket-Key: {key}\r\n"
                       "Sec-WebSocket-Version: 13\r\n\r\n").encode())
            head = b""
            while b"\r\n\r\n" not in head:
                part = s.recv(1)
                if not part:
                    raise OSError("closed")
                head += part
            if b" 101 " not in head.split(b"\r\n", 1)[0]:
                raise OSError("refused")
        except OSError:
            s.close()
            return False
        self.sock = s
        return True

    def _read(self, n: int) -> bytes:
        out = b""
        while len(out) < n:
            part = self.sock.recv(n - len(out))
            if not part:
                raise OSError("the browser closed")
            out += part
        return out

    def _message(self) -> bytes:
        """One whole message (its frames joined)."""
        out = b""
        while True:
            a, b = self._read(2)
            size = b & 0x7F
            if size == 126:
                size = int.from_bytes(self._read(2), "big")
            elif size == 127:
                size = int.from_bytes(self._read(8), "big")
            data = self._read(size)
            if a & 0x0F == 8:
                raise OSError("the browser closed")
            if a & 0x0F in (9, 10):          # ping / pong
                continue
            out += data
            if a & 0x80:
                return out

    def call(self, method: str, **params) -> dict:
        self.n += 1
        body = json.dumps({"id": self.n, "method": method,
                           "params": params}).encode()
        mask, size = os.urandom(4), len(body)
        head = (bytes([0x81, 0x80 | size]) if size < 126 else
                bytes([0x81, 0xFE]) + size.to_bytes(2, "big"))
        self.sock.sendall(head + mask + bytes(
            c ^ mask[i % 4] for i, c in enumerate(body)))
        while True:                          # skip events, wait for our answer
            msg = json.loads(self._message())
            if msg.get("id") == self.n:
                return msg.get("result") or {}

    def cookies(self, domain: str) -> dict:
        got = self.call("Storage.getCookies").get("cookies") or []
        return {c["name"]: c["value"] for c in got
                if str(c.get("domain") or "").lstrip(".").endswith(domain)}

    def on_page(self, start: str) -> bool:
        """Is a tab open on an address that starts like this?"""
        tabs = self.call("Target.getTargets").get("targetInfos") or []
        return any(t.get("type") == "page" and str(t.get("url")).startswith(start)
                   for t in tabs)

    def close(self) -> None:
        """Ask it to close, so it writes its cookies to disk first."""
        try:
            if self.sock:
                self.call("Browser.close")
        except (OSError, ValueError):
            pass
        if self.sock:
            self.sock.close()
            self.sock = None
        if self.proc:
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.terminate()


# -------------------------------------------------------------- the login ----
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def signs_in(site: str, cookie: str | None) -> bool | None:
    """Does this login open the site's signed-in page? None = can't tell (no
    network, or the site is having trouble), which is never held against it."""
    if not cookie:
        return False
    req = urllib.request.Request(SITES[site]["check"], headers={
        "Cookie": cookie, "User-Agent": session_store.BROWSER_UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=30) as r:
            return r.status == 200
    except urllib.error.HTTPError as e:
        return False if e.code in (301, 302, 303, 307, 308, 401, 403) else None
    except (urllib.error.URLError, OSError):
        return None


def take_login(site: str, window: bool, wait: int, tick=None,
               cancelled=None) -> bool:
    """Open automatch's browser on the site and save the login it ends up
    with. False when nobody signed in before the time ran out."""
    spec = SITES[site]
    exe = find_browser()
    if not exe:
        raise LoginError("no Chrome, Edge, Brave or Chromium was found on this "
                         "computer. Install any one of them, then try again")
    b = Browser(exe, spec["signin"], window)
    tried, asks = None, 0
    try:
        end = time.monotonic() + wait
        while time.monotonic() < end:
            if cancelled and cancelled():
                return False
            time.sleep(POLL)
            if tick:
                tick(int(end - time.monotonic()))
            try:
                jar = b.cookies(spec["domain"])
                asks += not window and b.on_page(spec["form"])
            except (OSError, ValueError):
                raise LoginError("the browser window was closed before the "
                                 "sign-in finished") from None
            header = "; ".join(f"{k}={v}" for k, v in sorted(jar.items()))
            # a signed-out visitor gets a session cookie too, so only a login
            # that really opens the signed-in page counts. Each one is asked
            # about once: the site is not polled
            if spec["needed"] in jar and header != tried:
                tried = header
                if signs_in(site, header):
                    session_store.put(site, header)
                    return True
            if asks >= 4:       # it wants a person: no use waiting any longer
                return False
        return False
    finally:
        b.close()


def refresh(site: str, mode: str = "auto", tick=None, cancelled=None) -> tuple:
    """(worked, what happened, in plain words). mode: auto, setup (always the
    window), no-open (never a window)."""
    label = SITES[site]["label"]
    if mode != "setup":
        state = signs_in(site, session_store.get(site))
        if state:
            return True, "the saved login works"
        if state is None:
            return False, (f"{label} could not be reached. Check your internet "
                           "connection; the saved login was kept")
    try:
        if mode != "setup":
            log(f"[{site}] the saved login stopped working; getting a new one "
                "in the background")
            if take_login(site, window=False, wait=QUIET_WAIT, tick=tick,
                          cancelled=cancelled):
                return True, "got a new login by itself"
        if mode == "no-open" or not has_screen():
            return False, ("the site wants you to sign in again. Run: "
                           "python3 get_cookies.py --setup")
        log(f"[{site}] opening a window: sign in to {label} there. It closes "
            "by itself when you are in")
        if take_login(site, window=True, wait=WINDOW_WAIT, tick=tick,
                      cancelled=cancelled):
            return True, "signed in, login saved"
        if cancelled and cancelled():
            return False, "you stopped waiting"
        return False, (f"nobody signed in to {label} within "
                       f"{WINDOW_WAIT // 60} minutes")
    except LoginError as e:
        return False, str(e)
    except OSError as e:
        return False, f"unexpected problem: {e.__class__.__name__}: {e}"


def report_text(site: str, why: str) -> str:
    label = SITES[site]["label"]
    return (f"automatch could not sign in to {label}.\n\n"
            f"Why: {why}.\n\n"
            f"Your run goes on without {label}; every other job site is "
            "unaffected.\n\n"
            "To fix it: open the setup, go to Job Search and click Sign in, under Prefer "
            "startups. Or run  "
            f"{'python' if os.name == 'nt' else 'python3'} get_cookies.py --setup  in the "
            "project_files folder.\n"
            "To stop using this site: untick it there.\n\n"
            f"Details are in {LOG}\n"
            "If you use Claude Code, open it in this folder and paste this "
            "message: it has what is needed to find the cause.")


def popup(text: str) -> bool:
    """The failure in a window, with a Copy button. False when there is no
    way to show one (the same text is always printed too)."""
    if not has_screen():
        return False
    try:
        import tkinter as tk
        root = tk.Tk()
    except Exception:
        return False
    root.title("automatch: a job site needs you")
    dark, box_color, ink = "#181a1f", "#2c313a", "#e4e7ec"
    root.configure(bg=dark)
    button = {"bg": box_color, "fg": ink, "activebackground": "#3a414d",
              "activeforeground": ink, "relief": "flat", "highlightthickness": 0,
              "padx": 12, "pady": 6}
    box = tk.Text(root, width=74, height=text.count("\n") + 6, wrap="word",
                  padx=16, pady=14, relief="flat", bg=dark, fg=ink,
                  highlightthickness=0)
    box.insert("1.0", text)
    box.configure(state="disabled")
    box.pack(fill="both", expand=True)
    row = tk.Frame(root, pady=10, bg=dark)
    row.pack()

    def copy():
        root.clipboard_clear()
        root.clipboard_append(text)
    tk.Button(row, text="Copy this message", command=copy, **button).pack(
        side="left", padx=6)
    tk.Button(row, text="OK", width=10, command=root.destroy, **button).pack(
        side="left", padx=6)
    root.after(10 * 60 * 1000, root.destroy)    # never blocks a run for good
    root.mainloop()
    return True


def switched_on() -> list:
    """The sites enabled in config.yaml. Read with a pattern, not yaml: this
    runs on the host, where pyyaml may be absent."""
    try:
        text = paths.CONFIG.read_text(encoding="utf-8")
    except OSError:
        return []
    on = []
    for site in SITES:
        block = re.search(rf"(?m)^{site}:\n((?:[ \t]+.*\n?)*)", text)
        if block and re.search(r"(?m)^\s+enabled:\s*true\b", block.group(1)):
            on.append(site)
    return on


def main() -> None:
    args = [a.lower() for a in sys.argv[1:]]
    mode = ("setup" if "--setup" in args or "--open" in args else
            "no-open" if "--no-open" in args else "auto")
    named = [a for a in args if not a.startswith("--")]
    bad = [a for a in named if a not in SITES]
    if bad:
        sys.exit(f"unknown site: {', '.join(bad)}. Valid: {', '.join(SITES)}")
    failed = 0
    for site in named or switched_on():
        def tick(left, site=site):
            print(f"\r  [{site}] waiting for the sign-in... {left:>3}s ",
                  end="", flush=True)
        ok, why = refresh(site, mode, tick=tick)
        print("\r" + " " * 60 + "\r", end="")
        log(f"[{site}] {'ok' if ok else 'FAILED'}: {why}")
        if not ok:
            failed += 1
            text = report_text(site, why)
            print("\n" + text + "\n", flush=True)
            if mode != "no-open":
                popup(text)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nstopped; the saved login was not changed")
