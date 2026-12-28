"""stats.py: the numbers for changing the scorer by hand.

Nothing here changes a ranking. Two jobs:

  snapshot()  each time the main list is ranked, the whole ranking is saved
              with every job's score parts (fit + each nudge), the settings in
              force and how many postings each search pulled. scores.jsonl
              forgets a posting once it leaves the listing window; this does
              not, so a changed number can later be tried against days you
              already graded.
              output/review/ranked/<date>.json (about 100 KB a day)

  report()    your grades (review.py) against what the scorer did: Greats per
              list, each search's pulled -> ranked -> on your list -> Great, and
              how the jobs of each major, level, distance, field and board were
              graded, beside the number config gives that group today.
              `!stats` in Discord.

There is no automatic tuning, on purpose: this is what you read before
editing a number in config.yaml yourself.
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timedelta

from . import degree, paths, profile, review, settings
from .paths import read_jsonl
from .score import LEVELS, UNSTATED

DEFAULT_DAYS = 14                      # how far back `!stats` looks
DEFAULT_BANDS = [5, 10, 15, 20, 25]    # miles: the report's distance groups
MESSAGE_ROOM = 1800                    # Discord cuts a message at 2000 characters

# the settings a ranking was made under: what replaying that day needs
_SETTINGS = ("cosine_weight", "startup_boost", "size_boost", "level_adjust", "distance_adjust",
             "title_adjust", "posting_adjust", "major_adjust")
# what is kept of each ranked job (no posting text: graded jobs keep theirs in
# output/review/offers/)
_JOB_KEYS = ("url", "title", "company", "site", "search_term", "scraped_at", "rank",
             "sort_score", "fit", "adj", "cosine", "vectors", "field",
             "coverage", "startup", "employees", "level", "years_required", "miles",
             "majors", "wild")


def source(search_term, site) -> str:
    """What found a posting: its search term, or the board in brackets for a
    source that records no term (Built In, Lever)."""
    return str(search_term or f"({site or 'unknown'})")


# ------------------------------------------------------------- snapshot ----
def _level_now(scfg: dict) -> dict:
    """Today's number for each level: config.yaml's own, or your level's."""
    if isinstance(scfg.get("level_adjust"), dict):
        return scfg["level_adjust"]
    try:
        d = profile.parse(paths.PROFILE.read_text(encoding="utf-8"))
        return profile.level_boosts(profile.read_level(d.get("level"))[0],
                                    profile.wants_interns(d))
    except (OSError, ValueError):
        return profile.level_boosts("")


def snapshot(ranked: list, raw: dict, scfg: dict, weights: dict, today: str) -> None:
    """Save the main list's whole ranking for the day. Ranking again the same
    day replaces the file. `pulled` counts the postings scraped TODAY per
    search, `judged` how many of those the AI scored."""
    new = [j for j in raw.values()
           if str(j.get("scraped_at") or "")[:10] == today]
    scored = {r.get("url") for r in read_jsonl(paths.SCORES)}
    found = lambda j: source(j.get("search_term"), j.get("site"))
    data = {
        "date": today, "saved": datetime.now().isoformat(timespec="seconds"),
        "settings": {**{k: scfg.get(k) for k in _SETTINGS}, "weights": weights},
        "pulled": dict(Counter(found(j) for j in new)),
        "judged": dict(Counter(found(j) for j in new
                               if j.get("job_url") in scored)),
        "jobs": [{**{k: r.get(k) for k in _JOB_KEYS},
                  "wildcard": bool(r.get("wildcard"))} for r in ranked]}
    paths.REVIEW_RANKED.mkdir(parents=True, exist_ok=True)
    paths.write_atomic(paths.REVIEW_RANKED / f"{today}.json",
                       json.dumps(data, ensure_ascii=False, default=str))


