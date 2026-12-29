"""Score and rank the sample jobs end to end: lists, bridge lanes, labels, the
count the bot reports and the `!now` line."""
import contextlib
import json
import sqlite3
import time

import sample
from sample import check

root = sample.setup()

import jobspy  # noqa: E402
import pandas as pd  # noqa: E402
import requests  # noqa: E402
import yaml  # noqa: E402
from bs4 import BeautifulSoup  # noqa: E402
from core import (geo, lanes, main, outreach, paths, pipeline,  # noqa: E402
                  profile, progress, rank, score, settings, scrape, tailor)
from core.sources import builtin, linkedin  # noqa: E402
from core.sources.common import us_state  # noqa: E402

ai = sample.FakeAI()
real_post, score._post = score._post, ai
score.gpu_status = lambda *a: ""
look_up, score.company_info.Lookup.about = score.company_info.Lookup.about, lambda self, job: ""

cfg = main.apply_profile(main.load_yaml(paths.CONFIG))
vectors = cfg.pop("vectors")
check("the name reaches the settings", score.my_name(cfg) == "John")
check("both bridge lists loaded", list(cfg["lanes"]) == ["kitchen", "retail"])
check("bridge searches are scraped", "Prep Cook" in cfg["scrape"]["search_terms"])
check("bridge searches stay off the tech boards",
      cfg["scrape"]["jobspy_only"] == ["cashier", "prep cook"])

told, seen_now = [], []
real = score.metric_score


def spy(*a):
    seen_now.append(progress.text())
    return real(*a)


score.metric_score = spy
n = score.run(cfg, vectors, None, lambda count, split: told.append((count, split)))
# 7 jobs: Badcorp is excluded and the deli clerk is a loose match of a bridge
# search, so 5 are judged
check("5 jobs judged", n == 5)
check("the bot is told the number the terminal prints",
      told == [(5, " (main 2, kitchen 2, retail 1)")])
check("!now counts the queue", seen_now[0].startswith("scoring 0/5 (0%), 5 left"))
check("!now gives a time once one job is done", "under a minute" in seen_now[-1])
main_prompt = next(p for p in ai.prompts if "Diesel Mechanic @" in p)
cook_prompt = next(p for p in ai.prompts if "Prep Cook @" in p)
check("the name is in the day-to-day question",
      "what John would ACTUALLY be doing all day" in main_prompt)
check("a bridge list asks its own questions",
      'METRIC "hire_speed"' in cook_prompt and "interview_odds" not in cook_prompt)

progress.finish()
rank.run(cfg, vectors)
main_list = json.loads(paths.MATCHES_JSON.read_text())["matches"]
with contextlib.closing(sqlite3.connect(paths.JOB_HISTORY)) as db:
    kept = {r[0]: r[1:] for r in db.execute("SELECT title, score, rank, lane, urls FROM jobs")}
check("every ranked job of every list is kept with its score", len(kept) == 5
      and {v[2] for v in kept.values()} == {"main", "kitchen", "retail"}
      and all(kept[m["title"]][:2] == (m["score"], m["rank"]) for m in main_list)
      and all(json.loads(v[3]) for v in kept.values()))
kitchen = json.loads(paths.lane_matches("kitchen").read_text())["matches"]
retail = json.loads(paths.lane_matches("retail").read_text())["matches"]
check("the main list holds only main jobs",
      {r["title"] for r in main_list} == {"Diesel Mechanic", "Senior Mechanic"})
check("levels come from the posting's words",
      {r["title"]: r["level"] for r in main_list}["Senior Mechanic"] == "level 4")
check("no level picked: the old even mix", cfg["score"]["level_adjust"]
      == profile.level_boosts(""))


def with_level(lines, adjust="auto"):
    """The settings, and what the main list becomes, for another level."""
    text = paths.PROFILE.read_text()
    paths.PROFILE.write_text(text.replace("level: default", lines, 1))
    try:
        raw = main.load_yaml(paths.CONFIG)
        raw["score"]["level_adjust"] = adjust
        c = main.apply_profile(raw)
    finally:
        paths.PROFILE.write_text(text)
    keep = {p: p.read_bytes() for p in paths.OUTPUT_DIR.rglob("*") if p.is_file()}
    rank.run(c, vectors)
    out = json.loads(paths.MATCHES_JSON.read_text())["matches"]
    for p, b in keep.items():
        p.write_bytes(b)
    return c["score"], {r["title"]: r for r in out}


sc, got = with_level("level: level 4\nhide_far_levels: false")
check("your own level gets the biggest boost",
      got["Senior Mechanic"]["adj"]["level"] == 0.1 and len(got) == 2)
sc, got = with_level("level: entry\nhide_far_levels: true")
check("far levels are hidden when asked", "Senior Mechanic" not in got)
sc, got = with_level("level: entry", {"level 4": 0.07})
check("numbers in config.yaml win", sc["level_adjust"] == {"level 4": 0.07})
check("a boosted level is always judged", "staff+" not in score._skip_levels(
    lanes.Lane(lanes.MAIN, {"score": {"level_adjust": profile.level_boosts("senior")}},
               vectors, builder=True)))
