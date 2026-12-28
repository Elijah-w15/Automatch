"""session_store.py: the saved logins of the signed-in job sources.

One env-style file, config/sessions.env, holds each source's cookie under a
key:

    WAAS_COOKIE='_bf_session_key=...; _sso.key=...'

The code never names a cookie file: a source asks for its login by key
(`get("waas")`), and whoever holds a newer one overwrites that key
(`put("waas", cookie)`). Two things do: get_cookies.py on the host, from your
browser, and the source itself, with the session key the site re-issues on
every signed-in request.

Why a file read on each use and not real environment variables (.env): Docker
hands a container its environment once, when it starts. The bot runs for days,
so a login refreshed on the host would not reach it without a restart, and the
bot could not save a newer key itself. A file in the mounted config/ folder
does both.

Standard library only: get_cookies.py imports this on the host, where the
app's packages may not be installed.
"""
from __future__ import annotations

import os
from pathlib import Path

from . import paths

FILE = "sessions.env"
_HEADER = ("# The saved logins of the job sites that need one (Work at a Startup).\n"
           "# Written by get_cookies.py and by the sources themselves: no need to\n"
           "# edit by hand. Never commit or share this file.\n")

# the browser the signed-in sources present as, matching what the sites see
# from the browser the cookies came out of
BROWSER_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36")


def path() -> Path:
    return paths.CONFIG_DIR / FILE


def key(site: str) -> str:
    """The name a source's cookie is stored under: 'waas' -> 'WAAS_COOKIE'."""
    return f"{site.upper()}_COOKIE"


def read() -> dict:
    """Every KEY=value in the file. A value may be wrapped in quotes."""
    out = {}
    try:
        text = path().read_text(encoding="utf-8")
    except OSError:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        out[name.strip()] = value
    return out


def get(site: str) -> str | None:
    """A source's saved cookie, or None if there is none."""
    return read().get(key(site)) or None


def put(site: str, cookie: str) -> None:
    """Save a source's cookie, replacing the one it had and leaving every other
    key alone. Written whole to a private temp file and swapped in, so a crash
    can never leave half a cookie behind. Raises OSError if config/ can't be
    written (callers that only save a nicety catch it)."""
    data = read()
    data[key(site)] = " ".join(str(cookie).split())      # one line, always
    quote = lambda v: f'"{v}"' if "'" in v else f"'{v}'"
    body = _HEADER + "".join(f"{k}={quote(v)}\n" for k, v in sorted(data.items()))
    target = path()
    target.parent.mkdir(exist_ok=True)
    tmp = target.with_suffix(".env.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(body)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, target)
