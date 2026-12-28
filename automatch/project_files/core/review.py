"""review.py: your own grade on each job, kept for good.

Each time the main list is ranked, the jobs you are about to apply to (the
builder's list + the wild card) and a few from below it are saved here WITH
their full posting text and every score they got. jobs.jsonl forgets a posting
once it leaves the listing window; this never does. So a job you graded can be
re-scored months later, which is how a scoring change gets checked against what
you actually think before it ships.

The jobs from below exist because grades on the apply list alone can show a bad
job ranked high, but never a good job the scorer left out. By default they are
the ranks right under the list (lower_pick), the ones a change would swap in.

Nothing in here talks to Discord: bot.py shows the buttons and calls in.

  output/review/offers/<date>.json   what was offered for grading that day
  output/review/labels.jsonl         one line per tap, never rewritten
                                     (a job can carry several reasons; the
                                     newest line for a job is the one that counts)
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import time
from collections import Counter
from datetime import datetime, timedelta

from . import paths, settings

GRADES = ("great", "ok", "bad")
# Not a grade: "I could not judge this one" (the posting was taken down, or the
# site would not load). Saved for good like a grade, so the job is never asked
# about again (Later only puts it off for the sitting), but it counts as
# nothing: no tally, no "best of the list", and nothing for tuning to read.
SKIP = "skip"
ANSWERS = (*GRADES, SKIP)
NO_REASON = "none"
# The role of a job offered from ANOTHER list (review.lists: your bridge lists),
# beside top / wild / lower. Such an entry also carries `lane`, its list's name.
LIST = "list"

# Why a job was only ok, or bad: button text -> the knob it points at. The knob
# names are what a later tuning step reads, so a reason is never just a comment.
# config.yaml review.reasons replaces the whole list (at most 9, Discord's rows).
DEFAULT_REASONS = {
    "Wrong field": "field",                  # your questions, search terms
    "Too senior / missing req": "seniority",  # level nudges, years + degree rules
    "Location": "distance",                  # distance nudge
    "Weak mission": "mission",               # a question like helps_people
    "Pay": "pay",                            # pay floor
    "Other": "other",                        # logged, no knob yet
}
DEFAULT_LOWER = 5            # jobs from below the apply list, graded only
DEFAULT_LOWER_PICK = "next"  # which ones: see lower_pick()
DEFAULT_BACKLOG_DAYS = 7     # how far back `!rate all` looks for ungraded jobs
DEFAULT_BEST_PICKS = 3       # "which were the best of this list": how many

# what is kept from the raw posting, beside its text: enough to re-score it
_POST_KEYS = ("site", "date_posted", "scraped_at", "is_remote", "job_url_direct",
              "company_url", "company_url_direct", "company_industry",
              "min_amount", "max_amount", "interval", "search_term", "job_type")


# ------------------------------------------------------------- settings ----
def enabled() -> bool:
    return settings.get_bool("review", "enabled", False)


def lower_sample() -> int:
    return settings.get_int("review", "lower_sample", DEFAULT_LOWER, minimum=0)


def lower_pick() -> str:
    """Which lower-ranked jobs are offered for grading (review.lower_pick):
    'next'   the ranks right under your apply list. These are the jobs a
             scoring change would swap in, so their grades say whether a
             change would have helped. Their real rank is shown.
    'spread' one from each band of the whole ranking, rank hidden (the first
             version: it mostly confirmed that far-down jobs are bad)."""
    v = str((settings.config().get("review") or {}).get("lower_pick") or "")
    v = v.strip().lower()
    return v if v in ("next", "spread") else DEFAULT_LOWER_PICK


def graded_lists() -> list[str]:
    """The other lists (lanes in profile.yaml) whose jobs are graded in the
    same review as the apply list, in the order their cards come up
    (review.lists). None by default: the main list only."""
    return [s.strip().lower() for s in settings.get_list("review", "lists", [])]


def backlog_days() -> int:
    return settings.get_int("review", "backlog_days", DEFAULT_BACKLOG_DAYS)


def best_picks() -> int:
    """How many jobs the closing "best of this list" question takes; 0 turns
    the question off. THE one reader: the dropdown, its wording and what is
    saved all follow it."""
    return settings.get_int("review", "best_picks", DEFAULT_BEST_PICKS,
                            minimum=0)


def reasons() -> list[tuple[str, str]]:
    """(button text, knob) in the order the buttons appear."""
    raw = (settings.config().get("review") or {}).get("reasons")
    if not isinstance(raw, dict) or not raw:
        raw = DEFAULT_REASONS
    out = []
    for label, knob in raw.items():
        knob = re.sub(r"[^a-z0-9_]+", "", str(knob or "").lower())
        if str(label).strip() and knob and knob != NO_REASON:
            out.append((str(label).strip()[:40], knob))
    return out[:9] or list(DEFAULT_REASONS.items())


def reason_label(knob: str | None) -> str:
    """The button text a saved knob came from ('' for none)."""
    return next((label for label, k in reasons() if k == knob), "") \
        if knob and knob != NO_REASON else ""


def reason_text(knobs) -> str:
    """Several saved knobs as one phrase: 'wrong field, too senior / missing
    req' ('' when there are none)."""
    return ", ".join(t.lower() for t in map(reason_label, knobs or []) if t)