check("the level table matches the years the scorer uses",
      [job for _, job, *_ in profile.LEVELS] == list(score.LEVELS[1:])
      and [int(y.split()[-2]) for *_, y, _ in profile.LEVELS[:-1]]
      == list(score.DEFAULT_MAX_YEARS.values()))
check("the kitchen list holds the cook and the chef",
      {r["title"] for r in kitchen} == {"Prep Cook", "Sous Chef"})
check("the retail list holds the cashier", len(retail) == 1)
cook = next(r for r in kitchen if r["title"] == "Prep Cook")
check("health coverage is read from the posting", cook["healthcare"] == "yes")
check("...and is 'not listed' when it isn't", next(
    r for r in kitchen if r["title"] == "Sous Chef")["healthcare"] == "not listed")
for want, lines in {
        "no": ("We do not offer health insurance.", "We do not offer healthcare",
               "We don\u2019t currently offer medical, dental, or vision insurance.",
               "We do **not** offer health benefits.", "Health insurance: No",
               "Medical, dental and vision insurance are not offered.",
               "No PTO, health insurance, or 401(k).", "W2 contract, no Benefits.",
               "This role is not eligible for health insurance.",
               "Benefits Eligible: No", "This position is not benefits eligible."),
        "yes": ("Benefits including but not limited to medical, dental, and vision.",
                "Health coverage at no cost to you.",
                "No experience required, health insurance provided.",
                "We do not offer visa sponsorship, but we offer health insurance.",
                "Health insurance is not available until day 90.",
                "No health insurance premiums for employees.",
                "You won't have to worry about health insurance.",
                "Medical and dental insurance. Relocation is not provided.",
                "* Health insurance\n* No weekends",
                "Interns are not eligible for benefits. Staff get health insurance."),
        "not listed": ("The pay range does not include equity or benefits.",
                       "Relocation benefits are not provided.",
                       "No healthcare experience required.")}.items():
    wrong = [x for x in lines if rank.healthcare({"title": "Cook", "description": x}) != want]
    check(f"health coverage: '{want}' is read from the whole sentence {wrong or ''}".strip(),
          not wrong)
listed = tailor.listed_skills(
    "Worked at a bakery, for two years, on the early shift\n\n"
    "Languages: Python, SQL, C\nTools: Excel, <tag>, LLM Pipelines (Ollama), and Git.\n\n"
    "Hobbies: chess, hiking")
check("the skills your resume lists are read around <tag>", listed == [
    "Python", "SQL", "C", "Excel", "LLM Pipelines", "Ollama", "Git"])
check("a skill that repeats one on the resume is spotted", all(
    tailor.repeats(x, listed) for x in ("SQL Reporting", "sql queries", "Python-Based Tools",
                                        "Excel Dashboards", "LLMs", "Git", "Ollama")))
check("...and a different one isn't", not any(
    tailor.repeats(x, listed) for x in ("Embedded Python", "Azure SQL", "NoSQL", "C++",
                                        "CAD", "GitHub Actions", "Reporting")))
check("the skills offered leave repeats out, and the next one takes the place",
      score.filter_candidates(["SQL Reporting", "Welding", "Excel Macros", "Forklift"],
                              "", set(), listed) == ["Welding", "Forklift"])
check("no resume template: nothing is listed", tailor.listed_skills("SKILLS: Excel, SQL") == [])


def dense(why, most=3000):
    """An Ollama that takes `most` letters; what it was sent, and what came of it."""
    sent, real = [], score._post

    def post(host, path, payload, kind="judge"):
        sent.append(len(payload["prompt"]))
        if sent[-1] <= most:
            return {"embedding": [1.0]}
        r = requests.Response()
        r.status_code, r._content = 500, why.encode()
        raise requests.HTTPError("500", response=r)
    score._post = post
    try:
        return sent, score.embed("", "", "x" * 9000)
    except requests.HTTPError:
        return sent, None
    finally:
        score._post = real


for why in ("the input length exceeds the context length",
            "input (2329 tokens) is too large to process"):
    check(f"a posting too long for the resume match is cut, not lost: {why}",
          dense(why) == ([6000, 4500, 3375, 2531], [1.0]))
check("...but any other error is still one", dense("model crashed") == ([6000], None))
check("...and it doesn't go on for ever", dense("exceeds", 0)[1] is None)
check("pay is shown in the posting's own unit", cook["pay"] == "$18–$20/hr")
page = paths.MATCHES_HTML.read_text()
check("every list is on the page", all(
    f'id="{x}"' in page for x in ("main", "kitchen", "retail")))
raw = main.load_yaml(paths.PROFILE)
raw["lanes"]["kitchen"].update(search_terms=["Line Cook", "Kitchen Manager"], tag_words="auto")
raw["lanes"]["retail"].pop("tag_words")
SAVED = paths.PROFILE.read_text()
paths.PROFILE.write_text(yaml.safe_dump(raw))
auto = main.apply_profile(main.load_yaml(paths.CONFIG))
paths.PROFILE.write_text(SAVED)
sorted_to = {t: lanes.pick(lanes.load(auto, auto["vectors"]), t).name for t in (
    "Line Cook", "Line Cooks - Downtown", "Cook II", "Kitchen Managers", "Cashiers",
    "Project Manager", "Cooking Software Engineer", "Diesel Mechanic")}
