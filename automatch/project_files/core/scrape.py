"""scrape.py: pull job postings via JobSpy into output/jobs.jsonl.

Deliberately simple: one JSONL file of raw postings + a seen.json so
re-runs only add NEW jobs.
"""
from __future__ import annotations

import functools
import hashlib
import json
import math
import os
import re
import time

from jobspy import scrape_jobs
import pandas as pd

from . import paths, profile, progress, timing
from .sources import linkedin
from .text import word_match  # noqa: F401  (the lists and sources take it from here)

# most results per search and board: everything (LinkedIn stops at 1000 itself). How
# many are kept is the user's max_jobs and nothing else
RESULTS_ALL = 1000


# pay periods -> multiplier to a yearly figure (40h weeks for hourly)
PER_YEAR = {"yearly": 1, "monthly": 12, "weekly": 52, "daily": 260, "hourly": 2080}


# JobSpy gives LinkedIn's currency as its first character
_SIGN_CODES = {"$": "USD", "£": "GBP", "€": "EUR", "₹": "INR", "¥": "JPY", "C": "CAD",
               "A": "AUD"}

_MONEY = r"\$\s?(\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)\s?([kK])?"
_PAY_RANGE = re.compile(_MONEY + r"\s*(?:-|–|—|to|and)\s*" + _MONEY, re.I)
_PAY_ONE = re.compile(_MONEY)
_PER_HOUR = re.compile(r"^\s*(?:/|per|an|a)?\s*(?:hr\b|hour)", re.I)
_PER_YEAR = re.compile(r"^\s*(?:/|per|an|a)\s*(?:yr\b|year|annum)", re.I)
# money near these words is not base pay
_EXTRAS = (r"bonus|sign[- ]?on|stipend|tuition|reimburs|401|referral|"
                      r"relocation|retention|allowance|million|billion|revenue|"
                      r"funding|raised|assets|commission|insurance|deductible|"
                      r"differential|overtime")
_NOT_PAY = re.compile(_EXTRAS + r"|per month|monthly", re.I)

# Pay outside the dollar-sized countries ("15,00€ - 18,00€ pro Stunde",
# "₹25,000.00 - ₹40,000.00 per month"). No size tells a year from a month there,
# so it only counts when it names its period and a word for pay comes before it.
# Indeed writes such a line in the language of the country.
_NUM = r"\d{1,3}(?:[.,\u00a0\u202f ]\d{2,3})*(?:[.,]\d{1,2})?(?!\d)|\d+(?:[.,]\d{1,2})?"
_PERIODS = (("hourly", r"hours?|hr|h|stunde|heure|hora|ora|uur"),
            ("daily", r"day|tag|jour|d[ií]a|giorno|dag"),
            ("weekly", r"week|woche|semaine|semana|settimana"),
            ("monthly", r"month|monat|mois|m[eê]s|mese|maand"),
            ("yearly", r"year|yr|annum|jahr|an|a[ñn]o|anno|jaar"))
_PAY_WORD = re.compile(r"pay|salar|wage|compensation|ctc|gehalt|lohn|vergütung|"
                       r"rémunération|sueldo|retribu|pagamento", re.I)


@functools.lru_cache(maxsize=None)
def _local_pay(code: str) -> re.Pattern:
    mark = "(?:" + "|".join(re.escape(x) for x in {profile.sign(code), code}) + ")"
    one = rf"(?:{mark}\s?({_NUM})|({_NUM})\s?{mark})"
    return re.compile(
        rf"{one}(?:\s*(?:-|–|—|to|bis|à|a|y|e|and|und)\s*(?:{mark}\s?)?({_NUM})"
        rf"(?:\s?{mark})?)?\s*(?:gross|brutto|bruto|bruts?)?\s*"
        r"(?:/|per|pro|par|por|al|la|an?)\s*(?:"
        + "|".join(rf"(?P<{k}>{words})" for k, words in _PERIODS) + r")\b", re.I)


