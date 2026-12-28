"""lever.py: pull one company's Lever job board into output/jobs.jsonl.

Lever has no search across companies: its public API lists ONE company's board
at a time (api.lever.co/v0/postings/<company>, no login, no key). So this is
not a board-wide search like the others; it scrapes the boards of the
companies a lane names (`lanes.<name>.companies` in profile.yaml), every
posting in the profile's city, with no search-term filter: the lane wants ALL
of that company's jobs, ranked.

Age: Lever's createdAt is when the REQ opened, and companies keep reqs up for
weeks (a median of about 35 days on one board checked), so the 24h listing window
would hide almost all of them. A posting here therefore ages from the day WE
first scraped it (date_posted left empty, so scrape.too_old falls back to
scraped_at); seen.json means each one is scraped exactly once, so each one
reaches a top list once. The real open date is kept as `listed_on`.
"""
from __future__ import annotations

import json
import os
import re
import time

import requests

from .. import paths, score, scrape, timing

API = "https://api.lever.co/v0/postings/{}?mode=json"
_TIMEOUT = 30
# Lever's salaryRange.interval -> the JobSpy interval scrape.PER_YEAR knows
_INTERVAL = {"per-year-salary": "yearly", "per-month-salary": "monthly",
             "per-week-salary": "weekly", "per-day-wage": "daily",
             "per-hour-wage": "hourly"}
# not a job: the "send us your resume" catch-all every Lever board has
_NOT_A_JOB = ("general application",)


def companies(cfg: dict) -> list[str]:
    """Every company any lane names, in file order, deduped."""
    out = []
    for spec in (cfg.get("lanes") or {}).values():
        for c in spec.get("companies") or []:
            if c not in out:
                out.append(c)
    return out


def _plain(html_text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html_text or "")).strip()


def _description(p: dict) -> str:
    """Intro + every list section (Responsibilities, Requirements, ...) +
    closing text, as the judge reads it."""
    parts = [p.get("descriptionPlain") or ""]
    for sec in p.get("lists") or []:
        parts.append(f"{sec.get('text') or ''}: {_plain(sec.get('content'))}")
    parts.append(p.get("additionalPlain") or "")
    return "\n\n".join(x.strip() for x in parts if x and x.strip())


def _normalize(slug: str, p: dict, today: str) -> dict:
    cat = p.get("categories") or {}
    sal = p.get("salaryRange") or {}
    created = p.get("createdAt")
    return {
        "site": "lever",
        "id": p.get("id"),
        "title": p.get("text"),
        # "Acme", not the slug: dedupe_key's loose form matches on the
        # company's first word, which is what folds this posting together
        # with its Indeed/LinkedIn copy ("Acme Energy")
        "company": slug[:1].upper() + slug[1:],
        "company_industry": None,
        "location": cat.get("location") or "",
        "is_remote": p.get("workplaceType") == "remote",
        "workplace": {"remote": "remote", "hybrid": "hybrid", "onsite": "local",
                      "on-site": "local"}.get(p.get("workplaceType")),
        "job_url": p.get("hostedUrl"),
        "description": _description(p),
        "date_posted": None,               # ages from scraped_at, see top
        "listed_on": time.strftime("%Y-%m-%d", time.localtime(created / 1000))
        if created else None,
        "team": cat.get("team") or "",
        "min_amount": sal.get("min"),
        "max_amount": sal.get("max"),
        "interval": _INTERVAL.get(sal.get("interval") or ""),
        "currency": sal.get("currency") or "USD",
        "job_type": cat.get("commitment"),
        "scraped_at": today,
    }


def _location_ok(p: dict, city: str) -> bool:
    if p.get("workplaceType") == "remote" or not city:
        return True
    cat = p.get("categories") or {}
    locs = [cat.get("location") or ""] + list(cat.get("allLocations") or [])
    return any(city in str(loc).lower() for loc in locs)


def run(cfg: dict, results_override: int | None = None, should_cancel=None) -> int:
    slugs = companies(cfg)
    if not slugs:
        return 0
    scfg = cfg["scrape"]
    cap = results_override or scrape.budget(cfg)
    if cap <= 0:
        print("[lever] max_jobs budget already used by earlier sources; "
              "skipping", flush=True)
        return 0
    city = str(scfg.get("location") or "").split(",")[0].strip().lower()
    excludes = [str(x).lower() for x in scfg.get("exclude") or []]
    above_entry = score.entry_gate(cfg)
    seen = paths.load_seen("[lever]")
    today = time.strftime("%Y-%m-%d")
    written = 0
    with paths.JOBS.open("a") as out:
        for slug in slugs:
            if should_cancel and should_cancel():
                break
            t0 = time.monotonic()
            print(f"=== lever: {slug} ===", flush=True)
            try:
                r = requests.get(API.format(slug), timeout=_TIMEOUT)
                timing.count("requests")
                r.raise_for_status()
                posts = r.json()
            except (requests.RequestException, ValueError) as e:
                # a 404 is a company that is not on Lever (or a typo'd slug)
                print(f"  [lever] {slug}: board fetch failed ({e}); is "
                      f"jobs.lever.co/{slug} its board?", flush=True)
                continue
            n_seen = n_away = n_excl = 0
            for p in posts:
                if written >= cap:
                    break
                j = _normalize(slug, p, today)
                url = j["job_url"]
                if not url or url in seen:
                    n_seen += 1
                    continue
                if not _location_ok(p, city):
                    n_away += 1
                    continue
                title = str(j["title"] or "").lower()
                blob = " ".join(str(j.get(k) or "") for k in ("title", "company"))
                if title in _NOT_A_JOB or any(
                        scrape.word_match(x, blob) for x in excludes) \
                        or above_entry(j):
                    n_excl += 1
                    continue
                seen.add(url)
                out.write(json.dumps(j, default=str, ensure_ascii=False) + "\n")
                written += 1
                print(f"  + {j['title']} @ {j['company']} "
                      f"({j['team']})", flush=True)
            # jobs.jsonl before seen.json, same order and reason as scrape.py
            out.flush()
            os.fsync(out.fileno())
            paths.save_seen(seen)
            timing.phase(f"lever {slug}", t0,
                         f"{len(posts)} on the board; kept {written}, "
                         f"already-seen {n_seen}, not in {city or 'any city'} "
                         f"{n_away}, excluded {n_excl}")
    print(f"DONE: {written} new jobs from Lever -> output/jobs.jsonl", flush=True)
    return written