check("jobs are sorted by the job titles alone, one or many", list(sorted_to.values()) == [
    "kitchen"] * 4 + ["retail"] + ["main"] * 3)
folder = paths.RESUMES / lanes.slot("kitchen")
check("a bridge list gets a clean copy of the resume",
      "<tag>" not in (folder / "resume.txt").read_text())
geo.requests = None                  # from here on, asking anyone fails
near = geo.Locator("1 Main St, Philadelphia, PA 19103")
near.cache["city"] = {"Philadelphia, PA": [39.95, -75.16], "Austin, TX": [30.27, -97.74]}
near.dirty = False
check("the address is found without going online",
      near.city_miles({"location": "Philadelphia, PA"}) < 3
      and 1400 < near.city_miles({"location": "Austin, TX, US"}) < 1450)
check("no two jobs share a resume folder", len({lanes.job_slot(n, 1) for n in (
    lanes.MAIN, "janitor", "kitchen", "kids")} | {lanes.job_slot("main", 9, True)}) == 5
      and lanes.job_slot(lanes.MAIN, 1) == "J01")
text = paths.PROFILE.read_text()
check("without top_n in the profile, config.yaml decides", settings.build_top_n() == 10)
paths.PROFILE.write_text(text + "\ntop_n: 7   # mine\n")
seen = main.apply_profile(main.load_yaml(paths.CONFIG))["score"]
check("top_n in the profile sets the list and the resumes",
      seen["top_n"] == 7 and settings.build_top_n() == 7)
paths.PROFILE.write_text(text)
used = []
for where in ("USA", "UK"):
    paths.PROFILE.write_text(text.replace("country: USA", f"country: {where}\nhome: 19103"))
    used.append(main.apply_profile(main.load_yaml(paths.CONFIG))["score"].get("home"))
paths.PROFILE.write_text(text)
check("the address counts in the USA only", used == ["19103", None])
check("no home address, no distance lookups",
      geo.Locator("").city_miles({"location": "Austin, TX"}) is None
      and not (paths.OUTPUT_DIR / "geo.json").exists())

# a second run has nothing to do, and says so
told.clear()
check("nothing is judged twice", score.run(cfg, vectors, None,
                                           lambda c, s: told.append(c)) == 0
      and told == [0])

# how a job pays, from the board's fields and the posting's own words
def posting(desc="", title="Mechanic", **kw):
    return {"title": title, "description": desc, "company": "Acme", **kw}


check("hourly and commission only jobs are recognized", all(map(scrape.not_salaried, (
    posting("Pay: $20 - $33 per hour"), posting("Hourly Pay Range: $19.29-$22.05"),
    posting("Starts at $15/hr"), posting(interval="hourly", min_amount=18),
    posting("Status: Non-Exempt"), posting("This is an hourly position."),
    posting(title="Tech 2 - Hourly"), posting("This role is 100% commission."),
    posting("$90,000 - $150,000, commission only", interval="yearly")))))
check("salaried jobs and ones that don't say are kept", not any(map(scrape.not_salaried, (
    posting("$60,000 - $80,000 a year"), posting(), posting("Great team, base + commission"),
    posting("$60,000 - $80,000 a year, about $29 - $38 per hour"),
    posting("Non-exempt branch roles may earn bonuses"),
    posting("This is not a commission only role"),
    posting(interval="yearly", min_amount=60000), {}))))
check("low hourly pay counts against the floor",
      scrape.under_floor(posting("$9 - $11 per hour"), 31200)
      and scrape.salary_bounds(posting("plus a $8/hr shift differential")) is None)

# pay in other countries, in lines copied from real postings
for where, line, want in (
        ("UK", "Pay: £16.00-£20.00 per hour", (33280, 41600)),
        ("UK", "Pay: £36,000.00-£38,000.00 per year", (36000, 38000)),
        ("Ireland", "Salary: €36,605 per annum. Hours: 39 per week.", (36605, 36605)),
        ("Germany", "Gehalt: 15,00€ - 18,00€ pro Stunde", (31200, 37440)),
        ("Germany", "Gehalt: 2.800,00€ - 3.200,00€ pro Monat", (33600, 38400)),
        ("India", "Pay: ₹25,000.00 - ₹40,000.00 per month", (300000, 480000)),
        ("Spain", "Sueldo: 1.500,00€-1.800,00€ al mes", (18000, 21600)),
        ("France", "Rémunération : 1\u202f900,00€ à 2\u202f100,00€ par mois", (22800, 25200)),
        ("Canada", "Pay: $19.00-$21.00 per hour", (39520, 43680)),
        ("Spain", "Sueldo: 7,50€-10,00€ la hora", (15600, 20800)),
        ("India", "* Annual bonus\n\nPay: ₹25,000.00 - ₹30,000.00 per month", (300000, 360000)),
        ("India", "Pay is good. Bonus:\n₹5,000.00 per month", None),
        ("Germany", "steuerfreier Sachbezug i.H.v 30€ über die Karte", None),
        ("Germany", "Monatlich 50 € Gutschein", None),
        ("UK", "raised $20,000,000 - $30,000,000", None),
        ("USA", "Pay: £16.00-£20.00 per hour", None)):
    got = scrape.salary_bounds(posting(line), where)
    check(f"{where}: {line[:38]}", got == want or print("   got", got))
