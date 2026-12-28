"""builtin.py: pull Built In jobs (builtin.com) into jobs.jsonl.

Same flow the site's own filter UI uses:
  1. one pass per scrape.search_terms entry:
     GET /jobs/<level>/<level>/...?search=<term>&daysSinceUpdated=N
         &pageSize=25&page=P&handler=SearchResults
     which returns ONLY the results partial (~2.4x lighter than the full
     page) -> job cards
  2. GET each NEW job's detail page -> schema.org JobPosting JSON-LD
     -> full description, datePosted, salary, employmentType

Step 1 mirrors scrape.py's JobSpy loop: one request set per search term,
letting their server do the keyword match and relevance ranking, so this
looks for the SAME specific roles as every other source rather than
hoovering up the whole board.

Experience levels are PATH SEGMENTS, not query params: /jobs/entry-level/junior
sets criteria.experiences = "Entry-level,Junior" server-side. Confirmed by the
criteria blob the server echoes back into the page.

Discovery is separated from hydration ON PURPOSE: listing pages are cheap and
tell us the job ids, so seen.json can reject already-known jobs BEFORE we spend
a request each on detail pages. Steady state is ~20 requests/day, not ~460.

Reuses the SAME `scrape` config as JobSpy for `search_terms`, `exclude` and
`hours_old` so there is ONE set of shared filters, and emits the JobSpy row
shape (min_amount/max_amount/interval, date_posted, description) so scoring,
the rank-time salary filter, and cross-source dedupe all work with no extra
code.
"""
from __future__ import annotations

import json
import os
import re
import time
from urllib.parse import urlencode

import requests
from bs4 import BeautifulSoup

from .. import paths, score, scrape, settings, timing
from .common import html_to_text as _html_to_text, us_state

# Their filter vocabulary, from the page's experiencesFilterOptions blob.
# Keys are what a user writes in config; values are the URL path segments.
LEVELS = {
    "internship": "internship",
    "entry": "entry-level", "entry-level": "entry-level",
    "junior": "junior",
    "mid": "mid-level", "mid-level": "mid-level",
    "senior": "senior", "senior-level": "senior",
    "expert": "expert-leader", "expert-leader": "expert-leader",
}
# postedDateFilterOptions: 1 = past 24h, 3 = 3 days, 7 = week, 30 = month
DAYS_ALLOWED = (1, 3, 7, 30)
PAGE_SIZE_MAX = 25          # 30+ makes the server return an empty body
_TIMEOUT = 30
_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36")


class RateLimited(Exception):
    """Cloudflare is throttling us. Real and reachable in normal use: they
    answer 429 with `cf-mitigated: challenge` once requests come too fast."""


def _get(session: requests.Session, url: str, delay: int, tries: int = 3):
    """GET with backoff on Cloudflare throttling.

    Worth the machinery because the failure is SILENT otherwise: a 429 serves a
    "Just a moment..." challenge page with status 200-shaped content and no
    JobPosting in it, so without this every throttled job looks merely
    "unreadable" and the run keeps hammering the site for nothing."""
    wait = max(delay, 5)
    for attempt in range(tries):
        timing.count("requests")
        r = session.get(url, timeout=_TIMEOUT)
        if r.status_code in (429, 503) or r.headers.get("cf-mitigated"):
            if attempt == tries - 1:
                raise RateLimited(f"HTTP {r.status_code} after {tries} tries")
            timing.count("throttled")
            timing.sleep(wait, "backoff")
            wait *= 2                       # 5s, 10s, 20s...
            continue
        r.raise_for_status()
        return r
    raise RateLimited("exhausted retries")


def _cfg(key: str, default):
    return settings.get_typed("builtin", key, default)



def _levels(cfg_levels: list) -> list[str]:
    """config aliases -> URL path segments, de-duped, order preserved."""
    out = []
    for raw in cfg_levels:
        seg = LEVELS.get(str(raw).strip().lower())
        if seg and seg not in out:
            out.append(seg)
    return out


def _search_url(site: str, levels: list[str], days: int, page: int,
                page_size: int, term: str = "", all_locations: bool = True,
                state: str = "", country: str = "", partial: bool = True) -> str:
    """Search URL for one term/page.

    Location comes from `state`/`country` rather than a city subdomain. The two
    are equivalent in results (builtin.com?state=Texas returns exactly what
    builtinaustin.com does, verified against the criteria the server echoes
    back), but they are SEPARATE DOMAINS to Cloudflare, and so separate
    rate-limit buckets. builtin.com also covers every state from one host, so
    moving states is a config edit, not a different site."""
    path = "/jobs" + "".join("/" + s for s in levels)
    q = {"pageSize": page_size, "page": page}
    if days:
        q["daysSinceUpdated"] = days
    if term:
        q["search"] = term          # their keyword search, same idea as
                                    # JobSpy's per-term search_term
    if state:
        q["state"] = state
    if country:
        q["country"] = country
    if all_locations:
        q["allLocations"] = "true"  # what the site's own filter UI sends
    if partial:
        q["handler"] = "SearchResults"      # results partial only
    return f"https://{site}{path}?{urlencode(q)}"