def _local_pays(text: str, code: str) -> list:
    found = []
    for m in _local_pay(code).finditer(text):
        before = text[max(0, m.start() - 45):m.start()]
        # a bonus named on the line above ("* Annual bonus") is not this amount
        line = before.rsplit("\n", 1)[-1]
        if not _PAY_WORD.search(before) or re.search(
                _EXTRAS, line if re.search(r"\w", line) else before, re.I):
            continue
        try:
            lo, hi = (profile.amount(re.sub(r"[\u00a0\u202f ]", "", x)) for x in
                      (m[1] or m[2], m[3] or m[1] or m[2]))
        except ValueError:
            continue
        period = next(k for k, _ in _PERIODS if m[k])
        if 0 < lo <= hi:
            found.append((lo * PER_YEAR[period], hi * PER_YEAR[period],
                          period in ("hourly", "daily")))
    return found


def _amount(num: str, k: str | None) -> float:
    return float(num.replace(",", "")) * (1000 if k else 1)


def _not_pay(text: str, m: re.Match) -> bool:
    """The words around this amount say it is a bonus, an allowance or the like. What
    is added on top of it doesn't count: "$28 - $50/hour + overtime" is base pay."""
    after = re.split(r"\+|&|\bplus\b|\band\b", text[m.end():m.end() + 30], maxsplit=1)[0]
    return bool(_NOT_PAY.search(text[max(0, m.start() - 70):m.end()] + after))


def _pays(desc: str | None, country: str = "USA") -> list:
    """[(yearly low, yearly high, paid by the hour?)] from the words of a
    posting, for the 87% with no structured pay. Only what clearly reads as base
    pay counts: a yearly-sized amount in a range, or an amount that says it is
    hourly. In the currency of `country`; any other is left alone."""
    text = (desc or "").replace("\\", "")      # JobSpy escapes: $65\,500
    code = profile.currency(country)
    if country not in profile.USUAL_SIZES:
        return _local_pays(text, code)
    if profile.sign(code) != "$":               # £ and € are written the same way
        text = text.replace("$", "¤").replace(profile.sign(code), "$")
    found = []
    for m in _PAY_RANGE.finditer(text):
        if _not_pay(text, m):
            continue
        lo, hi = _amount(m[1], m[2]), _amount(m[3], m[4])
        if m[4] and not m[2] and lo < 1000:    # "$90-120k"
            lo *= 1000
        if 20000 <= lo <= hi <= 600000:
            found.append((lo, hi, False))
        elif 7 <= lo <= hi <= 150 and re.search(
                r"hour|/\s*hr\b", text[max(0, m.start() - 60):m.end() + 14], re.I):
            found.append((lo * 2080, hi * 2080, True))
    if not found:
        for m in _PAY_ONE.finditer(text):
            if _not_pay(text, m):
                continue
            val, after = _amount(m[1], m[2]), text[m.end():m.end() + 14]
            if 7 <= val <= 150 and _PER_HOUR.search(after):
                found.append((val * 2080, val * 2080, True))
            elif 20000 <= val <= 600000 and _PER_YEAR.search(after):
                found.append((val, val, False))
    return found


def pay_from_text(desc: str | None, country: str = "USA") -> tuple[float, float] | None:
    """Yearly (low, high) from the words of a posting. Several ranges (by city
    or level) give the HIGHEST, so a misread leans toward keeping a job."""
    return max(((lo, hi) for lo, hi, _ in _pays(desc, country)), key=sum, default=None)


_HOURLY_JOB = re.compile(r"\bstatus\W{0,8}non[- ]?exempt|\bpaid (?:hourly|by the hour)|"
                         r"\b(?:is|this|an) (?:an )?hourly (?:position|role|job)\b", re.I)
_COMMISSION_JOB = re.compile(r"\bcommission[- ]only\b|\b100 ?% commission\b|"
                             r"\bstraight commission\b|\bonly commission\b", re.I)