check("hourly is recognized there too",
      scrape.not_salaried(posting("Gehalt: 15,00€ - 18,00€ pro Stunde"), "Germany")
      and not scrape.not_salaried(posting("Pay: ₹25,000 - ₹40,000 per month"), "India"))
check("pay in another currency is never held against a job",
      not scrape.under_floor(posting(currency="USD", min_amount=50000, max_amount=50000,
                                     interval="yearly"), 60000, "UK")
      and scrape.under_floor(posting(currency="GBP", min_amount=50000, max_amount=50000,
                                     interval="yearly"), 60000, "UK"))
check("the page shows the local currency", rank._fmt_pay((30000, 35000), "GBP")
      == "£30,000–£35,000" and rank.pay_text(posting(
          currency="EUR", min_amount=14.5, max_amount=18, interval="hourly"))
      == "€14.50–€18/hr")
# Ollama stopping in the middle of a run: wait for it, ask again, else say so
class Reply:
    def raise_for_status(self): pass
    def json(self): return {"response": "{}", "prompt_eval_count": 9000}


asked, down = [], [2]


def flaky(url, json=None, timeout=0):
    if down[0] > 0:
        down[0] -= 1
        raise score.requests.ConnectionError("Remote end closed connection")
    asked.append((json or {}, url))
    return Reply()


real_requests = score.requests.post, score.requests.get, score.time.sleep
score.requests.post = score.requests.get = flaky
score.time.sleep, score._post = lambda s: None, real_post
real_memory, score.memory_gb = score.memory_gb, lambda: 14
got = score._post("http://o", "/api/generate", {"prompt": "one"})
check("Ollama stopped: it waits until it is back and asks again",
      got["prompt_eval_count"] == 9000 and asked[-1][0] == {"prompt": "one"})
asked.clear()
for _ in range(7):
    score._judge("http://o", "m", "a job", 8192)
unloads = [i for i, (sent, _) in enumerate(asked) if sent.get("keep_alive") == 0]
check("the model is started fresh now and then, so its old prompts can't fill the memory",
      unloads == [6, 13] and len(asked) == 7 * 2 + 2)
asked.clear()
score.memory_gb = lambda: 62
for _ in range(7):
    score._judge("http://o", "m", "a job", 8192)
check("...but with plenty of memory it stays loaded the whole run",
      not any(sent.get("keep_alive") == 0 for sent, _ in asked) and len(asked) == 14)
score.memory_gb = real_memory
check("the memory of the computer can be read", score.memory_gb() > 1)
down[0], score.COMES_BACK = 10 ** 6, 0.05
try:
    score._post("http://o", "/api/generate", {})
    gone = False
except score.OllamaGone:
    gone = True
check("...and when it stays away, that is said instead of trying every job", gone)
score.requests.post, score.requests.get, score.time.sleep = real_requests
score._post = ai
from core import review  # noqa: E402
check("the reasons to pick from after an OK or a Bad", review.reasons()
      == list(review.DEFAULT_REASONS.items()) and dict(review.reasons())["Weak mission"] == "mission")
check("pay with something on top is still pay, a bonus or an overtime rate is not",
      [scrape.pay_from_text(x) for x in (
          "* $28\\.00\\-$50\\.00/hour DOE \\+ ample overtime", "$60,000 - $80,000 plus bonus",
          "Sign-on bonus: $20,000 - $25,000", "Overtime rate: $45 per hour",
          "$45 per hour overtime rate")]
      == [(28 * 2080, 50 * 2080), (60000, 80000), None, None, None])
check("pay only written in the posting's words is shown too, like on the page",
      [rank.pay_text(posting(words), where) for words, where in (
          ("Pay: $18.50 - $21 per hour", "USA"), ("Salary range: $52,000 - $61,000", "USA"),
          ("We cook good food", "USA"), ("Gehalt: 15,00€ - 18,00€ pro Stunde", "Germany"))]
      == ["$18.50–$21/hr", "$52,000–$61,000/yr", "not listed", "€15–€18/hr"])

# entry only: nothing above it is saved, and bridge lists keep their own jobs
fresh = {"score": {"entry_only": True}, "scrape": {}, "lanes": cfg["lanes"]}
above = score.entry_gate(fresh)
check("entry only turns away what a fresh grad can't get", all(map(above, (
    posting(title="Senior Mechanic"), posting(title="Mechanic II"),
    posting("5+ years of experience"), posting(title="Mechanic Intern"),
    posting("3+ years of experience required", title="Mechanic I")))))
check("...and keeps the rest", not any(map(above, (
    posting(), posting(title="Junior Mechanic"), posting(title="Mechanic I"),
    posting("1+ years of experience"), posting("2+ years of experience"),
    posting("1-3 years of experience"), posting(title="Senior Prep Cook")))))
