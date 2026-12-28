"""waas.py: pull Work at a Startup (YC) jobs into output/jobs.jsonl.

Same flow the site itself uses:
  1. Algolia search (one query per search_term)  -> matching company_ids
  2. GET /companies (browser headers)             -> fresh CSRF token
  3. POST /companies/fetch (batched, cookie+CSRF) -> full company + job JSON

Reuses the SAME `scrape` config as JobSpy (search_terms, location, radius_miles,
hours_old, exclude, max_jobs) so there is ONE set of filters. Jobs are emitted in
the JobSpy shape (min_amount/max_amount/interval populated) so the existing
rank-time salary_min filter catches them with no extra code.

Auth is hands-off:
  - cookie: WAAS_COOKIE in config/sessions.env (session_store.py). Put there by
    get_cookies.py, which signs in through automatch's own browser window
    (start.py and the `automatch` command run it), and overwritten HERE on every run with the session key
    the site re-issues on each signed-in request, so it is always the newest.
  - Algolia key: read fresh from the signed-in /companies page every run. The
    site puts a new key in that page on each load and it stops working about
    a day later, so it is never saved.
  - CSRF token + x-tab-id: derived/generated fresh every run, from the same
    page load as the key.
"""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from urllib.parse import urlencode

import requests

from .. import paths, score, scrape, session_store, settings, timing
from .common import BROWSER_UA as _UA, positive_number

SITE = "waas"                                         # its key in session_store
COMPANIES_URL = "https://www.workatastartup.com/companies"
FETCH_URL = "https://www.workatastartup.com/companies/fetch"
ALGOLIA_INDEX = "WaaSPublicCompanyJob_created_at_desc_production"
FETCH_BATCH = 10
ALGOLIA_PAGE = 1000                                   # Algolia caps pagination at 1000 total
_TIMEOUT = 30


# the signed-in page sets `AlgoliaOpts = {"app": ..., "key": ..., "valid_until": ...};`
_ALGOLIA_OPTS = re.compile(r"AlgoliaOpts\s*=\s*(\{.*?\})\s*;", re.S)


def _page_algolia(page: str | None) -> tuple[str, str] | None:
    """(algolia_queries_url_with_key, index_name) from the key the signed-in
    /companies page carries, or None if the page has none. This is the key the
    site's own search uses for this session, issued on this page load."""
    m = _ALGOLIA_OPTS.search(page or "")
    if not m:
        return None
    try:
        opts = json.loads(m.group(1))
        app, key = str(opts["app"]), str(opts["key"])
    except (ValueError, KeyError, TypeError):
        return None
    if not app or not key:
        return None
    return (f"https://{app.lower()}-dsn.algolia.net/1/indexes/*/queries?"
            + urlencode({"x-algolia-application-id": app,
                         "x-algolia-api-key": key}), ALGOLIA_INDEX)


# --------------------------------------------------------------------------- #
# the signed-in /companies page: one load gives the CSRF token AND the search key
# --------------------------------------------------------------------------- #
def _csrf(page: str | None) -> str | None:
    m = re.search(r'name="csrf-token"\s+content="([^"]+)"', page or "")
    return m.group(1) if m else None


def _companies_page(session: requests.Session, cookie: str) -> str | None:
    """The /companies page as your session sees it, or None when the session
    is not signed in.

    Redirects are NOT followed, on purpose: a signed-in session gets this page
    itself, and anyone else is sent (302) to the public home page. That page
    also loads fine, with a form token and a search key of its own, so
    following the redirect (as this did until 2026-11-16) made a signed-out
    session look signed in. get_cookies.py asks the same question the same way
    before it saves a cookie."""
    hdr = {
        "cookie": cookie, "user-agent": _UA,
        "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "accept-language": "en-US,en;q=0.9",
        "sec-fetch-dest": "document", "sec-fetch-mode": "navigate",
        "sec-fetch-site": "none",
    }
    for attempt in range(3):                # network can blip mid-pipeline
        try:
            r = session.get(COMPANIES_URL, headers=hdr, timeout=_TIMEOUT,
                            allow_redirects=False)
            break
        except (requests.ConnectionError, requests.Timeout):
            if attempt == 2:
                raise
            wait = 5 * (attempt + 1)
            print(f"[waas] network error loading /companies "
                  f"(attempt {attempt + 1}/3); retrying in {wait}s", flush=True)
            timing.count("retries")
            timing.sleep(wait, "backoff")
    return r.text if r.status_code == 200 else None