# --------------------------------------------------------------------------- #
# listing pages -> job stubs
# --------------------------------------------------------------------------- #
def _parse_cards(html: str, site: str) -> list[dict]:
    """Job stubs from a results partial. Scoped to div[data-id=job-card] so the
    featured/similar links that also live on the page are not picked up."""
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for card in soup.select('div[data-id="job-card"]'):
        a = card.select_one('a[data-id="job-card-title"]')
        if not a or not a.get("href"):
            continue
        comp = card.select_one('a[data-id="company-title"]')
        m = re.search(r"(\d+)$", card.get("id") or "")
        out.append({
            "id": m.group(1) if m else None,
            "title": a.get_text(strip=True),
            "company": comp.get_text(strip=True) if comp else None,
            "job_url": f"https://{site}{a['href']}",
        })
    return out


# --------------------------------------------------------------------------- #
# detail page -> schema.org JobPosting
# --------------------------------------------------------------------------- #
def _json_ld(html: str) -> dict | None:
    """The JobPosting node out of the page's ld+json. NOTE: the type attribute
    is html-escaped as `application/ld&#x2B;json`, so this matches loosely on
    the decoded value rather than the literal `application/ld+json`."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all("script"):
        t = (tag.get("type") or "").lower()
        if "ld" not in t or "json" not in t:
            continue
        try:
            data = json.loads(tag.string or "")
        except (ValueError, TypeError):
            continue
        nodes = data.get("@graph", [data]) if isinstance(data, dict) else data
        for node in nodes if isinstance(nodes, list) else [nodes]:
            if isinstance(node, dict) and node.get("@type") == "JobPosting":
                return node
    return None


def _location(node: dict) -> str | None:
    places = node.get("jobLocation") or []
    if isinstance(places, dict):
        places = [places]
    seen, parts = set(), []
    for p in places:
        a = (p or {}).get("address") or {}
        bit = ", ".join(x for x in (a.get("addressLocality"),
                                    a.get("addressRegion")) if x)
        if bit and bit not in seen:
            seen.add(bit)
            parts.append(bit)
    return " | ".join(parts) or None


def _salary(node: dict) -> tuple:
    v = ((node.get("baseSalary") or {}).get("value")) or {}
    unit = str(v.get("unitText") or "").upper()
    interval = {"YEAR": "yearly", "HOUR": "hourly", "MONTH": "monthly",
                "WEEK": "weekly", "DAY": "daily"}.get(unit)

    def num(x):
        try:
            f = float(x)
            return f if f > 0 else None
        except (TypeError, ValueError):
            return None
    return num(v.get("minValue")), num(v.get("maxValue")), interval


def _normalize(stub: dict, node: dict, site: str, today: str) -> dict:
    lo, hi, interval = _salary(node)
    org = node.get("hiringOrganization") or {}
    remote = str(node.get("jobLocationType") or "").upper() == "TELECOMMUTE"
    emp = node.get("employmentType")
    if isinstance(emp, list):
        emp = ", ".join(str(x) for x in emp)
    ident = node.get("identifier")
    ident = ident.get("value") if isinstance(ident, dict) else None
    # JobSpy hands company_industry back as a string; Built In gives a list.
    # Join rather than keep the list, so the exclude blob in run() and anything
    # downstream sees the same shape from every source.
    industry = node.get("industry")
    if isinstance(industry, list):
        industry = ", ".join(str(x) for x in industry if x)
    return {
        "site": "builtin",
        "id": stub["id"] or ident,
        "title": node.get("title") or stub["title"],
        "company": org.get("name") or stub["company"],
        "company_industry": industry,
        "company_url": org.get("sameAs"),
        "location": _location(node) or ("Remote" if remote else None),
        "is_remote": remote,
        "job_url": stub["job_url"],
        "description": _html_to_text(node.get("description")),
        "date_posted": (str(node.get("datePosted") or "")[:10] or None),
        "min_amount": lo,
        "max_amount": hi,
        "interval": interval,
        "currency": (node.get("baseSalary") or {}).get("currency") or "USD",
        "job_type": emp,
        "scraped_at": today,
    }


# --------------------------------------------------------------------------- #
# entry point (mirrors scrape.run / waas.run so main.py calls it the same way)
# --------------------------------------------------------------------------- #
def run(cfg: dict, results_override: int | None = None, should_cancel=None) -> int:
    if not _cfg("enabled", True):
        print("[builtin] disabled in config; skipping", flush=True)
        return 0

    # Built In lists US jobs only: a search from another country (profile.yaml
    # `country:`) would just page through an empty or irrelevant board
    where = str(cfg["scrape"].get("country_indeed") or "USA").strip().lower()
    if where not in ("usa", "us", "united states"):
        print("[builtin] skipped: Built In only lists jobs in the United "
              "States", flush=True)
        return 0

    site = str(_cfg("site", "builtin.com")).strip()
    # auto (the default): the state your profile's location names
    # ("Philadelphia, PA" -> Pennsylvania). A state name pins it; blank searches
    # the whole country
    state = str(_cfg("state", "auto")).strip()
    if state.lower() == "auto":
        state = us_state(cfg["scrape"].get("location"))
    country = str(_cfg("country", "USA")).strip()
    levels = _levels(_cfg("experience", []))
    above_entry = score.entry_gate(cfg)
    if (cfg.get("score") or {}).get("entry_only") and not levels and all(
            ln.get("boards") == "jobspy" for ln in (cfg.get("lanes") or {}).values()):
        levels = _levels(["entry-level", "junior"]      # let their server do it
                         + ["internship"] * bool(cfg["score"].get("internships")))
    # auto (the default): the narrowest of their date filters (1, 3, 7 or 30
    # days) that still covers your listing-age window
    days = _cfg("days_since_updated", "auto")
    if str(days).strip().lower() == "auto":
        hours = int(cfg["scrape"].get("hours_old") or 24)
        days = next((d for d in DAYS_ALLOWED if d * 24 >= hours),
                    DAYS_ALLOWED[-1])
    if days not in DAYS_ALLOWED:
        print(f"[builtin] days_since_updated must be one of {DAYS_ALLOWED}; "
              f"got {days}, using 1", flush=True)
        days = 1
    page_size = min(_cfg("page_size", PAGE_SIZE_MAX) or PAGE_SIZE_MAX, PAGE_SIZE_MAX)
    max_pages = _cfg("max_pages", 40) or 40
    all_locations = _cfg("all_locations", True)

    scfg = cfg["scrape"]
    excludes = [str(x).lower() for x in scfg.get("exclude") or []]
    hours_old = scfg.get("hours_old", 72)
    # the per-run cap is scrape.max_jobs, the SAME one JobSpy and waas honour
    # (profile.yaml drives it). No builtin-specific copy: two caps with one
    # meaning is how they end up disagreeing. main.py decrements it as each
    # source runs, so this is the budget LEFT, not the whole allowance, and a
    # cap of 0 means an earlier source already used it up.
    cap = results_override or scrape.budget(cfg)
    if cap <= 0:
        print("[builtin] max_jobs budget already used by earlier sources; "
              "skipping", flush=True)
        return 0
    # request_delay_seconds defaults to the shared scrape value and exists as a
    # builtin override for ONE reason: Cloudflare throttles this site (429 +
    # cf-mitigated) where the JobSpy boards do not, so Built In may need to go
    # slower than the rest of the run.
    delay = _cfg("request_delay_seconds",
                 int(scfg.get("request_delay_seconds") or 3))
    # the SAME search_terms every other source uses; empty falls back to a
    # broad crawl of the level filter alone
    terms = scrape.terms_for(cfg, "builtin")   # minus jobspy-only lane terms

    seen = paths.load_seen("[builtin]")

    session = requests.Session()
    session.headers.update({"user-agent": _UA, "accept": "text/html"})

    # ---- phase 1: discovery, one pass per search term ------------------- #
    # Same shape as scrape.py's JobSpy loop: their server does the keyword
    # search and its own relevance ranking, one request set per term. A term
    # that returns nothing is normal (Built In is a TECH board, so e.g.
    # "Line Cook" has no listings) and never stops the other terms.
    print(f"=== Built In: {site} [{state or 'all states'}] "
          f"[Built In's own filter: {'/'.join(levels) or 'all levels'}] past {days}d, "
          f"{len(terms) or 1} search terms ===", flush=True)
    stubs, urls, cancelled = [], set(), False
    t_disc = time.monotonic()
    for ti, term in enumerate(terms or [""], 1):
        label = term or "all roles"
        kept_before, page = len(stubs), 1
        t_term = time.monotonic()
        while page <= max_pages:
            if should_cancel and should_cancel():
                print("\n=== Built In paused during discovery ===", flush=True)
                cancelled = True
                break
            url = _search_url(site, levels, days, page, page_size, term,
                              all_locations, state, country)
            try:
                r = _get(session, url, delay)
            except RateLimited as e:
                # must NOT be mistaken for the last page: say so and stop
                print(f"\n[builtin] rate limited during discovery ({e}); "
                      f"continuing with the {len(stubs)} jobs found so far",
                      flush=True)
                cancelled = False
                page = max_pages + 1
                break
            except requests.RequestException as e:
                print(f"\n[builtin] '{label}' page {page} failed "
                      f"({e.__class__.__name__}); moving on", flush=True)
                break
            found = _parse_cards(r.text, site)
            if not found:                 # past the last page: the real end
                break
            for s in found:
                # a job can match several terms; keep the first sighting only
                if s["job_url"] in urls:
                    continue
                # NO title filter on purpose (this is where waas.py puts one).
                # Their search matches the whole posting, not the title, so
                # "Data Engineering" legitimately returns "Analytics
                # Associate" and "Platform Engineer". Requiring the
                # term in the title would throw those away. Take what the
                # search returns and let score.py's rubric rank it.
                urls.add(s["job_url"])
                stubs.append(s)
            print(f"\r  [{ti}/{len(terms) or 1}] {label}: page {page}, "
                  f"{len(stubs)} unique jobs" + " " * 12, end="", flush=True)
            page += 1
            if delay:
                timing.sleep(delay)
        print(f"\r  [{ti}/{len(terms) or 1}] {label}: "
              f"{len(stubs) - kept_before} jobs" + " " * 30, flush=True)
        timing.phase(f"builtin {ti}/{len(terms) or 1} {label!r}", t_term,
                     f"{page - 1} pages, {len(stubs) - kept_before} new to "
                     f"this run, {delay}s delay after each page")
        if cancelled:
            return 0
    timing.phase("builtin discovery total", t_disc,
                 f"{len(stubs)} unique jobs")
    print(f"  discovered {len(stubs)} unique jobs across "
          f"{len(terms) or 1} terms", flush=True)

    # drop what we already have BEFORE paying a request each for details
    fresh = [s for s in stubs if s["job_url"] not in seen]
    skipped = len(stubs) - len(fresh)
    if skipped:
        print(f"  {skipped} already known, {len(fresh)} new", flush=True)
    fresh = [s for s in fresh if not above_entry(s)]        # by title, no request
    if not fresh:
        print("=== Built In DONE: 0 new jobs ===", flush=True)
        return 0

    # ---- phase 2: hydrate new jobs only --------------------------------- #
    today = time.strftime("%Y-%m-%d")
    written = dropped = failed = opened = 0
    total = len(fresh)
    t_hyd = time.monotonic()
    with paths.JOBS.open("a") as out:
        for i, stub in enumerate(fresh, 1):
            # only jobs that were KEPT count, like on the other sites: one that
            # turns out too old or excluded is replaced by the next newest
            if written >= cap:
                print(f"\n  max_jobs cap ({cap}) reached", flush=True)
                break
            if should_cancel and should_cancel():
                print("\n=== Built In paused; saved jobs kept ===", flush=True)
                break
            opened = i
            print(f"\r  hydrating {i}/{total}  kept={written} "
                  f"filtered={dropped}", end="", flush=True)
            node = None
            try:
                r = _get(session, stub["job_url"], delay)
                node = _json_ld(r.text)
            except RateLimited as e:
                # Bail rather than grind through the rest: every further
                # request would fail the same way, and the unfetched jobs are
                # NOT added to seen.json, so the next run picks them up.
                print(f"\n[builtin] rate limited by Cloudflare ({e}). "
                      f"Stopping early with {written} jobs saved; the rest "
                      "will be picked up next run. Raise "
                      "builtin.request_delay_seconds if this recurs.",
                      flush=True)
                break
            except requests.RequestException:
                pass
            if not node:
                failed += 1
                if delay:
                    timing.sleep(delay)
                continue

            job = _normalize(stub, node, site, today)
            blob = " ".join(str(job.get(k) or "") for k in
                            ("title", "company", "company_industry"))
            if any(scrape.word_match(x, blob) for x in excludes) \
                    or above_entry(job):
                dropped += 1
            elif scrape.too_old(job, hours_old):
                # their filter is daysSince*Updated*, not posted: re-check
                dropped += 1
            else:
                seen.add(job["job_url"])
                out.write(json.dumps(job, default=str, ensure_ascii=False) + "\n")
                written += 1
            # jobs.jsonl must hit disk before seen.json, or a hard kill could
            # mark a job seen whose row never landed (same order as scrape.py)
            if written and written % 10 == 0:
                out.flush()
                os.fsync(out.fileno())
                paths.save_seen(seen)
            if delay:
                timing.sleep(delay)
        out.flush()
        os.fsync(out.fileno())
        paths.save_seen(seen)

    timing.phase("builtin hydrate", t_hyd,
                 f"{opened} detail pages x ({delay}s delay + fetch), kept "
                 f"{written}, filtered {dropped}, unreadable {failed}")
    note = f", {failed} unreadable" if failed else ""
    print(f"\r=== Built In DONE: {written} new jobs -> output/jobs.jsonl "
          f"({dropped} filtered out{note}) ===" + " " * 12, flush=True)
    return written
