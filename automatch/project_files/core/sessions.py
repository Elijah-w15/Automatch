"""One place that asks the logged-in sources whether their cookie still works.

Two different questions live in this project, and they legitimately disagree:

  get_cookies.py         "get me a login that works"            (your computer only)
  sessions.statuses()    "does the login I already have work?"  (anywhere)

The Discord bot asks here before a scrape, because it runs in Docker and
cannot open a browser to repair one itself.
"""
from __future__ import annotations

from .sources import waas

SOURCES = (waas,)


def statuses() -> list[tuple]:
    """[(label, ok, sign-in url, note), ...] for every logged-in source that is
    switched on. One request each.

    A source disabled in config.yaml is left out entirely: it is not going to
    run, so its dead cookie is nothing to stop for. A check that blows up
    counts as "not ok" rather than taking the whole run down with it.
    """
    out = []
    for mod in SOURCES:
        on = getattr(mod, "enabled", None)
        if on is not None and not on():
            continue
        try:
            out.append(tuple(mod.session_status()))
        except Exception as e:
            out.append((mod.__name__, False, "",
                        f"check failed ({e.__class__.__name__})"))
    return out


def dead(rows: list[tuple] | None = None) -> list[tuple]:
    """Only the sources that will return nothing until someone signs in."""
    return [r for r in (statuses() if rows is None else rows) if not r[1]]