def _snapshot(date: str) -> dict | None:
    try:
        data = json.loads((paths.REVIEW_RANKED / f"{date}.json").read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


# --------------------------------------------------------------- report ----
def _bands() -> list[float]:
    try:
        out = sorted(float(x) for x in settings.get_list(
            "stats", "distance_bands", []))
    except ValueError:
        out = []
    return out or DEFAULT_BANDS


def _band(miles, bands: list) -> str:
    if miles is None:
        return "no city / remote"
    lo = 0.0
    for hi in bands:
        if miles < hi:
            return f"{lo:g} to {hi:g} mi"
        lo = hi
    return f"{lo:g} mi and over"


def _grid(heads: list, rows: list) -> str:
    """Rows as an aligned text table: first column left, the rest right."""
    cells = [[str(c) for c in r] for r in [heads] + rows]
    wide = [max(len(r[i]) for r in cells) for i in range(len(heads))]
    return "\n".join(
        "  ".join(c.ljust(wide[i]) if i == 0 else c.rjust(wide[i])
                  for i, c in enumerate(r)).rstrip() for r in cells)


def _block(title: str, heads: list, rows: list, note: str = "") -> str:
    """A titled table as one Discord message part. Rows are dropped from the
    bottom (and counted) if the table would not fit in a message."""
    rows, cut = list(rows), 0
    head = f"**{title}**" + (f" ({note})" if note else "")
    while True:
        more = [[f"... {cut} more"] + [""] * (len(heads) - 1)] if cut else []
        text = f"{head}\n```\n{_grid(heads, rows + more)}\n```"
        if len(text) <= MESSAGE_ROOM or not rows:
            return text
        rows.pop()
        cut += 1


def _tally(jobs: list) -> list:
    """[graded, great, ok, bad, share great] for a group of jobs."""
    c = Counter(j["grade"] for j in jobs)
    n = sum(c[g] for g in review.GRADES)
    return [n, c["great"], c["ok"], c["bad"],
            f"{100 * c['great'] / n:.0f}%" if n else "-"]


def _by(title: str, jobs: list, labels, order=None, now=None,
        first: str = "") -> str:
    """One table: how the jobs of each group were graded. `labels(job)` gives
    the groups a job counts under (a posting can name several majors); `now`
    is the number config gives each group today, shown beside it."""
    groups: dict = {}
    for j in jobs:
        for lab in labels(j):
            groups.setdefault(str(lab), []).append(j)
    keys = sorted(groups, key=lambda k: (order.index(k) if order and k in order
                                         else len(order or []), -len(groups[k]), k))
    heads = [first or title, "graded", "great", "ok", "bad", "great %"]
    rows = [[k] + _tally(groups[k]) for k in keys]
    if now is not None:
        heads.append("now")
        for k, r in zip(keys, rows):
            v = now.get(k)
            r.append("" if v is None else f"{float(v):+.3g}" if float(v) else "0")
    return _block(title, heads, rows)


def _num(row) -> float | None:
    """A major's number from its config row; None if it is not a number."""
    try:
        return float((row or {}).get("adjust") or 0.0)
    except (TypeError, ValueError, AttributeError):
        return None


def report(days: int | None = None) -> list[str]:
    """The report as Discord messages. `days` back from today (config
    stats.days when not given); 0 = everything on file."""
    days = settings.get_int("stats", "days", DEFAULT_DAYS) if days is None else days
    dates = sorted(review.dates())
    if days:
        cut = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
        dates = [d for d in dates if d >= cut]
    st = review.state()
    scfg = settings.config().get("score") or {}
    madj = scfg.get("major_adjust") if isinstance(scfg.get("major_adjust"), dict) else {}
    jobs = []
    for d in dates:
        for e in review.offered(d):
            row, post = e.get("row") or {}, e.get("posting") or {}
            jobs.append({
                "date": d, "role": e.get("role"), "url": e.get("url"),
                "lane": e.get("lane"),
                "grade": (st.get(e["jid"]) or {}).get("grade"),
                "source": source(post.get("search_term") or row.get("search_term"),
                                 post.get("site") or row.get("site")),
                "level": row.get("level") or e.get("level") or UNSTATED,
                "miles": row.get("miles"), "startup": bool(row.get("startup")),
                "field": row.get("field") or "(none)",
                "site": post.get("site") or row.get("site") or "(unknown)",
                # read again from the saved posting, so an edit to the majors'
                # words in config applies to every graded day
                "majors": degree.majors(e.get("description"), madj)})
    graded = [j for j in jobs if j["grade"] in review.GRADES]
    if not graded:
        return ["no grades in that window yet: grade a list with the buttons "
                "under each resume (or `!rate`), then `!stats`"]
    top = [j for j in graded if j["role"] == "top"]
    span = "everything on file" if not days else f"last {days} days"
    parts = [f"**automatch stats** · {span} · {len(dates)} lists · "
             f"{len(graded)} grades. Tables count the jobs on your apply list "
             "unless they say otherwise. `!stats 30` or `!stats all` for more."]

    # 1. the scoreboard: is the list getting better
    rows = []
    for d in dates:
        day = [j for j in jobs if j["date"] == d]
        mine = [j for j in day if j["role"] == "top"]
        c = Counter(j["grade"] for j in mine)
        under = Counter(j["grade"] for j in day if j["role"] == "lower")
        rows.append([f"{d[5:]} {datetime.strptime(d, '%Y-%m-%d'):%a}", c["great"],
                     c["ok"], c["bad"], c[review.SKIP] or "",
                     sum(1 for j in mine if not j["grade"]) or "",
                     f"{under['great']}/{under['ok']}/{under['bad']}"])
    rows.append(["all"] + _tally(top)[1:4] + ["", "", ""])
    parts.append(_block("your lists", ["day", "great", "ok", "bad", "skip",
                                       "ungraded", "under the list g/o/b"], rows))
    # the other lists you grade (config review.lists): your bridge lists
    others = [j for j in graded if j["role"] == review.LIST]
    if others:
        parts.append(_by("your other lists", others, lambda j: [j["lane"]],
                         order=review.graded_lists(), first="list"))

    # 2. each search: how the jobs it put on your list were graded
    listed = [j for j in jobs if j["role"] == "top"]
    parts.append(_by("search that found the job", top, lambda j: [j["source"]],
                     first="search"))

    # 3. the funnel, for days whose whole ranking was saved: what each search
    #    pulled that day, how much of it was judged and ranked, what reached
    #    the list. Shows which searches earn their scrape time.
    snaps = {d: s for d in dates if (s := _snapshot(d))}
    if snaps:
        pulled, judged, ranked = Counter(), Counter(), Counter()
        for d, s in snaps.items():
            pulled.update(s.get("pulled") or {})
            judged.update(s.get("judged") or {})
            ranked.update(source(r.get("search_term"), r.get("site"))
                          for r in s.get("jobs") or []
                          if str(r.get("scraped_at") or "")[:10] == d)
        on = Counter(j["source"] for j in listed if j["date"] in snaps)
        great = Counter(j["source"] for j in listed
                        if j["date"] in snaps and j["grade"] == "great")
        names = sorted({k for k in pulled if ranked[k] or on[k]} | set(on),
                       key=lambda k: (-pulled[k], k))
        parts.append(_block(
            "what each search pulled",
            ["search", "pulled", "judged", "ranked", "on list", "great"],
            [[k, pulled[k], judged[k], ranked[k], on[k], great[k]] for k in names],
            f"new postings on the {len(snaps)} of {len(dates)} days with a saved "
            "ranking; saved with every run"))

    # 4. how each group's jobs were graded, beside today's number for it
    bands = _bands()
    band_order = [_band(b - 0.01, bands) for b in bands] + \
        [_band(bands[-1], bands), _band(None, bands)]
    tables = [
        _by("major named in the posting", top,
            lambda j: j["majors"] or ["(none named)"],
            now={k: _num(v) for k, v in madj.items()}, first="major"),
        _by("level", top, lambda j: [j["level"]], order=[*LEVELS, UNSTATED],
            now=_level_now(scfg)),
        _by("distance", top, lambda j: [_band(j["miles"], bands)],
            order=band_order),
        _by("startup flag", top, lambda j: ["startup" if j["startup"] else
                                            "not a startup"], first="flag"),
        _by("field the AI gave it", top, lambda j: [j["field"]], first="field"),
        _by("board", top, lambda j: [j["site"]]),
    ]
    part = ""
    for t in tables:            # as many tables per message as fit
        if part and len(part) + len(t) + 1 > MESSAGE_ROOM:
            parts.append(part)
            part = ""
        part = f"{part}\n{t}" if part else t
    if part:
        parts.append(part)
    return parts