def _keep_session(session: requests.Session, cookie: str) -> None:
    """Save the cookies the site just re-issued, so the saved login is always
    the newest one. Called only after a signed-in page load (the site sends a
    new session key with every signed-in response). The cookie this run was
    started with keeps being used for the run; this is for the next one.

    Never raises: saving a newer key is a nicety. With config/ read-only (the
    tests) the old cookie simply stays, and it still works."""
    fresh = {c.name: c.value for c in session.cookies}
    if not fresh:
        return
    jar = dict(p.strip().split("=", 1) for p in cookie.split(";") if "=" in p)
    if all(jar.get(k) == v for k, v in fresh.items()):
        return
    jar.update(fresh)
    try:
        session_store.put(SITE, "; ".join(f"{k}={v}" for k, v in jar.items()))
    except OSError:
        pass


# --------------------------------------------------------------------------- #
# step 1: Algolia -> company ids (union across search terms)
# --------------------------------------------------------------------------- #
def _company_ids(algolia_url: str, index: str, terms: list[str],
                 should_cancel=None) -> list[int]:
    headers = {"content-type": "application/x-www-form-urlencoded",
               "accept": "application/json"}
    ordered: list[int] = []
    seen: set[int] = set()
    for term in terms:
        if should_cancel and should_cancel():
            break
        page = 0
        while True:
            params = urlencode({
                "query": term, "page": page, "hitsPerPage": ALGOLIA_PAGE,
                "attributesToRetrieve": '["company_id"]', "distinct": "true",
            })
            body = {"requests": [{"indexName": index, "params": params}]}
            timing.count("requests")
            try:
                r = requests.post(algolia_url, headers=headers,
                                  data=json.dumps(body), timeout=_TIMEOUT)
                data = r.json()
                if r.status_code in (401, 403):
                    # the key itself is refused: every other term would fail
                    # the same way, so say it once, plainly, and stop
                    print(f"[waas] the search key was refused (HTTP "
                          f"{r.status_code}: {data.get('message')}). No Work at "
                          "a Startup jobs this run.", flush=True)
                    return ordered
                res = data["results"][0]
            except Exception as e:
                print(f"[waas] algolia query failed for {term!r}: "
                      f"{e.__class__.__name__}: {e}", flush=True)
                break
            for h in res.get("hits") or []:
                cid = h.get("company_id")
                if isinstance(cid, int) and cid not in seen:
                    seen.add(cid); ordered.append(cid)
            nb = int(res.get("nbPages") or 1)
            page += 1
            if page >= nb or page * ALGOLIA_PAGE >= 1000:
                if page < nb:
                    print(f"[waas] note: {term!r} hit Algolia's 1000-result cap "
                          f"({res.get('nbHits')} total); narrow it if you need the tail",
                          flush=True)
                break
        print(f"[waas] search {term!r}: {len(ordered)} companies so far", flush=True)
    return ordered


# --------------------------------------------------------------------------- #
# step 2: /companies/fetch -> full JSON, normalized to JobSpy shape
# --------------------------------------------------------------------------- #
def _fetch(session: requests.Session, cookie: str, csrf: str, tab_id: str,
           ids: list[int]) -> list[dict]:
    hdr = {
        "cookie": cookie, "content-type": "application/json",
        "x-csrf-token": csrf, "x-requested-with": "XMLHttpRequest",
        "x-tab-id": tab_id, "origin": "https://www.workatastartup.com",
        "referer": COMPANIES_URL, "user-agent": _UA, "accept": "application/json",
    }
    timing.count("requests")
    timing.sleep(settings.get_int("waas", "request_delay_seconds", 1, minimum=0))
    r = session.post(FETCH_URL, headers=hdr, data=json.dumps({"ids": ids}),
                     timeout=_TIMEOUT)
    if r.status_code in (401, 403, 422) or "application/json" not in \
            r.headers.get("content-type", ""):
        raise PermissionError(f"companies/fetch rejected (status {r.status_code})")
    return r.json().get("companies") or []


