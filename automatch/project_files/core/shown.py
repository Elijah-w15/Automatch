"""shown.py: which jobs already reached your apply list on an earlier day.

seen.json remembers SCRAPED urls, so an exact url is never re-fetched. This
remembers those jobs by url, title + company, and description, so a repost under
a new url isn't shown or judged again. Records carry the lane they were shown in;
rows written before lanes existed have none and count as main.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from . import lanes, paths, settings
from .scrape import dedupe_key

DEFAULT_MEMORY_DAYS = 45


def _cutoff(today: str) -> str:
    """Oldest day still remembered (score.shown_memory_days in config.yaml)."""
    days = settings.get_int("score", "shown_memory_days", DEFAULT_MEMORY_DAYS,
                            minimum=1)
    return (datetime.strptime(today, "%Y-%m-%d")
            - timedelta(days=days)).strftime("%Y-%m-%d")


def _records() -> list:
    """Raw shown.json rows (each {date,url,key,fp,lane}); [] if missing/garbled."""
    try:
        data = json.loads(paths.SHOWN.read_text())
    except (ValueError, OSError):
        return []
    return data if isinstance(data, list) else []


def _lane(rec: dict) -> str:
    return str(rec.get("lane") or lanes.MAIN)


def before(today: str, lane: str) -> tuple[set, set, set]:
    """(urls, loose-keys, fingerprints) shown in THIS lane on a day STRICTLY
    BEFORE today, within the remembered window. Strictly-before-today is what
    makes re-running rank the same day idempotent: today's own just-shown jobs
    aren't suppressed, so tweaking weights and re-ranking never makes the list
    shrink to nothing."""
    cutoff = _cutoff(today)
    urls, keys, fps = set(), set(), set()
    for rec in _records():
        d = str(rec.get("date") or "")
        if not d or d < cutoff or d >= today or _lane(rec) != lane:
            continue
        if rec.get("url"):
            urls.add(rec["url"])
        if rec.get("key"):
            keys.add(tuple(rec["key"]))
        if rec.get("fp"):
            fps.add(rec["fp"])
    return urls, keys, fps


def record(top: list, idx: dict, today: str, lane: str) -> None:
    """Persist today's shown identities for one lane, replacing that lane's
    earlier-today record (so repeated re-ranks the same day don't compound;
    other lanes' today rows are kept) and dropping rows that have aged past the
    remembered window."""
    cutoff = _cutoff(today)
    kept = [rec for rec in _records()
            if (d := str(rec.get("date") or "")) >= cutoff
            and not (d == today and _lane(rec) == lane)]
    for r in top:
        fp = idx.get(r["url"], (None, "", None))[2]
        kept.append({"date": today, "url": r.get("url") or "",
                     "key": list(dedupe_key(r)), "fp": fp, "lane": lane})
    paths.write_atomic(paths.SHOWN, json.dumps(kept, ensure_ascii=False))