_NOT_THAT = re.compile(r"\b(?:not|no|never|isn.t|without)\b[^.!?\n]{0,20}$", re.I)


def not_salaried(job: dict, country: str = "USA") -> bool:
    """The posting says it pays by the hour, by the day or by commission only.
    One that gives a yearly amount too, or doesn't say, is False (kept)."""
    title = str(job.get("title") or "")
    text = (job.get("description") or "").replace("\\", "")
    if any(not _NOT_THAT.search(text[max(0, m.start() - 30):m.start()])
           for m in _COMMISSION_JOB.finditer(text)):
        return True
    unit = str(job.get("interval") or "").lower()
    if unit in PER_YEAR:
        return unit in ("hourly", "daily")
    pays = _pays(text, country)
    if pays:
        return all(hourly for *_, hourly in pays)
    return bool(re.search(r"(?i)\bhourly\b", title) or _HOURLY_JOB.search(text))


def salary_bounds(job: dict, country: str = "USA") -> tuple[float, float] | None:
    """A posting's pay as yearly (low, high) in the currency of `country` (pay in
    another one can't be compared, so it is None): the board's structured fields,
    else what the posting's text says. None when neither gives anything usable
    ($0 placeholders, unknown pay period): when in doubt the job is NOT
    salary-filtered."""
    vals = []
    for v in (job.get("min_amount"), job.get("max_amount")):
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if not math.isnan(f) and f > 0:
            vals.append(f)
    mult = PER_YEAR.get(str(job.get("interval") or "").lower())
    if not vals or mult is None:
        return pay_from_text(job.get("description"), country)
    code = _SIGN_CODES.get(str(job.get("currency") or ""), job.get("currency"))
    if code and str(code).upper() != profile.currency(country):
        return None
    return min(vals) * mult, max(vals) * mult


def under_floor(job: dict, floor, country: str = "USA") -> bool:
    """The posting LISTS pay and its midpoint is under the yearly floor.
    Unlisted pay is never under (kept). One rule for score (skip judging)
    and rank (drop), so the two can never disagree."""
    if floor is None:
        return False
    b = salary_bounds(job, country)
    return b is not None and (b[0] + b[1]) / 2 < float(floor)


def excluded(job: dict, words) -> bool:
    """An exclude word in title + company + industry (never the
    description: 'aws' drops AWS the employer, not every posting that
    lists AWS as a skill)."""
    blob = " ".join(str(job.get(k) or "") for k in
                    ("title", "company", "company_industry"))
    return any(word_match(str(x).lower(), blob) for x in words or [])


def terms_for(cfg: dict, board: str) -> list[str]:
    """The search terms one board should run. A lane with `boards: jobspy`
    (most bridge lists) keeps its terms off the tech boards: Built
    In and Work at a Startup return nothing useful for 'Line Cook' and Built
    In pays a Cloudflare delay per page to find that out."""
    skip = set(cfg["scrape"].get("jobspy_only") or [])
    terms = [str(t) for t in (cfg["scrape"].get("search_terms") or [])
             if str(t).strip()]
    return terms if board == "jobspy" else \
        [t for t in terms if t.lower() not in skip]


def too_old(job: dict, hours_old: int) -> bool:
    """Boards leak stale postings past their own date filter; re-check.
    Day granularity, counted from 23:59 of the posted day (lenient).
    Postings with no date age from the day WE first scraped them, so
    undated jobs can't live in the rankings forever."""
    dp = job.get("date_posted") or job.get("scraped_at")
    if not dp:
        return False
    try:
        posted_eod = time.mktime(time.strptime(str(dp)[:10], "%Y-%m-%d")) + 86399
    except ValueError:
        return False
    return (time.time() - posted_eod) > hours_old * 3600


