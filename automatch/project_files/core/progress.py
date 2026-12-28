"""progress.py: where a run is right now, for the bot's `!now`.

Bookkeeping only: the scrape and the scorer report in, `!now` reads it out as
one short line, so you can tell from Discord how long the PC stays busy.
Nothing here changes what a run does.

  scoring   knows its total up front, so it reports done / total, how many
            are left, and the time left at the pace of this run so far.
  scraping  has no total (nobody knows how many postings a board holds), so
            it reports which search it is on and takes its time left from
            how long your last few scrapes took (output/logs/runs.jsonl).
"""
from __future__ import annotations

import json
import statistics
import time

from . import paths

RECENT_RUNS = 5        # how many past scrapes the time estimate is drawn from

_s: dict = {"stage": ""}


def start(stage: str, **info) -> None:
    """Enter a stage: scraping, scoring, ranking or building."""
    _s.clear()
    _s.update(stage=stage, t0=time.monotonic(), **info)


def update(**info) -> None:
    _s.update(info)


def get(key: str, default=None):
    return _s.get(key, default)


def finish() -> None:
    _s.clear()
    _s["stage"] = ""


def span(sec) -> str:
    """'about 1h 25m', 'about 12m', 'under a minute'."""
    sec = max(0.0, float(sec))
    if sec < 60:
        return "under a minute"
    m = int(round(sec / 60))
    return f"about {m // 60}h {m % 60:02d}m" if m >= 60 else f"about {m}m"


def _past_runs() -> list:
    try:
        lines = (paths.LOGS / "runs.jsonl").read_text().splitlines()[-40:]
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def usual_scrape_secs() -> float | None:
    """How long a scrape usually takes: the middle one of your last few
    finished runs. None before the first finished run."""
    took = [sum(float(s.get("secs") or 0) for s in r["sources"])
            for r in _past_runs()
            if r.get("what") == "run" and r.get("ended") == "ok"
            and r.get("sources")]
    took = [t for t in took if t > 0][-RECENT_RUNS:]
    return statistics.median(took) if took else None


def scoring_line(done: int, total: int, eta) -> str:
    """'scoring 40/212 (19%), 172 left, about 1h 25m'. The same numbers the
    terminal prints, so the two can't disagree."""
    pct = round(100 * done / total) if total else 100
    left = total - done
    when = span(eta) if eta is not None else "time left unknown until the " \
        "first job is done"
    return f"scoring {done}/{total} ({pct}%), {left} left, {when}"


def text() -> str:
    """One short message for `!now`."""
    st = _s.get("stage")
    if st == "scoring":
        total = int(_s.get("total") or 0)
        if not total:
            return "scoring: nothing new to score, finishing up"
        if _s.get("phase") == "company":
            return (f"about to score {total} jobs: looking up company "
                    f"backgrounds first ({_s.get('i', 0)}/{_s.get('n', 0)})")
        return scoring_line(int(_s.get("done") or 0), total, _s.get("eta"))
    if st == "scraping":
        bits = [f"scraping {_s.get('source') or 'job boards'}"]
        if _s.get("terms"):
            bits.append(f"search {_s.get('term', 0)} of {_s['terms']}")
        bits.append(f"{int(_s.get('found') or 0)} new so far")
        usual, gone = usual_scrape_secs(), time.monotonic() - _s["t0"]
        if usual is None:
            bits.append("no time estimate yet (it learns from finished runs)")
        elif gone < usual:
            pct = round(100 * gone / usual)
            bits.append(f"{pct}% of a usual scrape, {span(usual - gone)} left")
        else:
            bits.append("running longer than usual, should finish soon")
        return ", ".join(bits) + ". scoring comes after"
    if st == "ranking":
        return "ranking the scored jobs: a few seconds left"
    if st == "building":
        return (f"resume builder: job {_s.get('done', 0)} of "
                f"{_s.get('total', 0)}. it waits on your answers, the PC is "
                "not busy")
    runs = _past_runs()
    if runs:
        r = runs[-1]
        return ("nothing is running. the last run started "
                f"{r.get('started', '?')} and took "
                f"{span(r.get('secs') or 0).removeprefix('about ')}")
    return "nothing is running"
