"""history.py: every job that was ever ranked, for looking up what it scored.

output/job_history.db is a SQLite file with one row per job, in a table named
`jobs`. A job keeps its FIRST day: ranking again that day updates its row, later
days don't. Top jobs are hidden after their first day, so everything below them
climbs a shrunken list, and a later rank would overstate the job.

Only rows that changed are written. Nothing reads this to choose what you are
shown (shown.py does that), and trouble with it never stops a ranking.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta

from . import paths, settings

COLUMNS = ("date", "title", "company", "score", "rank", "ranked_in_list",
           "total_scraped", "window_hours", "lane", "sort_score", "level",
           "years_required", "miles", "pay", "cosine", "vectors", "startup",
           "day_to_day", "url", "urls")
# lists and tables, kept as JSON text. `more` holds fields without a column
AS_JSON = ("vectors", "urls", "more")


def save(ranked: dict, urls: dict, today: str) -> None:
    """ranked: key -> the job as it ranked just now. urls: key -> every address a
    posting has right now (other boards' copies, and reposts)."""
    try:
        with closing(sqlite3.connect(paths.JOB_HISTORY, timeout=30)) as db:
            db.row_factory = sqlite3.Row
            with db:                    # all of it, or none of it
                db.execute("CREATE TABLE IF NOT EXISTS jobs (key TEXT PRIMARY KEY, "
                           f"{', '.join(COLUMNS)}, more)")
            _move_old(db)
            with db:
                for key in {*ranked, *urls}:
                    old = _get(db, key)
                    new = dict(old or {})
                    if key in ranked and (not old or old["date"] == today):
                        new.update(ranked[key])
                    if not new:         # scraped, never ranked
                        continue
                    new["urls"] = sorted({*(new.get("urls") or []), *urls.get(key, ())})
                    if new != old:
                        _put(db, key, new)
                _forget(db, today)
    except (sqlite3.Error, OSError) as e:
        print(f"  ! couldn't save {paths.JOB_HISTORY.name}, the record of old scores "
              f"({e}). Your list is not affected", flush=True)


def _get(db, key: str) -> dict | None:
    row = db.execute("SELECT * FROM jobs WHERE key = ?", (key,)).fetchone()
    if row is None:
        return None
    job = {c: json.loads(row[c]) if c in AS_JSON and row[c] else row[c]
           for c in COLUMNS}
    return {**job, **json.loads(row["more"] or "{}")}


def _put(db, key: str, job: dict) -> None:
    more = {k: v for k, v in job.items() if k not in COLUMNS}
    values = [job.get(c) for c in COLUMNS] + [more or None]
    db.execute(f"INSERT OR REPLACE INTO jobs VALUES (?{', ?' * len(values)})",
               [key, *(json.dumps(v, ensure_ascii=False)
                       if isinstance(v, (dict, list)) else v for v in values)])


def _forget(db, today: str) -> None:
    """Drop what is older than score.history_days. 0 = keep everything."""
    days = settings.get_int("score", "history_days", 0, minimum=0)
    if days:
        oldest = datetime.strptime(today, "%Y-%m-%d") - timedelta(days=days)
        db.execute("DELETE FROM jobs WHERE date < ?", (oldest.strftime("%Y-%m-%d"),))


def _move_old(db) -> None:
    """Move a job_history.json from an earlier version in here, once. The file
    stays beside the new one as a backup."""
    old = paths.JOB_HISTORY_OLD
    if not old.exists():
        return
    try:
        jobs = json.loads(old.read_text(encoding="utf-8"))
        jobs = {k: j for k, j in jobs.items() if isinstance(j, dict)}
    except (ValueError, AttributeError):
        jobs = None
    with db:
        for key, job in (jobs or {}).items():
            here = _get(db, key)
            if here is None or str(job.get("date") or "") < str(here["date"] or ""):
                _put(db, key, job)
    # only after everything is safely in: a crash before this just moves it again
    backup, n = old.with_name(old.name + ".bak"), 1
    while backup.exists():
        n += 1
        backup = old.with_name(f"{old.name}.bak{n}")
    old.rename(backup)
    print(f"  {old.name} " + (f"couldn't be read, so nothing was moved. It is kept as "
                              f"{backup.name}" if jobs is None else
                              f"moved into {paths.JOB_HISTORY.name}: {len(jobs)} jobs. "
                              f"The old file is kept as {backup.name}"), flush=True)
