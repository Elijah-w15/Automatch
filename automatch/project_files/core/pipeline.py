"""pipeline.py: run every job source once. Shared by the terminal and the bot."""
from __future__ import annotations

from . import progress, scrape, timing
from .sources import builtin, lever, waas

SOURCES = (("lever", lever),          # lane companies' own job boards
           ("jobspy", scrape),        # Indeed + LinkedIn
           ("waas", waas),            # YC Work at a Startup (needs a login)
           ("builtin", builtin))      # Built In
# what `!now` calls each one
LABELS = {"lever": "company job boards", "jobspy": "Indeed and LinkedIn",
          "waas": "Work at a Startup", "builtin": "Built In"}


def scrape_all(cfg: dict, results: int | None = None, should_cancel=None) -> int:
    """New jobs found across every source. max_jobs (blank = no limit) is the TOTAL
    for the run, not an allowance per source: it is spent down as each one goes, so
    several sources can't quietly scrape several times the cap. Nothing after
    scraping reads max_jobs, so rewriting it here is safe."""
    new = 0
    budget = scrape.budget(cfg)               # the ONE declared total
    timing.reset()
    progress.start("scraping", found=0)
    for name, source in SOURCES:
        cfg["scrape"]["max_jobs"] = max(budget, 0)
        progress.update(source=LABELS[name], term=0, terms=0, found=new)
        timing.start(name)
        got = source.run(cfg, results, should_cancel)
        timing.stop(got)
        new += got
        budget -= got
        if budget <= 0 or (should_cancel and should_cancel()):
            break
    progress.update(found=new)
    timing.summary()
    return new
