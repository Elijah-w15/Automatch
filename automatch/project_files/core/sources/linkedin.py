"""linkedin.py: every LinkedIn posting a search has, not the ones JobSpy lands on.

JobSpy's own paging is wrong. After each page it does `start += len(job_list)`,
the running total instead of the page size, so it reads positions 0, 10, 30, 60,
100... and skips everything between. Measured on one job title: asking it for
1000 jobs returned 60; reading every page returned 173, including all of those
60. So this asks JobSpy for exactly one page at a time, at an offset
we control.

It also stops downloading postings we already have. JobSpy fetches each job's
page while building its row, before scrape.py can see the url is in seen.json,
and with full paging most of a day's rows are already known. The subclass below
skips only that download, so salary parsing and every other column still come
from JobSpy unchanged.

This reaches into JobSpy (its module-level LinkedIn name and _process_job), which
is why requirements.txt pins the version. Recheck both before upgrading it.
"""
from __future__ import annotations

import logging
import math
import random
import time

import jobspy
import pandas as pd
from jobspy.linkedin import LinkedIn

from .. import profile, timing

PAGE_SIZE = 10          # what LinkedIn's guest search returns per request
MAX_OFFSET = 1000       # it stops serving results past here
EMPTY_LIMIT = 5         # this many postings in a row with no description = blocked

_known: set = set()     # urls not worth downloading; set by Pager.__init__
_detail_delay = 0.0
_skip = None            # job -> not wanted, so its page isn't downloaded either


class _KnownAwareLinkedIn(LinkedIn):
    def _process_job(self, job_card, job_id, full_descr):
        fetch = full_descr and f"{self.base_url}/jobs/view/{job_id}" not in _known
        if fetch and _skip:
            title = job_card.find("span", class_="sr-only")
            company = job_card.find("h4", class_="base-search-card__subtitle")
            fetch = not _skip({"title": title and title.get_text(strip=True),
                               "company": company and company.get_text(strip=True)})
        if fetch and _detail_delay:
            time.sleep(_detail_delay)
        return super()._process_job(job_card, job_id, fetch)


jobspy.LinkedIn = _KnownAwareLinkedIn    # scrape_jobs builds its board map per call


class _ErrorWatch(logging.Handler):
    """JobSpy logs a block and returns what it has, which looks the same as
    reaching the end of the results. This is the only way to tell them apart."""

    def __init__(self):
        super().__init__(logging.ERROR)
        self.message = ""

    def emit(self, record):
        self.message = record.getMessage()


def place(location, country) -> str:
    """Where to search. Outside the USA the country goes along: there is a Valencia
    in Spain and one in Venezuela. In the USA the state already says it."""
    location, country = str(location or "").strip(), profile.country(country or "") or "USA"
    if country == "USA" or profile.country(location.rsplit(",", 1)[-1]) == country:
        return location                     # or it was typed with the city
    name = "United Kingdom" if country == "UK" else country
    return f"{location}, {name}" if location else name


class Pager:
    """One run's LinkedIn state. `blocked` stays set for the rest of the run:
    the other boards carry on, and anything not saved is retried next run."""

    def __init__(self, scfg: dict, hours_old, seen: set, skip=None):
        global _known, _detail_delay, _skip
        _skip = skip
        _known = seen                    # the live set: new urls count at once
        _detail_delay = float(scfg.get("linkedin_detail_delay_seconds") or 0)
        self.kw = {"site_name": ["linkedin"],
                   "location": place(scfg.get("location"), scfg.get("country_indeed")),
                   "distance": scfg.get("radius_miles", 25),
                   "hours_old": hours_old,
                   "results_wanted": PAGE_SIZE,
                   "linkedin_fetch_description":
                       scfg.get("linkedin_fetch_description", False)}
        self.page_delay = float(scfg.get("linkedin_page_delay_seconds") or 0)
        self.block_wait = float(scfg.get("linkedin_block_wait_seconds") or 0)
        self.blocked = False
        self.empty_run = 0
        self.watch = _ErrorWatch()

    def _page(self, term: str, offset: int):
        """(rows or None, error text). A failed request gets one more try."""
        for attempt in (1, 2):
            self.watch.message = ""
            try:
                df = jobspy.scrape_jobs(search_term=term, offset=offset, **self.kw)
            except Exception as e:
                self.watch.message = str(e)
                df = None
            if not self.watch.message:
                return df, ""
            if attempt == 1 and self.block_wait:
                print(f"  linkedin: {self.watch.message[:80]}; waiting "
                      f"{self.block_wait:.0f}s, then trying once more", flush=True)
                timing.sleep(self.block_wait, "backoff")
        return df, self.watch.message

    def search(self, term: str, limit: int, should_cancel=None,
               enough: float = math.inf):
        """Every posting for one term, up to `limit`, as one DataFrame or None. Stops
        early at `enough` new ones that are worth keeping."""
        if self.blocked:
            return None
        log = logging.getLogger("JobSpy:Linkedin")
        log.addHandler(self.watch)
        frames: list = []
        new = 0
        try:
            for offset in range(0, min(limit, MAX_OFFSET), PAGE_SIZE):
                if should_cancel and should_cancel():
                    break
                if offset and self.page_delay:
                    timing.sleep(random.uniform(self.page_delay,
                                                self.page_delay + 4))
                df, error = self._page(term, offset)
                if df is not None and len(df):
                    frames.append(df)
                if error:
                    print(f"  ! linkedin stopped {term!r} at result {offset}: "
                          f"{error[:100]}", flush=True)
                    self.blocked = "429" in error
                    break
                if df is None or len(df) < PAGE_SIZE:
                    break            # JobSpy already looked past a short page
                new += sum(self._worth(job) for job in df.to_dict("records"))
                if new >= enough:
                    break
        finally:
            log.removeHandler(self.watch)
        return pd.concat(frames, ignore_index=True) if frames else None

    def _worth(self, job: dict) -> bool:
        """Not seen before, came with its text, and not a job you don't want."""
        job = {k: None if isinstance(v, float) and math.isnan(v) else v
               for k, v in job.items()}
        return (job.get("job_url") not in _known and not (_skip and _skip(job))
                and bool(job.get("description")
                         or not self.kw["linkedin_fetch_description"]))

    def usable(self, job: dict) -> bool:
        """False for a new posting that came back with no description, so it is
        neither saved nor marked seen and gets another try next run. Several in
        a row means LinkedIn is refusing the job pages: stop for this run."""
        if not self.kw["linkedin_fetch_description"] or job.get("description"):
            self.empty_run = 0
            return True
        self.empty_run += 1
        if self.empty_run >= EMPTY_LIMIT and not self.blocked:
            self.blocked = True
            print(f"  ! linkedin: {EMPTY_LIMIT} job pages in a row came back "
                  "empty, so it is probably blocking us. Skipping LinkedIn for "
                  "the rest of this run; those jobs are retried next run.",
                  flush=True)
        return False