# --------------------------------------------------------------- offers ----
def jid(url: str | None) -> str:
    """A short, stable id for a posting: what a button carries."""
    return hashlib.md5(str(url or "").encode()).hexdigest()[:12]


def _offer_path(date: str):
    return paths.REVIEW_OFFERS / f"{date}.json"


def _load_offer(date: str) -> dict:
    try:
        data = json.loads(_offer_path(date).read_text())
    except (OSError, ValueError):
        data = {}
    jobs = data.get("jobs") if isinstance(data, dict) else None
    return {"date": date, "jobs": jobs if isinstance(jobs, dict) else {}}


def _save_offer(date: str, jobs: dict) -> None:
    paths.REVIEW_OFFERS.mkdir(parents=True, exist_ok=True)
    paths.write_atomic(_offer_path(date), json.dumps(
        {"date": date, "saved": datetime.now().isoformat(timespec="seconds"),
         "jobs": jobs}, indent=1, ensure_ascii=False, default=str))


def _entry(row: dict, post: dict, role: str, total, date: str) -> dict:
    url = row.get("url") or ""
    return {
        "jid": jid(url), "url": url, "date": date,
        "role": role,                 # top | wild | lower
        "posted": False,              # True once the bot handed you its resume
        "rank": row.get("rank"), "ranked_in_list": total,
        "title": row.get("title") or "", "company": str(row.get("company") or ""),
        "location": row.get("location") or "", "level": row.get("level"),
        "years_required": row.get("years_required"), "miles": row.get("miles"),
        "day_to_day": row.get("day_to_day") or "",
        "description": post.get("description") or "",
        "posting": {k: post.get(k) for k in _POST_KEYS},
        # the whole score row as ranked: metrics, bonuses' inputs, rubric hash
        "row": {k: v for k, v in row.items() if k != "description"},
    }


def _spread(pool: list, k: int, date: str) -> list:
    """k jobs spread across a rank-ordered pool, one from each equal band, so
    the sample reaches the bottom of the ranking and not just #16-20. Seeded by
    the date: ranking the same list again the same day picks the same jobs."""
    if k <= 0 or not pool:
        return []
    if len(pool) <= k:
        return list(pool)
    rng = random.Random(f"automatch-review-{date}")
    size = len(pool) / k
    return [pool[min(len(pool) - 1, int((i + rng.random()) * size))]
            for i in range(k)]