check("...and does nothing when off", not score.entry_gate(cfg)(posting(title="Senior X")))
sc, got = with_level("level: entry\nentry_only: true")
fresh["score"]["internships"] = True
above = score.entry_gate(fresh)
check("internships come along when wanted, also asking for years of college", not any(map(
    above, (posting(title="Mechanic Intern"), posting("2+ years of college", title="Co-op")))))
check("...and nothing else does", above(posting(title="Senior Mechanic"))
      and above(posting("5+ years of experience")))
wanted, _ = with_level("level: entry\nentry_only: true\ninclude_internships: true\n"
                       "hide_far_levels: true")
check("they rank just below entry level, and hiding far levels keeps them",
      wanted["level_adjust"]["intern"] == 0.05 and "intern" in wanted["level_filter"])
alone, _ = with_level("level: entry\ninclude_internships: true")
check("without fresh grad the question does nothing", alone["level_adjust"]["intern"] == -0.15
      and not alone["internships"])
check("entry only applies to jobs already saved", "Senior Mechanic" not in got
      and "Diesel Mechanic" in got)
check("salary only never spreads to a bridge list", not any(
    ln.cfg["score"]["salary_only"] for ln in lanes.load(
        {**cfg, "score": {**cfg["score"], "salary_only": True}}, vectors)[1:]))

# avoid: a yes drops the job from that list only
cfg["lanes"]["kitchen"]["avoid"] = {"nights": "Would I work nights?"}
ai.avoid = ("Sous Chef",)
score.run(cfg, vectors)
rank.run(cfg, vectors)
left = json.loads(paths.lane_matches("kitchen").read_text())["matches"]
check("a job with work you want no part of is dropped",
      {r["title"] for r in left} == {"Prep Cook"})

# the job limit is shared between the searches, and nothing found is wasted
asked = []


def boards(per_term):
    def fake(search_term, results_wanted=0, **kw):
        asked.append(results_wanted)
        rows = min(per_term.get(search_term, 0), results_wanted)
        return pd.DataFrame([{
            "job_url": f"https://x.example/{search_term}/{i}", "site": "indeed",
            "title": search_term, "company": f"Co {i}", "description": "x",
            "date_posted": time.strftime("%Y-%m-%d")} for i in range(rows)])
    return fake


def scraped(limit, per_term, **scoring):
    jobspy.scrape_jobs = scrape.scrape_jobs = boards(per_term)
    paths.JOBS.write_text("")
    paths.SEEN.unlink(missing_ok=True)
    n = scrape.run({"score": scoring,
                    "scrape": {"sites": ["indeed"], "max_jobs": limit,
                               "search_terms": list(per_term), "hours_old": 24}})
    rows = [json.loads(x) for x in paths.JOBS.read_text().splitlines()]
    return n, [sum(r["search_term"] == t for r in rows) for t in per_term]


check("a busy first title leaves room for the bridge list",
      scraped(10, {"Analyst": 50, "Cook": 50}) == (10, [5, 5]))
check("room the others leave is used", scraped(10, {"Analyst": 50, "Cook": 2})
      == (10, [8, 2]) and scraped(10, {"Analyst": 3, "Cook": 50}) == (10, [3, 7]))
check("a limit smaller than the number of titles holds",
      scraped(2, {"A": 5, "B": 5, "C": 5}) == (2, [1, 1, 0]))

asked.clear()
check("a blank limit takes everything the boards have",
      scraped(None, {"Analyst": 700, "Cook": 300}) == (1000, [700, 300])
      and asked == [1000, 1000])
asked.clear()
check("your limit is the only one: 500 from one title is 500",
      scraped(500, {"Analyst": 700}) == (500, [500]) and asked == [1000])


def limit_after(line, in_config=250):
    """The job limit a run gets from this line of profile.yaml."""
    text = paths.PROFILE.read_text()
    paths.PROFILE.write_text(text.replace("max_jobs: 100\n", line))
    try:
        raw = main.load_yaml(paths.CONFIG)
        raw["scrape"]["max_jobs"] = in_config
        return scrape.budget(main.apply_profile(raw))
    finally:
        paths.PROFILE.write_text(text)


none = float("inf")
check("blank and 0 mean no limit, whatever config.yaml says",
      [limit_after(x) for x in ("max_jobs:\n", "max_jobs: 0\n", "max_jobs: 40\n", "")]
      == [none, none, 40, 250] and limit_after("", None) == none)


class Site:
    def __init__(self, jobs):
        self.jobs, self.left = jobs, []

    def run(self, cfg, results, should_cancel):
        self.left.append(scrape.budget(cfg))
        return min(self.jobs, self.left[-1])


def every_site(limit):
    sites = [Site(300), Site(400), Site(50)]
    real, pipeline.SOURCES = pipeline.SOURCES, tuple(
        zip(("lever", "jobspy", "builtin"), sites))
    try:
        return pipeline.scrape_all({"scrape": {"max_jobs": limit}}), \
            [s.left for s in sites]
    finally:
        pipeline.SOURCES = real