def dedupe_key(row: dict, *, loose: bool = True) -> tuple[str, str]:
    """The same posting listed on several boards has different URLs;
    normalized title + company identifies the content. rank uses the
    LOOSE form (company first word, so 'Acme' == 'Acme Corp') to collapse
    display duplicates, keeping the best-scoring copy. score uses the
    STRICT form (full company) so a coincidental title match between two
    real companies ('Engineer' at Apex Staffing vs Apex Energy) never
    blocks a judgment."""
    comp = str(row.get("company") or "").lower()
    if loose:
        return (re.sub(r"[^a-z0-9]+", "", str(row.get("title") or "").lower()),
                (comp.split() or [""])[0])
    city = str(row.get("location") or "").split(",")[0]
    return (re.sub(r"[^a-z0-9]+", "", str(row.get("title") or "").lower()),
            re.sub(r"[^a-z0-9]+", "", comp),
            re.sub(r"[^a-z0-9]+", "", city.lower()))


def desc_fingerprint(text: str, *, min_len: int = 400) -> str | None:
    """A CONTENT key that collapses the same posting cross-listed under a
    different title, which the title+company key misses: 'Data Scientist'
    and 'Associate Data Scientist' at one employer are often the identical
    posting. Matches on the FULL normalized body, never a prefix: two
    genuinely different roles at one employer routinely share a company
    boilerplate intro (e.g. Crusoe's Manufacturing vs Electrical Engineer
    share ~1100 chars, then diverge) and must NOT be folded together.
    Returns None for short/empty bodies so description-less jobs never
    collapse into one another."""
    norm = re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()
    if len(norm) < min_len:
        return None
    return hashlib.md5(norm.encode()).hexdigest()