def offer(top: list, ranked: list, raw: dict, date: str) -> int:
    """Called by rank.py for the main list. Saves the apply list (the builder's
    jobs + the wild card) and a spread of lower-ranked jobs, each with its full
    posting text. Returns how many are on file for the day.

    Ranking again the same day (a second scrape, `!score` after an edit)
    replaces the day's file with the new list, with three exceptions that are
    never dropped: a job you already graded, a job the bot already handed you a
    resume for (you may have applied), and lower-ranked jobs already picked."""
    if not enabled():
        return 0
    n = settings.build_top_n()
    total = len(ranked)
    graded = {j for j, s in state().items() if s.get("grade")}
    old = _load_offer(date)["jobs"]
    jobs: dict = {}
    apply = [r for r in top
             if r.get("wildcard") or (r.get("rank") or 10 ** 9) <= n]
    for r in apply:
        e = _entry(r, raw.get(r.get("url") or "", {}),
                   "wild" if r.get("wildcard") else "top", total, date)
        e["posted"] = bool((old.get(e["jid"]) or {}).get("posted"))
        jobs[e["jid"]] = e
    by_url = {r.get("url"): r for r in ranked}
    # lower-ranked jobs picked earlier today stay, so a re-rank after you
    # graded two of them doesn't hand you five new ones. A graded one keeps the
    # record it was graded on; one still waiting takes today's newest rank and
    # scores, so the number on its card is never left over from an earlier
    # ranking
    kept = []
    for e in old.values():
        if e.get("role") != "lower" or e["jid"] in jobs:
            continue
        if e["jid"] in graded:
            kept.append(e)
        elif e.get("url") in by_url:
            kept.append(_entry(by_url[e["url"]], raw.get(e["url"], {}), "lower",
                               total, date))
    for e in kept:
        jobs[e["jid"]] = e
    pool = [r for r in ranked
            if (r.get("rank") or 0) > n and not r.get("wildcard")
            and jid(r.get("url")) not in jobs
            and jid(r.get("url")) not in graded]
    want = max(0, lower_sample() - len(kept))
    # pool is in rank order, so its head is the ranks right under the list
    picked = pool[:want] if lower_pick() == "next" else _spread(pool, want, date)
    for r in picked:
        e = _entry(r, raw.get(r.get("url") or "", {}), "lower", total, date)
        jobs[e["jid"]] = e
    # graded, or already handed to you with a resume: stays on file (and keeps
    # its text) even though today's new list no longer has it
    for j, e in old.items():
        if j not in jobs and (j in graded or e.get("posted")):
            jobs[j] = e
    _save_offer(date, jobs)
    return len(jobs)


def offer_list(name: str, top: list, raw: dict, date: str) -> int:
    """Called by rank.py for a list named in review.lists, after the main list
    is offered: that list's jobs join the day's review, graded with the same
    buttons and reasons, after the apply list and the extra jobs. Returns how
    many of its jobs are on file for the day.

    Ranking again the same day swaps in the new list. A job you already graded
    stays as it was graded (offer() keeps those too)."""
    if not enabled() or name not in graded_lists():
        return 0
    graded = {j for j, s in state().items() if s.get("grade")}
    jobs = _load_offer(date)["jobs"]
    mine = lambda e: e.get("role") == LIST and e.get("lane") == name
    for j in [j for j, e in jobs.items() if mine(e) and j not in graded]:
        del jobs[j]
    for r in top:
        e = _entry(r, raw.get(r.get("url") or "", {}), LIST, len(top), date)
        if e["jid"] not in jobs:        # not graded earlier today
            e["lane"] = name
            jobs[e["jid"]] = e
    _save_offer(date, jobs)
    return sum(1 for e in jobs.values() if mine(e))