check("without a limit every site is searched, the last one too",
      every_site(None) == (750, [[none]] * 3))
check("a limit still counts all sites together",
      every_site(500) == (500, [[500], [200], []]))

check("with entry only on, senior jobs use none of the job limit",
      scraped(10, {"Senior Analyst": 50, "Analyst": 50}, entry_only=True)
      == (10, [0, 10]))

# LinkedIn: the page of a job we would turn away anyway isn't downloaded
fetched = []
linkedin.LinkedIn._process_job = lambda self, card, job_id, full: fetched.append(full)
li = linkedin._KnownAwareLinkedIn.__new__(linkedin._KnownAwareLinkedIn)
li.base_url = "https://x.example"
linkedin.Pager({}, 24, set(), above)
for title in ("Senior Mechanic", "Mechanic I"):
    li._process_job(BeautifulSoup(
        f'<div><span class="sr-only"> {title} </span><h4 class='
        '"base-search-card__subtitle"><a>Acme</a></h4></div>', "html.parser"), "1", True)
check("LinkedIn pages of senior jobs are not downloaded", fetched == [False, True])


for city, land, asked in (("Denver, CO", "USA", "Denver, CO"), ("Denver, CO", None, "Denver, CO"),
                          ("Valencia", "Spain", "Valencia, Spain"),
                          ("Birmingham", "UK", "Birmingham, United Kingdom"),
                          ("London, England", "UK", "London, England"),
                          ("Valencia, spain", "Spain", "Valencia, spain"),
                          ("Singapore", "Singapore", "Singapore"), ("", "France", "France")):
    got = linkedin.Pager({"location": city, "country_indeed": land}, 24, set()).kw["location"]
    check(f"LinkedIn is asked for {asked!r} ({city!r}, {land})", got == asked)


def pages_read(total, known=0, **kw):
    """How many of `total` results a search reads when the first `known` are old."""
    pager = linkedin.Pager({}, 24, {f"u{i}" for i in range(known)}, above)
    read = []

    def page(term, offset):
        read.append(offset)
        return pd.DataFrame([{"job_url": f"u{i}", "title": "Mechanic I", "company": "A",
                              "description": "Fix things."}
                             for i in range(offset, min(total, offset + 10))]), ""
    pager._page = page
    got = pager.search("Mechanic", 1000, **kw)
    return len(read) * 10, len(got)


check("LinkedIn: no job limit reads everything", pages_read(362) == (370, 362))
check("...with one, it stops when your limit is full",
      pages_read(600, enough=40) == (40, 40) and pages_read(900, enough=500) == (500, 500))
check("...and reads on past the ones you already have",
      pages_read(600, known=300, enough=40) == (340, 340))

check("a state is read from the location", us_state("Philadelphia, PA")
      == "Pennsylvania" and us_state("Austin, Texas") == "Texas"
      and us_state("Toronto, ON") == "")


def built_in(limit, found=30):
    """Jobs kept and job pages opened when every other job it finds is excluded."""
    opened, real = [], {n: getattr(builtin, n) for n in
                        ("_get", "_parse_cards", "_json_ld", "_normalize")}
    nap, builtin.timing.sleep = builtin.timing.sleep, lambda s: None
    cards = [[{"job_url": f"b{i}", "title": "Mechanic"} for i in range(found)]]
    builtin._get = lambda session, url, delay: (opened.append(url),
                                                type("Page", (), {"text": ""}))[1]
    builtin._parse_cards = lambda text, site: cards.pop() if cards else []
    builtin._json_ld = lambda text: {"a": 1}
    builtin._normalize = lambda stub, node, site, today: {
        **stub, "company": "Acme" if int(stub["job_url"][1:]) % 2 else "Badcorp",
        "description": "Fix things.", "scraped_at": today}
    paths.JOBS.write_text("")
    paths.SEEN.unlink(missing_ok=True)
    try:
        n = builtin.run({"scrape": {"max_jobs": limit, "search_terms": ["Mechanic"],
                                    "hours_old": 24, "exclude": ["Badcorp"]}})
        return n, len(paths.JOBS.read_text().splitlines()), \
            sum(u.startswith("b") for u in opened)
    finally:
        builtin.timing.sleep = nap
        for name, fn in real.items():
            setattr(builtin, name, fn)


check("Built In: a job it turns away doesn't use up the limit", built_in(5) == (5, 5, 10))
check("...and without a limit it opens every one", built_in(None) == (15, 15, 30))
cfg["scrape"]["country_indeed"] = "Canada"
check("Built In skips itself outside the US", builtin.run(cfg) == 0)
note = outreach.render({"company": "Acme", "title": "Mechanic",
                        "description": "secret clearance required"})
check("the note signs with the resume's name and claims nothing",
      note.strip().endswith("-John Doe") and "clearance" not in note)

from core import company  # noqa: E402

SHOP = "Weldo makes robots that weld car parts for small factories. Founded in 2019."
check("the company's half of the note stays with what the company says", [
    outreach.checked(x, SHOP) for x in (
        "make robots that weld car parts for small factories.", "You make robots for factories",
        "make 500 robots for factories", "I love robots for factories", "",
        "sell insurance policies to dentists everywhere", "make robots")] == [
    "make robots that weld car parts for small factories", "make robots for factories",
    "", "", "", "", ""])