def prune(hours_old: int) -> None:
    """Each new scrape clears rows older than the user's listing-age
    window from jobs.jsonl and scores.jsonl so they never grow forever
    (they couldn't rank anymore anyway). seen.json is deliberately KEPT:
    a cleared URL must never be re-scraped (and re-scored) if a board
    serves it again."""
    keep_h = int(hours_old or 0)
    if keep_h <= 0:        # no window configured: never wipe everything
        return
    for path in (paths.JOBS, paths.SCORES):
        if not path.exists():
            continue
        rows = list(paths.read_jsonl(path))
        kept = [r for r in rows if not too_old(r, keep_h)]
        if len(kept) == len(rows):
            continue
        tmp = path.with_suffix(".tmp")
        with tmp.open("w") as f:
            for r in kept:
                f.write(json.dumps(r, default=str, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(path)
        print(f"  cleared {len(rows) - len(kept)} rows older than {keep_h}h "
              f"from {path.name}", flush=True)


def budget(cfg: dict) -> float:
    """Jobs still allowed THIS RUN, across every source.

    max_jobs is a total for the run, not an allowance each source gets to
    spend again: main.py/bot.py write what is left back into the config before
    calling the next source, so every source reads its remaining share from
    here. Blank = no limit (infinity); 0 = used up."""
    left = cfg["scrape"].get("max_jobs")
    return math.inf if left in (None, "", math.inf) else int(left)


def run(cfg: dict, results_override: int | None = None,
        should_cancel=None) -> int:
    from .score import entry_gate       # (score imports this module)
    above_entry = entry_gate(cfg)
    scfg = cfg["scrape"]
    cap = budget(cfg)
    hours_old = scfg.get("hours_old", 72)
    prune(int(hours_old or 0))
    seen = paths.load_seen()
    excludes = [str(x).lower() for x in scfg.get("exclude") or []]
    terms = scfg["search_terms"]
    written = 0
    # raw rows each board returned, before filtering. A board that returns
    # NOTHING all run is almost always a broken connector, not a board with no
    # matching jobs, but JobSpy reports both as an empty frame. Without this
    # tally the failure is invisible: Google sat in `sites` for months
    # returning 0 rows because its scraper could no longer find the cursor in
    # Google's markup, and nothing ever said so.
    per_site: dict = {}
    # troubleshooting tallies for the whole JobSpy pass (see core/timing.py)
    tot = {"got": 0, "seen": 0, "excluded": 0, "old": 0, "empty": 0}
    sites = scfg.get("sites")               # [] = neither, only the other sources
    sites = ["indeed"] if sites is None else [str(s) for s in sites]
    other_boards = [s for s in sites if s != "linkedin"]
    # LinkedIn is paged here because JobSpy's own paging skips most results
    li = linkedin.Pager(scfg, hours_old, seen, lambda job: above_entry(job)
                        or excluded(job, scfg.get("exclude"))) \
        if "linkedin" in sites else None
    per_term = int(scfg.get("results_per_term") or RESULTS_ALL)
    t_all = time.monotonic()
    found_before = int(progress.get("found") or 0)    # by earlier sources

    # every search gets an even share of what is left of max_jobs, or the first
    # title would use it all up and a bridge list would never be searched. What
    # a search finds beyond its share waits here, and is used at the end if the
    # others left room
    spare = []

    with paths.JOBS.open("a") as out:
        def keep(job):
            nonlocal written
            seen.add(job["job_url"])
            out.write(json.dumps(job, default=str, ensure_ascii=False) + "\n")
            written += 1
            print(f"  + {job.get('title', '?')} @ {job.get('company', '')}",
                  flush=True)

        for i, term in enumerate(terms):
            progress.update(term=i + 1, terms=len(terms),
                            found=found_before + written)
            # cooperative pause (Discord !pause): every finished term is
            # already fsync'd, so bailing here loses nothing
            if should_cancel and should_cancel():
                print("=== paused; finished search terms are saved ===",
                      flush=True)
                break
            if written >= cap:
                print(f"=== max_jobs cap ({cap}) reached; stopping ===", flush=True)
                break
            share = cap if cap == math.inf else \
                written + math.ceil((cap - written) / (len(terms) - i))
            n_spare = len(spare)
            results = results_override or per_term
            if i and scfg.get("request_delay_seconds"):
                timing.sleep(scfg["request_delay_seconds"])
            print(f"=== scraping {i + 1}/{len(terms)}: {term} ===", flush=True)
            t_term = time.monotonic()
            n_seen = n_excl = n_old = n_empty = n_above = 0
            written_before = written
            frames = []
            if other_boards:
                try:
                    frames.append(scrape_jobs(
                        site_name=other_boards,
                        search_term=term,
                        location=scfg.get("location", ""),
                        distance=scfg.get("radius_miles", 25),
                        hours_old=hours_old,
                        results_wanted=results,
                        country_indeed=scfg.get("country_indeed", "USA"),
                    ))
                except Exception as e:
                    print(f"  scrape failed for '{term}': {e}", flush=True)
            if li:
                # LinkedIn is slow, page by page: enough = all the room that is left
                frames.append(li.search(term, results, should_cancel, cap - written))
            frames = [f for f in frames if f is not None and len(f)]
            # the time below is for all boards together
            t_fetch = time.monotonic() - t_term
            if not frames:
                timing.phase(f"jobspy {i + 1}/{len(terms)} {term!r}", t_term,
                             f"limit {results}/board, boards returned 0")
                continue
            df = pd.concat(frames, ignore_index=True)
            tot["got"] += len(df)
            df = df.where(pd.notnull(df), None)
            term_site: dict = {}
            if "site" in df.columns:
                for s in df["site"].tolist():
                    per_site[str(s)] = per_site.get(str(s), 0) + 1
                    term_site[str(s)] = term_site.get(str(s), 0) + 1
            for _, row in df.iterrows():
                job = {k: (None if isinstance(v, float) and math.isnan(v)
                           else v) for k, v in row.to_dict().items()}
                job["scraped_at"] = time.strftime("%Y-%m-%d")
                # which search found it: score.py drops what a lane's search
                # dragged in that fits no lane (a board answers 'Prep Cook'
                # with cashier and stocking jobs)
                job["search_term"] = term
                url = job.get("job_url") or ""
                # exclusions match job class OR employer: title + company +
                # industry ("construction" kills a construction firm's
                # Project Engineer posting, "amazon" kills all of Amazon's).
                # Deliberately NOT the description: an exclude like "aws" is
                # meant to drop AWS-the-employer, not every AI/ML posting that
                # happens to mention AWS as a skill.
                blob = " ".join(str(job.get(k) or "") for k in
                                ("title", "company", "company_industry"))
                if not url or url in seen:
                    n_seen += 1
                    continue
                if any(word_match(x, blob) for x in excludes):
                    n_excl += 1
                    continue
                if above_entry(job):
                    n_above += 1
                    continue
                if too_old(job, hours_old):
                    n_old += 1
                    continue
                if li and job.get("site") == "linkedin" and not li.usable(job):
                    n_empty += 1
                    continue
                if written < share:
                    keep(job)
                else:
                    spare.append(job)
            if n_above:
                print(f"  {n_above} skipped: a level, job type or workplace you don't want", flush=True)
            if len(spare) > n_spare:
                print(f"  {len(spare) - n_spare} more found, held back so every "
                      "search gets its share of max_jobs", flush=True)
            # persist after EVERY term: a crash mid-run must not make the
            # next run re-scrape (and later double-score) finished terms.
            # jobs.jsonl MUST hit disk first: if seen.json survived a hard
            # kill but the buffered job lines didn't, those jobs would be
            # skipped forever without ever being scored
            out.flush()
            os.fsync(out.fileno())
            t_save = time.monotonic()
            paths.save_seen(seen)
            t_save = time.monotonic() - t_save
            tot["seen"] += n_seen
            tot["excluded"] += n_excl
            tot["old"] += n_old
            tot["empty"] += n_empty
            boards = " ".join(f"{k}={v}" for k, v in sorted(term_site.items()))
            timing.phase(
                f"jobspy {i + 1}/{len(terms)} {term!r}", t_term,
                f"boards {timing.fmt(t_fetch)}, seen-save {t_save * 1000:.0f}ms; "
                f"limit {results}/board, got {boards or len(df)}; "
                f"kept {written - written_before}, already-seen {n_seen}, "
                f"excluded {n_excl}, above-entry {n_above}, too-old {n_old}, "
                f"no-description {n_empty}")
        held = written
        for job in spare:
            if written >= cap:
                break
            if job["job_url"] not in seen:      # a later search may have kept it
                keep(job)
        if written > held:
            print(f"=== added {written - held} held back jobs: there was room "
                  "left ===", flush=True)
            out.flush()                         # jobs first, as above
            os.fsync(out.fileno())
            paths.save_seen(seen)
    if tot["got"]:
        timing.note(
            f"jobspy totals: {timing.fmt(time.monotonic() - t_all)}, "
            f"boards returned {tot['got']}, kept {written}, "
            f"already-seen {tot['seen']} "
            f"({100 * tot['seen'] / tot['got']:.0f}% of what came back), "
            f"excluded {tot['excluded']}, too-old {tot['old']}, "
            f"no-description {tot['empty']} (retried next run)")
    configured = [str(s) for s in (scfg.get("sites") or [])]
    if configured:
        tally = ", ".join(f"{s}={per_site.get(s, 0)}" for s in configured)
        print(f"  boards this run: {tally}", flush=True)
        dead = [s for s in configured if not per_site.get(s)]
        if dead and per_site:
            # some board worked, so this is not a network outage
            print(f"  ! {', '.join(dead)} returned 0 rows all run while other "
                  "boards worked. That usually means the connector is broken "
                  "upstream in jobspy, not that there were no jobs. Consider "
                  "removing it from scrape.sites in config.yaml.", flush=True)
    print(f"DONE: {written} new jobs -> output/jobs.jsonl", flush=True)
    return written
