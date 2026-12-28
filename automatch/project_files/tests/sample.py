"""Sample data for the tests: a made-up person, made-up jobs and a stand-in for
the AI, in a temporary folder. Nothing here reads your profile, resume, output
or ollama, and nothing touches the network.

Call setup() BEFORE importing anything from core: the app's folders are fixed
when core.paths is first imported.
"""
import json
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

APP = Path(__file__).resolve().parents[1]

PROFILE = """\
name: John
search_terms: [Mechanic, Diesel Technician]
location: "Philadelphia, PA"
country: USA
radius_miles: 25
max_listing_age_hours: 48
max_jobs: 100
level: default
salary_min: 40000
exclude: [Badcorp]
threshold: 0
wildcard:
vectors:
  interview_odds:
    weight: 1
    question: How likely am I to land an interview?
    anchors: {0.0: no match, 1.0: full match}
lanes:
  kitchen:
    search_terms: [Prep Cook]
    tag_words: [cook, chef]
    boards: jobspy
    salary_min: 30000
    cosine_weight: 0
    startup_boost: 0
    top_n: 5
    labels: [healthcare]
    vectors:
      hire_speed:
        weight: 1
        question: How fast would I be hired?
        anchors: {0.0: months, 1.0: same day}
      pay:
        weight: 1
        question: How does it pay?
        anchors: {0.0: under 15/hr, 1.0: over 35/hr}
  retail:
    search_terms: [Cashier]
    tag_words: [cashier]
    boards: jobspy
    cosine_weight: 0
    startup_boost: 0
    vectors:
      pay:
        weight: 1
        question: How does it pay?
        anchors: {0.0: under 15/hr, 1.0: over 35/hr}
"""

RESUME = "John Doe\njohn.doe@example.com\n\nSkills: engines, brakes, <tag>, welding\n"

LONG = " You will repair and maintain equipment with the team. " * 6


def jobs() -> list:
    today = time.strftime("%Y-%m-%d")

    def job(n, title, company, desc="", **extra):
        return {"job_url": f"https://jobs.example.com/{n}", "site": "indeed",
                "title": title, "company": company, "location": "Philadelphia, PA",
                "description": f"{title} at {company}. {desc}{LONG}{n}",
                "date_posted": today, "scraped_at": today, **extra}
    return [
        job(1, "Diesel Mechanic", "Acme Motors", search_term="Mechanic"),
        job(2, "Senior Mechanic", "Initech", "8+ years of experience.",
            search_term="Mechanic"),
        job(3, "Mechanic I", "Badcorp", search_term="Mechanic"),
        job(4, "Prep Cook", "Good Diner", "Medical, dental and vision insurance.",
            search_term="Prep Cook", min_amount=18, max_amount=20,
            interval="hourly"),
        job(5, "Sous Chef", "Bistro Nine", search_term="Prep Cook"),
        job(6, "Cashier", "Corner Shop", search_term="Cashier"),
        job(7, "Deli Clerk", "Big Mart", search_term="Prep Cook"),
    ]


def setup(profile: str = PROFILE) -> Path:
    """A temporary automatch folder: the shipped config, the sample profile and
    resume, the sample jobs. Returns it."""
    root = Path(tempfile.mkdtemp(prefix="automatch-test-"))
    (root / "config").mkdir()
    (root / "output").mkdir()
    shutil.copy(APP / "config" / "config.yaml", root / "config")
    shutil.copy(APP / "config" / "note_template.txt", root / "config")
    (root / "config" / "profile.yaml").write_text(profile)
    (root / "config" / "resume.txt").write_text(RESUME.replace("<tag>, ", ""))
    (root / "config" / "resume_template.txt").write_text(RESUME)
    (root / "output" / "jobs.jsonl").write_text(
        "".join(json.dumps(j) + "\n" for j in jobs()))
    os.environ["AUTOMATCH_CONFIG"] = str(root / "config")
    os.environ["AUTOMATCH_OUTPUT"] = str(root / "output")
    sys.path.insert(0, str(APP))
    return root


GARAGES = ("Alder", "Birch", "Cedar", "Dogwood", "Elm", "Fir", "Gum", "Hazel", "Ivy",
           "Juniper", "Koa", "Larch")