acme = {"company": "Weldo", "title": "Mechanic", "site": "workatastartup",
        "company_description": f"<p>{SHOP}</p>"}
company.Lookup.about = look_up
real, asked = score.generate_json, []
score.generate_json = lambda host, model, prompt: asked.append(prompt) or {
    "you": "make robots that weld car parts."}
note = outreach.render(acme, outreach.what_they_do(acme))
check("the note says what the company does", "I'm interested because you make robots that weld "
      "car parts.\n" in note and SHOP in asked[0] and "<" not in note)
check("...and leaves that sentence out when nothing is known", outreach.what_they_do(
    {"company": "Nobody"}) == "" and "interested" not in outreach.render({"company": "Nobody"})
    and len(asked) == 1)


def down(*_):
    raise OSError("no Ollama")


score.generate_json = down
check("...or when Ollama can't be reached", outreach.what_they_do(acme) == "")
score.generate_json, company.Lookup.about = real, lambda self, job: ""
from core.sources import waas  # noqa: E402
got = waas._normalize({"name": "Acme", "one_liner": "Robots.", "hiring_description": "We weld.",
                       "website": "https://acme.example", "team_size": 12}, {"title": "X"}, "")
check("Work at a Startup says what the company is and how big", (
    got["company_description"], got["company_url_direct"], company.Lookup._listed(got))
    == ("Robots. We weld", "https://acme.example", "12"))

# postdoctoral positions need a PhD: skipped, unless you include or search for them
names = ("Postdoctoral Fellow", "Post-Doc, Chemistry", "Post Doctoral Associate", "Postdocs")
check("a postdoctoral position is known by its title", all(map(main.profile.is_postdoc, names))
      and not any(map(main.profile.is_postdoc, ("Doctor", "Post Office Clerk", "Documents", None))))
off = {"score": {"skip_postdocs": True}, "scrape": {}, "lanes": cfg["lanes"]}
check("they are not even saved", all(score.entry_gate(off)(posting(title=t)) for t in names)
      and not score.entry_gate(off)(posting(title="Senior Mechanic")))
check("...unless you search for them", [with_level(x)[0]["skip_postdocs"] for x in (
    "level: entry", "search_terms: [Postdoctoral Fellow]")] == [True, False])

# remote, hybrid or on site: from the posting's own words, not the board's guess
from core import workplace  # noqa: E402

for text, where in (
        ("This is a fully remote role.", "remote"), ("Location: Remote (US)", "remote"),
        ("Hybrid schedule, 3 days in the office.", "hybrid"), ("#LI-Hybrid", "hybrid"),
        ("Two remote days a week.", "hybrid"), ("A hybrid of office and remote work", "hybrid"),
        ("Skilled in remote sensing.", "local"), ("Work with our remote offices.", "local"),
        ("This is not a remote internship.", "local"), ("Hybrid Azure and a hybrid engine", "local"),
        ("We hire on-site, hybrid or remote.", "local"), ("Fix brakes in our shop.", "local")):
    got = workplace.of(posting(title="Mechanic", description=text, site="linkedin",
                               is_remote="remote" in text.lower()))
    check(f"{where}: {text}", got == where)
check("a title or a site that says so is believed", [workplace.of(posting(**x)) for x in (
    {"title": "Mechanic (Remote)", "description": "x"}, {"title": "Hybrid Mechanic", "description": "x"},
    {"title": "Mechanic", "description": "x", "site": "builtin", "is_remote": True},
    {"title": "Mechanic", "description": "x", "workplace": "hybrid"})]
    == ["remote", "hybrid", "remote", "hybrid"])
near = geo.Locator("")
near.home, center, geo.city_center = (39.95, -75.16), geo.city_center, lambda city, known: (37.77, -122.42)
sf = {"title": "Mechanic", "location": "San Francisco, CA", "is_remote": True, "site": "linkedin"}
check("a hybrid job far away has its miles counted, a fully remote one doesn't", [
    near.city_miles({**sf, "description": d}) for d in ("This is a hybrid role.",
                                                        "This is a fully remote role.")][1] is None
    and near.city_miles({**sf, "description": "This is a hybrid role."}) > 2000)
geo.city_center = center

# senior jobs, workplaces and job types: skipped before grading, on the main list only
sc = with_level("level: level 2\nworkplaces: [local, hybrid]\njob_types: [full time]")[0]
check("senior jobs are skipped below level 3 without asking for it", sc["skip_senior"] is True
      and with_level("level: level 2\nskip_senior: false")[0]["skip_senior"] is False
      and with_level("level: level 3")[0]["skip_senior"] is False)
check("each thing you don't want has its reason", [score.unwanted(posting(**x), sc) for x in (
    {"title": "Senior Mechanic"}, {"title": "Mechanic", "description": "7+ years of experience"},
    {"title": "Mechanic", "description": "A fully remote role"},
    {"title": "Mechanic", "job_type": "parttime"},
    {"title": "Mechanic", "job_type": "FULL_TIME, contract"}, {"title": "Mechanic"})]
    == ["senior jobs"] * 2 + ["jobs with another workplace (remote, hybrid or on site)",
                              "other job types", "", ""])