def posted(rows: list, date: str) -> None:
    """Called by the bot as it starts handing out the builder's resumes. Marks
    those jobs as handed to you, which is what keeps them gradable if the list
    is ranked again later that day. Any not on file yet is added from the row
    the bot already holds (its description joined in), which covers a list
    ranked before this feature existed."""
    if not enabled() or not date:
        return
    jobs = _load_offer(date)["jobs"]
    changed = False
    for r in rows:
        e = jobs.get(jid(r.get("url")))
        if e is None:
            e = _entry(r, {"description": r.get("description"),
                           "site": r.get("site")},
                       "wild" if r.get("wildcard") else "top", None, date)
            jobs[e["jid"]] = e
        if not e.get("posted"):
            e["posted"] = changed = True
    if changed:
        _save_offer(date, jobs)


def dates() -> list[str]:
    """Days with an offer on file, newest first."""
    if not paths.REVIEW_OFFERS.exists():
        return []
    return sorted((p.stem for p in paths.REVIEW_OFFERS.glob("*.json")
                   if re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.stem)), reverse=True)


def find(job_id: str) -> dict | None:
    """A job's saved record, from the newest day it was offered."""
    for d in dates():
        e = _load_offer(d)["jobs"].get(job_id)
        if e:
            return e
    return None


# --------------------------------------------------------------- labels ----
def _events() -> list:
    return list(paths.read_jsonl(paths.REVIEW_LABELS))


def _append(event: dict) -> None:
    paths.REVIEW_DIR.mkdir(parents=True, exist_ok=True)
    event = {"ts": datetime.now().isoformat(timespec="seconds"), **event}
    with paths.REVIEW_LABELS.open("a") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")
        f.flush()


def grade(job_id: str, value: str) -> None:
    """Save a grade, or SKIP. A new one replaces the old one and clears its
    reason, so a skipped job can still be graded later and a graded one skipped."""
    if value not in ANSWERS:
        raise ValueError(f"grade must be one of {ANSWERS}")
    e = find(job_id) or {}
    _append({"jid": job_id, "url": e.get("url"), "date": e.get("date"),
             "role": e.get("role"), "rank": e.get("rank"), "grade": value})


def reason(job_id: str, knobs) -> None:
    """Save why, for the job's current grade: every reason picked so far (knobs
    from reasons()), replacing what was saved before. [] means "no reason".
    Kept in the buttons' order whatever order they were tapped in."""
    order = [k for _, k in reasons()]
    if isinstance(knobs, str):          # one knob given bare
        knobs = [knobs]
    picked = {str(k) for k in knobs or [] if k and k != NO_REASON}
    picked = sorted(picked, key=lambda k: (order.index(k) if k in order
                                           else len(order), k))
    _append({"jid": job_id, "reasons": picked,
             "reason_labels": [reason_label(k) or None for k in picked]})


def best(date: str, job_ids: list) -> None:
    """Save the jobs picked as the best of a day's list ([] = skipped)."""
    _append({"date": date, "best": [str(j) for j in job_ids][:best_picks()]})


def state() -> dict:
    """job id -> {grade, reasons, ts}: the latest word on each graded job.
    `reasons` is None until the why question is answered, then a list of knobs
    ([] = "no reason"). `grade` is SKIP for a job that could not be judged:
    use real_grade() wherever only an actual verdict should count."""
    out: dict = {}
    for e in _events():
        j = e.get("jid")
        if not j:
            continue
        s = out.setdefault(j, {"grade": None, "reasons": None, "ts": None})
        if e.get("grade") in ANSWERS:
            s.update(grade=e["grade"], reasons=None, ts=e.get("ts"))
        elif "reasons" in e:
            s["reasons"] = [str(k) for k in e.get("reasons") or []]
        elif "reason" in e:     # a line from before several could be picked
            k = e.get("reason")
            s["reasons"] = [k] if k and k != NO_REASON else []
    return out


def real_grade(s: dict | None):
    """great / ok / bad, or None for a job that is ungraded or was skipped."""
    g = (s or {}).get("grade")
    return g if g in GRADES else None