def _to_iso(pretty: str | None) -> str | None:
    if not pretty:
        return None
    try:
        return time.strftime("%Y-%m-%d", time.strptime(pretty[:10], "%m/%d/%Y"))
    except (ValueError, TypeError):
        return None


def _normalize(company: dict, job: dict, today: str) -> dict:
    remote = str(job.get("remote") or "").lower()
    return {
        "site": "workatastartup",
        "id": job.get("id"),
        "title": job.get("title"),
        "company": company.get("name"),
        "company_industry": company.get("parent_sector") or company.get("primary_vertical"),
        # what the company says about itself, for core/company.py
        "company_description": ". ".join(str(x).strip().rstrip(".") for x in (
            company.get("one_liner"), company.get("hiring_description")) if x),
        "company_url_direct": company.get("website"),
        "company_num_employees": company.get("team_size"),
        "location": job.get("pretty_location_or_remote") or company.get("pretty_location"),
        "is_remote": remote in ("yes", "only"),
        "job_url": job.get("show_path"),
        "description": job.get("description"),
        "date_posted": _to_iso(job.get("pretty_updated_at")),
        "min_amount": positive_number(job.get("salary_min")),
        "max_amount": positive_number(job.get("salary_max")),
        "interval": "yearly",
        "currency": "USD",
        "job_type": job.get("job_type"),
        "skills": [s.get("name") for s in (job.get("skills") or []) if s.get("name")],
        "yc_batch": company.get("batch"),
        "min_experience": job.get("min_experience"),
        "scraped_at": today,
    }


def _location_ok(job: dict, city: str) -> bool:
    """Remote passes; else keep only jobs whose location names the target city.
    Approximation of radius_miles (WaaS gives city strings, not coordinates)."""
    if job["is_remote"] or not city:
        return True
    return city in str(job.get("location") or "").lower()


SIGNIN_URL = "https://www.workatastartup.com/companies"


def enabled() -> bool:
    """Whether this source runs at all (config.yaml waas.enabled). The pre-scrape
    session check asks first: a switched-off source's dead cookie is not a reason
    to stop a run."""
    return settings.get_bool("waas", "enabled", False)


def session_status() -> tuple:
    """(label, ok, sign-in url, note) for the pre-scrape session check.

    Costs ONE request. The bot runs in Docker and can't open a browser to get
    a new login, so the useful thing it CAN do is tell you which logins have
    gone stale before a scrape silently returns nothing."""
    label = "Work at a Startup"
    cookie = session_store.get(SITE)
    if not cookie:
        return (label, False, SIGNIN_URL, "no cookie saved")
    try:
        page = _companies_page(requests.Session(), cookie)
    except requests.RequestException as e:
        return (label, False, SIGNIN_URL, f"unreachable ({e.__class__.__name__})")
    if not _csrf(page):
        return (label, False, SIGNIN_URL, "signed out")
    if not _page_algolia(page):
        return (label, False, SIGNIN_URL, "signed in, but the page carries no "
                "search key (the site may have changed)")
    return (label, True, SIGNIN_URL, "")