check("a posting without its text yet isn't judged by its workplace", score.unwanted(
    {"title": "Mechanic", "description": None}, {"workplaces": ["remote"]}) == "")
own = score.own_title_words(["Project Manager"])
check("a word from your own job titles isn't senior", own == ["manager"] and [
    score.unwanted(posting(title=t), {"skip_senior": True, "own_title_words": own})
    for t in ("Project Manager", "Senior Project Manager")] == ["", "senior jobs"])
check("far levels are skipped before grading too", score.unwanted(
    posting(title="Director of Repairs"), {"level_filter": ["entry", "unstated"]}) != "")
main_too = {"level": "level 1", "workplaces": ["remote"], "job_types": ["contract"]}
raw = yaml.safe_load(paths.PROFILE.read_text())
raw.update(main_too, lower_words=["night shift"], distance_boost=True,
           home="1 Main St, Philadelphia, PA 19103")
raw["lanes"]["kitchen"]["max_miles"] = 8
kept_profile = paths.PROFILE.read_text()
paths.PROFILE.write_text(yaml.safe_dump(raw))
try:
    c = main.apply_profile(main.load_yaml(paths.CONFIG))
finally:
    paths.PROFILE.write_text(kept_profile)
m, k, r = (ln.cfg["score"] for ln in lanes.load(c, c.pop("vectors")))
check("bridge lists don't take over the main list's workplace, job type or senior rule",
      (m["skip_senior"], m["workplaces"], m["job_types"]) == (True, ["remote"], ["contract"])
      and not any(x[y] for x in (k, r) for y in ("skip_senior", "workplaces", "job_types")))
check("a bridge list has its own maximum distance, with its own parts", k["max_miles"] == 8
      and k["distance_adjust"][-1][0] == 8 and m["max_miles"] == r["max_miles"] == 25)
check("words that lower a score count on every list, in the title", all(
    x["title_adjust"] == {"night shift": -0.1} for x in (m, k, r)))

# !edit: the bot asks start.py for the window, and says so when nobody answers
import asyncio  # noqa: E402
from core import bot  # noqa: E402

nap, said, waits = asyncio.sleep, [], []


async def send(text):
    said.append(text)


async def looked(s):
    waits.append(paths.OPEN_SETUP.read_text())
    if answered:
        paths.OPEN_SETUP.unlink()
    await nap(0)


bot.asyncio.sleep = looked
answered = True
asyncio.run(bot.open_setup(send, "search"))
check("!edit asks for the page and says the window is open",
      waits == ["search"] and "open on your computer" in said[0])
answered = False
asyncio.run(bot.open_setup(send, "edit"))
check("...or that its terminal was closed, and what to do", "start automatch again" in said[1]
      and "`!edit`" in said[1] and not paths.OPEN_SETUP.exists())
before = len(waits)
asyncio.run(bot.open_setup(send, "search", True))
check("...and not during a run", "a run is going" in said[2] and "`!search`" in said[2]
      and len(waits) == before and not paths.OPEN_SETUP.exists())

# a dead site login: repaired on your computer first, you are only asked when that fails
class Chat:
    async def send(self, text, view=None):
        said.append(text)


class Cancel:
    is_set = staticmethod(lambda: False)


class Asked:
    """The buttons, clicked in this order."""
    clicks, opens = [], []

    def __init__(self, owner, can_open=False):
        Asked.opens.append(can_open)

    async def wait(self):
        self.choice = Asked.clicks.pop(0)


async def fixer(how, wait):
    fixes.append(how)
    if how == works:
        alive.append(1)
    return there


bot.asyncio.sleep, bot.SessionView, real_fix = nap, Asked, bot.fix_logins
bot.fix_logins, bot._session_report = fixer, lambda: "" if alive else "signed out"
results = []
for works, there, clicks in (("quiet", True, []), ("window", True, ["window"]),
                             ("never", False, ["skip"]), ("never", True, ["cancel"])):
    said, fixes, alive, Asked.clicks = [], [], [], list(clicks)
    results.append((asyncio.run(bot.ready_logins(Chat(), 1, Cancel)), fixes, said))
check("a dead login is repaired without asking you", results[0][:2] == (True, ["quiet"])
      and "signed in again" in results[0][2][-1])
check("...else one click opens the sign-in window on your computer",
      results[1][:2] == (True, ["quiet", "window"]) and Asked.opens == [True, False, True]
      and "Sign in on my computer" in results[1][2][1])
check("...or by hand, when the bot was started another way", results[2][0] is True
      and "--cookies" in results[2][2][1])
check("...and cancel stops the run", results[3][0] is False)


async def nobody(s):
    await nap(0)


bot.asyncio.sleep = nobody
check("nobody there to repair it: it says so, and leaves no file behind",
      asyncio.run(real_fix("quiet", 1)) is False and not paths.FIX_LOGINS.exists())
sample.done()