def grading() -> Path:
    """setup() for the grading tests: 12 mechanic jobs that rank in the order of
    GARAGES (see RankedAI), 4 of them on the apply list, the next 3 shown for
    grading only, and the kitchen list graded too."""
    root = setup(PROFILE.replace("threshold: 0", "threshold: 0\ntop_n: 4"))
    config = root / "config" / "config.yaml"
    text = config.read_text()
    for old, new in (("  enabled: false\n  lower_sample: 5", "  enabled: true\n  lower_sample: 3"),
                     ("  lists: []  ", "  lists: [kitchen]  ")):
        assert text.count(old) == 1, f"config.yaml changed: {old!r}"
        text = text.replace(old, new)
    config.write_text(text)
    cook = [j for j in jobs() if j["search_term"] == "Prep Cook" and "Cook" in j["title"]]
    today = time.strftime("%Y-%m-%d")
    mechanics = [{"job_url": f"https://jobs.example.com/m{n}", "site": "indeed",
                  "title": "Mechanic", "company": f"{name} Garage",
                  "location": "Philadelphia, PA", "search_term": "Mechanic",
                  "description": f"Mechanic at {name}. " + f"{name} repairs engines. " * 20,
                  "date_posted": today, "scraped_at": today}
                 for n, name in enumerate(GARAGES, 1)]
    (root / "output" / "jobs.jsonl").write_text(
        "".join(json.dumps(j) + "\n" for j in mechanics + cook))
    return root


def copy_app() -> Path:
    """A copy of the app in a temporary folder with nothing of yours in it, and
    a home folder beside it (the wizard puts the `automatch` command there).
    For testing the wizard and the editors, which write into the app itself."""
    app = Path(tempfile.mkdtemp(prefix="automatch-copy-")) / "app"
    shutil.copytree(APP, app, ignore=shutil.ignore_patterns(
        "output", ".browser", ".env", "profile.yaml*", "resume.txt",
        "resume_*.txt", "resume_*.docx", "sessions.env", "setup_draft.*",
        "approvedskills.txt", "__pycache__"))
    os.environ["HOME"] = str(app.parent)
    os.environ["AUTOMATCH_DESKTOP"] = str(app.parent / "Desktop")   # never the real one
    (app.parent / "Desktop").mkdir()
    for k in ("AUTOMATCH_CONFIG", "AUTOMATCH_OUTPUT"):
        os.environ.pop(k, None)
    sys.path.insert(0, str(app))
    os.chdir(app)
    return app


class FakeAI:
    """Answers like ollama would, instantly. `prompts` keeps every question it
    was asked, `avoid` the title words that get a yes to an avoid question."""

    def __init__(self, avoid=()):
        self.prompts, self.avoid, self.startups = [], avoid, ()
        self.clear = True               # does a quote say what it was quoted for?

    def __call__(self, host, path, payload, kind="judge"):
        if path == "/api/embeddings":
            return {"embedding": [1.0, 0.5, 0.25]}
        if kind in ("reset", "unload"):
            return {"response": ""}
        p = payload["prompt"]
        self.prompts.append(p)
        if p.startswith("Answer a yes/no question"):
            hit = any(w in p.split("=== JOB ===")[1] for w in self.avoid)
            return {"response": json.dumps(
                {"evidence": "the duty" if hit else "", "answer": hit})}
        if "THE POSTING SAYS" in p:
            return {"response": json.dumps({"why": "", "clear": self.clear})}
        out = {"day_to_day": "Works on things.",
               "startup": any(f"{w} Mechanic" in p for w in self.startups),
               "keyword_candidates": ["Hydraulics"]}
        for name in ("interview_odds", "hire_speed", "pay"):
            if f'METRIC "{name}"' in p:
                out[name] = 70
        return {"response": json.dumps(out), "prompt_eval_count": 100,
                "eval_count": 50}


class RankedAI(FakeAI):
    """The first of GARAGES gets the best odds, the second the next best, and so on."""

    def __call__(self, host, path, payload, kind="judge"):
        out = super().__call__(host, path, payload, kind)
        name = re.search(r"(\w+) Garage", payload.get("prompt", ""))
        if name and '"interview_odds": 70' in out.get("response", ""):
            out["response"] = out["response"].replace(
                '"interview_odds": 70',
                f'"interview_odds": {90 - 5 * GARAGES.index(name[1])}')
        return out


def check(label: str, ok) -> None:
    print(("  ok    " if ok else "  FAIL  ") + label, flush=True)
    if not ok:
        check.failed += 1


check.failed = 0


def done() -> None:
    print(f"{check.failed} failed" if check.failed else "all passed", flush=True)
    sys.exit(1 if check.failed else 0)