def best_for(date: str):
    """The best-of-the-day picks for a date, or None if never answered."""
    picks = None
    for e in _events():
        if "best" in e and e.get("date") == date:
            picks = list(e.get("best") or [])
    return picks


# ---------------------------------------------------- what the bot asks ----
_ROLE_ORDER = {"top": 0, "wild": 1, "lower": 2, LIST: 3}


def _in_order(jobs: list) -> list:
    """Apply list in rank order, then the wild card, then the lower-ranked
    ones (by rank when they are the next ranks down, lower_pick 'next', else
    in an order that says nothing about where they ranked), then the other
    graded lists in config's order, each by its own rank."""
    by_rank = lower_pick() == "next"
    lists = graded_lists()

    def key(e: dict) -> tuple:
        role = e.get("role")
        lane = e.get("lane") if role == LIST else None
        return (_ROLE_ORDER.get(role, 9),
                lists.index(lane) if lane in lists else len(lists),
                (e.get("rank") or 0) if by_rank or role != "lower" else 0,
                e["jid"])
    return sorted(jobs, key=key)


def offered(date: str) -> list:
    return _in_order(list(_load_offer(date)["jobs"].values()))


def numbers(date: str) -> dict:
    """job id -> the number a job goes by in that day's review, so "the one I
    liked was #12" can be found again. The apply list keeps its rank, which is
    the number above its resume; the wild card is 🃏. The lower-ranked jobs
    show their real rank when they are the next ranks down (lower_pick
    'next'); picked as a spread, they carry on after the apply list (16-20)
    in the order their cards come up, which says nothing about where they
    really ranked. A job from another graded list goes by that list's name and
    its rank there ("ml 3")."""
    jobs = offered(date)
    real = lower_pick() == "next"
    out = {e["jid"]: "🃏" if e.get("role") == "wild" else str(e.get("rank") or "")
           for e in jobs if e.get("role") != LIST
           and (real or e.get("role") != "lower")}
    out.update({e["jid"]: f"{e.get('lane')} {e.get('rank')}"
                for e in jobs if e.get("role") == LIST})
    if not real:
        n = max([e.get("rank") or 0 for e in jobs if e.get("role") == "top"] or [0])
        for i, e in enumerate((e for e in jobs if e.get("role") == "lower"), 1):
            out[e["jid"]] = str(n + i)
    return out


def named(e: dict, no: str | None, title_max: int = 60) -> str:
    """'12. Title @ Company': a job with its review number in front."""
    lead = "" if not no else f"{no} " if not no.isdigit() else f"{no}. "
    return f"{lead}{e['title'][:title_max]} @ {e['company'][:30]}"


def pending(skip=(), day: str | None = None) -> list:
    """Offered jobs with no grade yet. One list's when `day` is given (what a
    normal review covers), otherwise every list inside the backlog window,
    newest first (`!rate all`). `skip` holds the ones put off this sitting."""
    st = state()
    cutoff = (datetime.now() - timedelta(days=backlog_days())).strftime("%Y-%m-%d")
    out, seen = [], set()
    for d in ([day] if day else dates()):
        if d < cutoff and not day:
            break
        for e in offered(d):
            j = e["jid"]
            if j in seen or j in skip or (st.get(j) or {}).get("grade"):
                continue
            seen.add(j)
            out.append(e)
    return out


def best_candidates(date: str) -> list:
    """That day's jobs graded great or ok: what 'best 3' is picked from. The
    main list's jobs only: 'best of the list' is about your apply list."""
    st = state()
    return [e for e in offered(date) if e.get("role") != LIST
            and (st.get(e["jid"]) or {}).get("grade") in ("great", "ok")][:25]