# --------------------------------------------------------------------------- #
# entry point (mirrors scrape.run so main.py calls it the same way)
# --------------------------------------------------------------------------- #
def run(cfg: dict, results_override: int | None = None, should_cancel=None) -> int:
    if not enabled():
        print("[waas] disabled in config; skipping", flush=True)
        return 0
    cookie = session_store.get(SITE)
    if not cookie:
        print("[waas] no saved login. Run `python3 get_cookies.py --setup` in "
              "the project_files folder and sign in once. Skipping Work at a "
              "Startup this run.", flush=True)
        return 0

    session = requests.Session()
    try:
        page = _companies_page(session, cookie)
    except requests.RequestException as e:
        print(f"[waas] can't reach workatastartup.com ({e.__class__.__name__}); "
              "skipping WaaS this run (jobspy results are unaffected).", flush=True)
        return 0
    csrf = _csrf(page)
    if not csrf:
        print("[waas] the saved login no longer signs in. Run `python3 "
              "start.py --cookies` on your computer to repair it. Skipping "
              "Work at a Startup this run.", flush=True)
        return 0
    _keep_session(session, cookie)      # the newest session key, for next time
    algolia = _page_algolia(page)       # today's search key, from the page itself
    if not algolia:
        print("[waas] signed in, but the page carries no search key (the site "
              "may have changed). Skipping WaaS.", flush=True)
        return 0
    algolia_url, index = algolia
    tab_id = str(uuid.uuid4())

    scfg = cfg["scrape"]
    terms = scrape.terms_for(cfg, "waas")   # minus jobspy-only lane terms
    excludes = [str(x).lower() for x in scfg.get("exclude") or []]
    # the SHARED window, same as every other source. WaaS is low volume (~6-7
    # jobs a month per term), so a 24h window does drop most of what it finds,
    # but that is correct for a DAILY run: each job is caught on the day it is
    # posted. A per-source window was tried and reverted, because widening it
    # here alone would scrape rows that scoring/ranking/prune then discard on
    # the shared window, after seen.json had already blacklisted them.
    hours_old = scfg.get("hours_old", 72)
    cap = scrape.budget(cfg)
    city = str(scfg.get("location", "")).split(",")[0].strip().lower()

    print("=== WaaS: searching Algolia ===", flush=True)
    t_alg = time.monotonic()
    ids = _company_ids(algolia_url, index, terms, should_cancel)
    timing.phase("waas algolia search", t_alg,
                 f"{len(terms)} terms -> {len(ids)} companies")
    if not ids:
        print("[waas] no matching companies", flush=True)
        return 0
    n_batches = (len(ids) + FETCH_BATCH - 1) // FETCH_BATCH
    print(f"=== WaaS: hydrating {len(ids)} companies ({n_batches} fetch calls) ===",
          flush=True)

    above_entry = score.entry_gate(cfg)
    seen = paths.load_seen("[waas]")

    today = time.strftime("%Y-%m-%d")
    written = 0
    t_fetch = time.monotonic()
    with paths.JOBS.open("a") as out:
        for bi in range(0, len(ids), FETCH_BATCH):
            if should_cancel and should_cancel():
                print("\n=== WaaS paused; saved jobs kept ===", flush=True); break
            if written >= cap:
                print(f"\n=== WaaS: max_jobs cap ({cap}) reached ===", flush=True); break
            try:
                companies = _fetch(session, cookie, csrf, tab_id,
                                   ids[bi:bi + FETCH_BATCH])
            except PermissionError as e:
                print(f"\n[waas] {e}; run get_cookies.py to refresh. Stopping WaaS.",
                      flush=True); break
            except Exception as e:
                print(f"\n[waas] fetch batch {bi//FETCH_BATCH+1} failed: {e}", flush=True)
                continue
            print(f"\r  {bi//FETCH_BATCH+1}/{n_batches} batches, {written} jobs kept",
                  end="", flush=True)

            for company in companies:
                for job in company.get("jobs") or []:
                    if written >= cap:
                        break
                    j = _normalize(company, job, today)
                    url = j.get("job_url")
                    if not url or url in seen:
                        continue
                    if not any(scrape.word_match(t, j.get("title") or "") for t in terms):
                        continue
                    if not _location_ok(j, city):
                        continue
                    blob = " ".join(str(j.get(k) or "") for k in
                                    ("title", "company", "company_industry"))
                    if any(scrape.word_match(x, blob) for x in excludes) \
                            or above_entry(j):
                        continue
                    if scrape.too_old(j, hours_old):
                        continue
                    seen.add(url)
                    out.write(json.dumps(j, default=str, ensure_ascii=False) + "\n")
                    written += 1
            out.flush(); os.fsync(out.fileno())
            paths.save_seen(seen)

    timing.phase("waas company fetch", t_fetch,
                 f"{n_batches} batch calls, kept {written}")
    print(f"\n=== WaaS DONE: {written} new jobs -> output/jobs.jsonl ===", flush=True)
    return written