def card(e: dict, left: int | None = None, day: str | None = None) -> str:
    """One job as a review card. A lower-ranked job shows no rank and no score,
    so the grade is yours and not an echo of the scorer's: its number (16-20)
    only names it, see numbers(). `day` is the list being reviewed: a job from
    an older list says which one it came from."""
    head = "**rate this job**" + (f" · {left} left" if left else "")
    if day and e.get("date") and e["date"] != day:
        head += f" · from the {e['date']} list"
    if e.get("role") == "lower":
        head += (" · just under your apply list" if lower_pick() == "next" else
                 " · from lower in the ranking, not on your apply list")
        no = numbers(e.get("date") or "").get(e["jid"])
        name = (f"**{f'#{no} ' if no else ''}{e['title'][:80]} @ "
                f"{e['company'][:40]}**")
    elif e.get("role") == LIST:
        head += f" · from your {e.get('lane')} list"
        name = (f"**{e.get('lane')} #{e.get('rank')} {e['title'][:80]} @ "
                f"{e['company'][:40]}**")
    else:
        tag = "🃏" if e.get("role") == "wild" else f"#{e.get('rank')}"
        name = f"**{tag} {e['title'][:80]} @ {e['company'][:40]}**"
    if e.get("level"):
        name += f" ({e['level']})"
    facts = [str(e.get("location") or "").strip()]
    if e.get("years_required") is not None:
        facts.append(f"asks {e['years_required']} yrs")
    facts = " · ".join(f for f in facts if f)
    text = f"{head}\n{name}\n<{e.get('url')}>"
    if facts:
        text += f"\n{facts}"
    if e.get("day_to_day"):
        text += f"\n_{str(e['day_to_day'])[:300]}_"
    return text


def summary(date: str) -> str:
    """What a day's grades add up to, as a Discord message."""
    st = state()
    jobs = offered(date)
    if not jobs:
        return "nothing has been offered for rating yet"

    def tally(rows: list) -> str:
        c = Counter((st.get(e["jid"]) or {}).get("grade") or "not rated"
                    for e in rows)
        c["skipped"] = c.pop(SKIP, 0)
        return " · ".join(f"{k} {c[k]}"
                          for k in (*GRADES, "skipped", "not rated") if c[k])

    main = [e for e in jobs if e.get("role") not in ("lower", LIST)]
    low = [e for e in jobs if e.get("role") == "lower"]
    lines = [f"**review saved** (list of {date})",
             f"your apply list: {tally(main) or 'nothing rated'}"]
    if low:
        lines.append(f"lower-ranked sample: {tally(low)}")
        buried = [e for e in low
                  if (st.get(e["jid"]) or {}).get("grade") == "great"]
        if buried:
            lines.append("  great jobs the scorer ranked too low: " + "; ".join(
                f"{e['title'][:50]} (was #{e.get('rank')})" for e in buried))
    for name in graded_lists():         # the other lists graded in this review
        rows = [e for e in jobs if e.get("role") == LIST and e.get("lane") == name]
        if rows:
            lines.append(f"{name} list: {tally(rows)}")
    why = Counter(reason_label(k) for e in jobs
                  for k in (st.get(e["jid"]) or {}).get("reasons") or [])
    why.pop("", None)
    if why:
        lines.append("what held jobs back: " + ", ".join(
            f"{k.lower()} {v}" for k, v in why.most_common()))
    picks = best_for(date) or []
    nos = numbers(date)
    names = [named(e, nos.get(e["jid"]), 50) for e in jobs if e["jid"] in picks]
    if names:
        lines.append("best of the list: " + "; ".join(names))
    lines.append(f"grades on file, all days: "
                 f"{sum(1 for s in st.values() if real_grade(s))}")
    return "\n".join(lines)


def list_date(matches: dict) -> str:
    """The day a matches.json list was ranked (its `generated` stamp), which is
    the day its offer is filed under. Today when the stamp is missing."""
    stamp = str((matches or {}).get("generated") or "")[:10]
    return stamp if re.fullmatch(r"\d{4}-\d{2}-\d{2}", stamp) \
        else time.strftime("%Y-%m-%d")
