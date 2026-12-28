"""profile.py: read and write config/profile.yaml, the user's own answers.

Shared by the setup window (setup_window.py), the terminal wizard (setup.py)
and the editors, so all of them write the same file. Standard library only:
they run on the user's computer, where the app's packages are not installed.

A question (a "metric") is a dict {name, weight, question, anchors}. A bridge
list is a dict {name, terms, words, salary, top_n, resume_match, avoid,
metrics}. Anything in the file the wizard doesn't know about (a setting added
by hand, a question with a `kind`) is kept exactly as it was.
"""
from __future__ import annotations

import json
import os
import re
from copy import deepcopy

from . import settings
from .text import singular
from .workplace import PLACES

STEPS = ("0.0", "0.2", "0.4", "0.6", "0.8", "1.0")
METRICS_MARKER = "# ====== YOUR SCORING METRICS ======"
LANES_MARKER = "# ====== YOUR BRIDGE LISTS ======"
METRICS_HELP = ["# question = what Ollama is asked; anchors = YOUR examples of",
                "# each score. weight: edit the number to make a metric count",
                "# more or less (1 = normal, 0.5 = half, 2 = double)."]

# Names the scorer already uses. A question called e.g. 'startup' would ask the
# AI for that answer twice, once as a number and once as a yes/no, and quietly
# corrupt every score.
RESERVED_NAMES = {"level", "keyword_candidates", "startup", "day_to_day",
                  "wildcard", "wild", "score", "cosine", "url", "vectors",
                  "rub", "keywords", "approved_hit", "title", "company",
                  "location", "date_posted", "scraped_at",
                  # written at rank time
                  "rank", "years_required", "miles", "sort_score",
                  "fit", "adj", "majors", "search_term",
                  # which lane judged the row (lanes.py)
                  "lane"}

INTERVIEW_ODDS = {
    "name": "interview_odds", "weight": 1,
    "question": "How likely am I to land an interview given my experience level?",
    "anchors": {
        "0.0": "my background barely matches this kind of role; I am not really qualified for it",
        "0.2": "only a little of what they want overlaps my skills, and they also want more experience or seniority than I have",
        "0.4": "I match some of the skills but there is a clear experience or seniority gap; a longer-shot stretch",
        "0.6": "they want more experience than I have, but I match most of the skills they list; a stretch worth applying to",
        "0.8": "I match most of the skills and my experience is about what they ask for",
        "1.0": "I match the skills and clearly meet or exceed the experience they ask for"}}

# what every new bridge list starts with; the user edits, removes or adds
BRIDGE_METRICS = [
    {"name": "hire_speed", "weight": 1,
     "question": "How fast would I likely be hired and start? I need a "
                 "paycheck soon, so quick, simple hiring beats a long process.",
     "anchors": {
         "0.0": "long formal process, several interview rounds, start dates months out",
         "0.2": "a standard corporate process with weeks of waiting",
         "0.4": "normal hiring with no sign of urgency, one or two interviews",
         "0.6": "a high-turnover job that is always hiring",
         "0.8": "says hiring now, several openings, or a start within two weeks",
         "1.0": "urgently hiring, immediate start, walk-in or same-day interviews"}},
    {"name": "pay", "weight": 1,
     "question": "How well does it pay? If no pay is listed, use what this "
                 "job usually pays where it is located.",
     "anchors": {
         "0.0": "minimum wage",
         "0.2": "a little above minimum wage",
         "0.4": "about average for hourly work in the area",
         "0.6": "somewhat above average for hourly work in the area",
         "0.8": "well above average for hourly work in the area",
         "1.0": "top pay for this kind of work"}},
]

# more ready-made questions, offered in the window under "Add a ready-made one"
EXAMPLE_METRICS = [
    INTERVIEW_ODDS,
    {"name": "free_time", "weight": 1,
     "question": "How much free time would this job leave me?",
     "anchors": {
         "0.0": "nights, weekends and on call all the time",
         "0.2": "50 hours or more most weeks",
         "0.4": "regular overtime or a rotating schedule",
         "0.6": "about 40 hours with some busy weeks",
         "0.8": "steady 40 hours, daytime, weekends free",
         "1.0": "under 40 hours or a schedule I set myself"}},
    {"name": "learning", "weight": 1,
     "question": "How much would I learn in this job?",
     "anchors": {
         "0.0": "the same simple task every day, like scanning boxes",
         "0.2": "a set routine; something new only when a machine or program changes",
         "0.4": "work I already know, with a new tool or task every few months",
         "0.6": "a new tool, method or product to learn most months",
         "0.8": "a different problem to figure out most weeks, like each customer's own setup",
         "1.0": "learning is the job itself: an apprenticeship, research, or building something new"}},
    {"name": "stability", "weight": 1,
     "question": "How steady is the paycheck from this job?",
     "anchors": {
         "0.0": "working for myself, finding my own clients, nothing guaranteed",
         "0.2": "commission only",
         "0.4": "contract or temporary work, like hourly through a staffing agency",
         "0.6": "a steady hourly job, or a salaried job at a less established company (10 years or newer, or its age is not stated)",
         "0.8": "a salaried job at an established company (stated to be in business for over 10 years)",
         "1.0": "any government job (city, county, state or federal), hourly and part time ones too"}},
    {"name": "adhd_friendly", "weight": 1,
     "question": "Would this job hold my attention with ADHD? Different things "
                 "every day, new problems and quick results are good. Go by the "
                 "actual duties, not words like fast-paced.",
     "anchors": {
         "0.0": "the same task all day, every day, like typing in forms or watching one machine",
         "0.2": "mostly reports, meetings and paperwork, or results that take many months",
         "0.4": "a set routine with a few different tasks in it",
         "0.6": "real projects on an existing product, at a steady pace",
         "0.8": "something different to fix, test or sort out most days, and I soon see if it worked",
         "1.0": "building and trying things nobody has done before, with hands-on testing every day"}},
    {"name": "ownership", "weight": 1,
     "question": "How much of the work would be mine from start to finish? Judge "
                 "by the duties, not words like ownership.",
     "anchors": {
         "0.0": "I do one step, then hand it to the next person",
         "0.2": "I carry out fixes that someone else picked",
         "0.4": "someone else designs it, and I build or run my part",
         "0.6": "I am handed a problem, then design and build the answer",
         "0.8": "I find the problem, pick the answer and build it",
         "1.0": "all of it is mine: find the problem, design the answer, build it and prove it works"}},
    {"name": "independence", "weight": 1,
     "question": "How much would I decide for myself in this job?",
     "anchors": {
         "0.0": "read from a script or follow a checklist all day",
         "0.2": "a supervisor hands me each task and checks it",
         "0.4": "the plan is set for me, but I choose how to do my part",
         "0.6": "I plan my own week and check in with a manager now and then",
         "0.8": "a whole project or area is mine, and nobody checks it week to week",
         "1.0": "I set my own goals and hours, and only the result matters"}},
    {"name": "low_stress", "weight": 1,
     "question": "How calm is a normal day in this job?",
     "anchors": {
         "0.0": "a rush all day, with strict quotas or angry customers",
         "0.2": "against the clock most shifts, like a cook through every dinner rush",
         "0.4": "a few busy peaks every day, with room to breathe between them",
         "0.6": "a steady pace, with a deadline now and then",
         "0.8": "mostly calm, with clear tasks and few surprises",
         "1.0": "quiet work at my own speed, like shelving books in a library"}},
    {"name": "downtime_good", "weight": 1,
     "question": "How much slow time would I have during a normal shift?",
     "anchors": {
         "0.0": "every minute is counted, like a packing line or back-to-back calls",
         "0.2": "busy the whole shift, apart from the set breaks",
         "0.4": "busy most of the day, with a few slow minutes here and there",
         "0.6": "about an hour a day with nothing pressing to do",
         "0.8": "long gaps between tasks, like the front desk of a quiet building",
         "1.0": "mostly waiting until I am needed, like a night guard"}},
    {"name": "downtime_bad", "weight": 1,          # for people who hate slow days
     "question": "How busy would I be kept during a normal shift?",
     "anchors": {
         "0.0": "mostly waiting until I am needed, like a night guard",
         "0.2": "long gaps between tasks, like the front desk of a quiet building",
         "0.4": "an hour or two a day with nothing pressing to do",
         "0.6": "a few slow stretches, but most of the day has work in it",
         "0.8": "busy nearly the whole day, with a few slow minutes here and there",
         "1.0": "always something to do, so the day flies by, like a busy kitchen"}},
    {"name": "working_alone", "weight": 1,
     "question": "How much would I work on my own, without customers or small talk?",
     "anchors": {
         "0.0": "customers all day, in person or on the phone, like a cashier or a call center",
         "0.2": "mostly customers, with short breaks from them, like a front desk",
         "0.4": "a busy floor where people talk all day to get the work done",
         "0.6": "the same team every day, and a few calls or meetings a week",
         "0.8": "one or two coworkers nearby, each on their own task",
         "1.0": "by myself nearly all day, like a night cleaner or a delivery route"}},
    {"name": "growth", "weight": 1,
     "question": "Where could this job take me in a few years?",
     "anchors": {
         "0.0": "nowhere: the same job at the same pay for years",
         "0.2": "a small raise every year, but no next step",
         "0.4": "a next step like shift lead, when someone leaves",
         "0.6": "clear levels with raises, like Technician I to III",
         "0.8": "they pay for training or school and promote from inside",
         "1.0": "it exists to lead somewhere, like an apprenticeship or a manager program"}},
    {"name": "helps_people", "weight": 1,
     "question": "How much good does this company's work do? Judge what it does, "
                 "not its slogans.",
     "anchors": {
         "0.0": "it takes advantage of people, like payday loans or junk calls",
         "0.2": "defense contractors and weapons, or fields like ads, gambling and tobacco",
         "0.4": "an ordinary shop, restaurant or office service",
         "0.6": "something people count on, like food supply, housing, power or transport",
         "0.8": "health care, safety, teaching or clean energy",
         "1.0": "a hard problem solved for many people, like a new medical treatment"}},
    *BRIDGE_METRICS,
]

# the countries Indeed has a site for, by JobSpy's names. JobSpy takes ten more
# (Bulgaria, Croatia, the Baltics ...), but Indeed has no jobs there
COUNTRIES = (
    "USA", "Canada", "UK", "Argentina", "Australia", "Austria", "Bahrain",
    "Belgium", "Brazil", "Chile", "China", "Colombia", "Costa Rica",
    "Czech Republic", "Denmark", "Ecuador", "Egypt", "Finland", "France",
    "Germany", "Greece", "Hong Kong", "Hungary", "India", "Indonesia",
    "Ireland", "Israel", "Italy", "Japan", "Kuwait", "Luxembourg", "Malaysia",
    "Mexico", "Morocco", "Netherlands", "New Zealand", "Nigeria", "Norway",
    "Oman", "Pakistan", "Panama", "Peru", "Philippines", "Poland", "Portugal",
    "Qatar", "Romania", "Saudi Arabia", "Singapore", "South Africa",
    "South Korea", "Spain", "Sweden", "Switzerland", "Taiwan", "Thailand",
    "Turkey", "Ukraine", "United Arab Emirates", "Uruguay", "Venezuela",
    "Vietnam")
_COUNTRY_ALIASES = {"us": "USA", "united states": "USA", "america": "USA",
                    "united states of america": "USA", "united kingdom": "UK",
                    "england": "UK", "scotland": "UK", "wales": "UK",
                    "great britain": "UK", "czechia": "Czech Republic"}

_PLAIN_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ,.;&/()'+_-]*$")
_YAML_WORDS = {"true", "false", "yes", "no", "on", "off", "null", "none", "y", "n", "~"}


# YOUR experience level: what profile.yaml calls it, the name of that level on a
# job (score.LEVELS), its label, its years (score.DEFAULT_MAX_YEARS) and the
# title words that mean it
FRESH_YEARS = 2     # "Fresh grad": a job asking for more years than this is not graded
LEVELS = (
    ("entry", "entry", "Entry", "0 to 1 year", "Junior, Associate, New Grad"),
    ("level 1", "level 1", "Level 1", "2 years", "Technician I, Early Career"),
    ("level 2", "level 2", "Level 2", "3 to 4 years", "Technician II, Mid Level"),
    ("level 3", "level 3", "Level 3", "5 years", "Technician III, Experienced"),
    ("level 4", "level 4", "Level 4", "6 to 9 years", "Senior, Lead, Manager"),
    ("senior", "staff+", "Senior", "10 years or more", "Staff, Principal, Director"))
JUNIOR = ("entry", "level 1", "level 2")    # who "Skip senior jobs" is for
# nobody picked a level: early levels first, the extremes last
NO_LEVEL = {"intern": -0.15, "entry": 0.1, "level 1": 0.1, "level 2": 0.1,
            "level 3": 0.0, "level 4": 0.0, "staff+": -0.15, "unstated": 0.0}


# How much each preference moves a job's score. `boosts:` in config.yaml changes any
# of them; the Config page of the setup window writes it
BOOSTS = {
    "target_level": 0.1, "each_level_away": -0.05,
    "internships_included": 0.05, "internships_not_included": -0.15,
    "distance_closest": 0.1, "distance_second": 0.05, "distance_third": 0.0,
    "distance_farthest": -0.05,
    "your_degree": 0.1, "avoided_degree": -0.1,
    "up_to_50_people": 0.1, "up_to_200_people": 0.05,
    "size_unknown_startup": 0.05,       # nobody says how big, but Ollama calls it one
    "boost_word": 0.1, "lower_word": -0.1}


def boosts() -> dict:
    """BOOSTS with your own numbers from config.yaml. One that isn't a number from
    -1 to 1 is left out: a typo there must not stop a run."""
    out, mine = dict(BOOSTS), settings.config().get("boosts")
    for key, value in (mine if isinstance(mine, dict) else {}).items():
        try:
            value = float(value)
        except (TypeError, ValueError):
            continue
        if key in out and -1 <= value <= 1:
            out[key] = value
    return out


def score_change(change: float) -> str:
    """'+0.10', '-0.05', '+0.175' or '0'."""
    s = f"{change:+.3f}"
    return (s[:-1] if s.endswith("0") else s) if round(change, 3) else "0"


def word_boost_says(b: dict) -> str:
    one = b["boost_word"]
    return (f"{score_change(one)} for one word, {score_change(one * 1.5)} for two, "
            f"{score_change(one * 1.75)} for three, and never more than "
            f"{score_change(one * 2)}")


def level_boosts(level: str, interns: bool = False, b: dict | None = None) -> dict:
    """How far each level moves a job when yours is `level`: the most for your own
    and a little less for every level away from it, up or down. Internships go
    last unless you want them (`interns`), and a job that states no level is left
    where it is. `b`: the numbers, when not the saved ones."""
    if not level:
        return dict(NO_LEVEL)
    b = b or boosts()
    at = [key for key, *_ in LEVELS].index(level)
    return {"intern": b["internships_included" if interns else "internships_not_included"],
            "unstated": 0.0,
            **{job: round(b["target_level"] + b["each_level_away"] * abs(i - at), 4)
               for i, (_, job, *_) in enumerate(LEVELS)}}


def near_levels(level: str, interns: bool = False) -> list:
    """The levels kept when the far ones are hidden: yours, one either way, and
    jobs that state none (dropping those would empty lists of hourly jobs, whose
    titles rarely say)."""
    at = [key for key, *_ in LEVELS].index(level)
    return [job for i, (_, job, *_) in enumerate(LEVELS)
            if abs(i - at) <= 1] + ["unstated"] + ["intern"] * interns


_POSTDOC = re.compile(r"(?i)\bpost[\s-]*doc(?:s|toral|torate)?\b")


def is_postdoc(title) -> bool:
    """A postdoctoral position, by its title: it needs a PhD."""
    return bool(_POSTDOC.search(str(title or "")))


def as_list(v) -> list:
    """A list however it was typed: yaml's own, or words with commas between."""
    return [w for w in (str(x).strip() for x in _as_list(v)) if w]


def some_of(raw, all_) -> list:
    """The ones picked, in their usual order. [] = no preference: all of them, or none
    that is known."""
    said = {x.lower().replace("-", " ") for x in as_list(raw)}
    out = [x for x in all_ if x in said]
    return [] if len(out) == len(all_) else out


# the kinds of job a posting can name. Internships have a setting of their own
JOB_TYPES = ("full time", "part time", "contract")
_TYPES = (("full time", r"full"), ("part time", r"part"), ("internship", r"intern|co-?op"),
          ("contract", r"contract|temp|freelance|per ?diem|seasonal"),
          ("volunteer", r"volunteer"))


def job_types_of(raw) -> set:
    """{'full time', 'contract'} from a board's 'FULL_TIME, contract'. Empty when it
    doesn't say."""
    return {kind for kind, rx in _TYPES if re.search(rf"(?i){rx}", str(raw or ""))}


def wants_interns(d: dict) -> bool:
    """A fresh grad who said yes to internships (a profile.yaml, read)."""
    return is_yes(d.get("entry_only")) and is_yes(d.get("include_internships"))


def read_level(value, hide=None) -> tuple[str, bool]:
    """(your level or '' for none picked, hide the levels far from it?).
    Raises ValueError for anything that isn't a level."""
    text = str(value if value is not None else "").lower().strip(" .")
    only = text.endswith("only")
    text = text.removesuffix("only").strip()
    if text in ("", "default"):
        return "", False
    level = {"staff": "senior", "staff+": "senior", **{
        n: f"level {n}" for n in "1234"}}.get(text, text)
    if level not in [key for key, *_ in LEVELS]:
        raise ValueError(f"'{value}' is not a level")
    if hide in (None, ""):
        # a profile from before hide_far_levels: these two meant "only these"
        return level, only or level in ("entry", "senior")
    return level, is_yes(hide)


def is_yes(value) -> bool:
    return str(value).strip().lower() in ("true", "yes", "y", "on", "1")


# ------------------------------------------------------------------- pay ----
HOURS_A_YEAR = 2080                     # full time: 40 hours, 52 weeks
# where a year's pay runs in thousands and an hour's does not, so a number of
# the wrong size is a slip. Elsewhere (yen, rupees) any size can be right
USUAL_SIZES = {"USA", "Canada", "UK", "Ireland", "Australia", "New Zealand"}
# what each country pays in: every country not named here uses the euro
_CURRENCIES = {
    "USA": "USD", "Canada": "CAD", "UK": "GBP", "Argentina": "ARS",
    "Australia": "AUD", "Bahrain": "BHD", "Brazil": "BRL",
    "Chile": "CLP", "China": "CNY", "Colombia": "COP", "Costa Rica": "CRC",
    "Czech Republic": "CZK", "Denmark": "DKK", "Ecuador": "USD", "Egypt": "EGP",
    "Hong Kong": "HKD", "Hungary": "HUF", "India": "INR", "Indonesia": "IDR",
    "Israel": "ILS", "Japan": "JPY", "Kuwait": "KWD", "Malaysia": "MYR",
    "Mexico": "MXN", "Morocco": "MAD", "New Zealand": "NZD", "Nigeria": "NGN",
    "Norway": "NOK", "Oman": "OMR", "Pakistan": "PKR", "Panama": "USD",
    "Peru": "PEN", "Philippines": "PHP", "Poland": "PLN", "Qatar": "QAR",
    "Romania": "RON", "Saudi Arabia": "SAR", "Singapore": "SGD",
    "South Africa": "ZAR", "South Korea": "KRW", "Sweden": "SEK",
    "Switzerland": "CHF", "Taiwan": "TWD", "Thailand": "THB", "Turkey": "TRY",
    "Ukraine": "UAH", "United Arab Emirates": "AED", "Uruguay": "UYU",
    "Venezuela": "VES", "Vietnam": "VND"}
_SIGNS = {**dict.fromkeys(("USD", "CAD", "AUD", "NZD", "SGD", "HKD", "TWD", "MXN",
                           "ARS", "CLP", "COP", "UYU"), "$"),
          "GBP": "£", "EUR": "€", "JPY": "¥", "CNY": "¥", "INR": "₹", "BRL": "R$",
          "PLN": "zł", "CZK": "Kč", "HUF": "Ft", "RON": "lei", "ZAR": "R",
          "PHP": "₱", "KRW": "₩", "THB": "฿", "TRY": "₺", "UAH": "₴", "VND": "₫",
          "NGN": "₦", "ILS": "₪", "IDR": "Rp", "MYR": "RM", "PEN": "S/",
          "PKR": "Rs", **dict.fromkeys(("SEK", "NOK", "DKK"), "kr")}


def currency(country: str | None) -> str:
    """'GBP' for the UK. '' for a country that isn't one."""
    return _CURRENCIES.get(country, "EUR") if country in COUNTRIES else ""


def sign(code: str) -> str:
    """How postings write it: '£', 'zł', or the code itself."""
    return _SIGNS.get(code, code)


def money(n, code: str) -> str:
    """'$60,000', '£27.50', '60,000 PLN'."""
    shown = f"{n:,}" if isinstance(n, int) else f"{n:,.2f}"
    s = sign(code)
    return s + shown if s in ("$", "£", "€", "¥", "₹") else f"{shown} {code}".strip()


_PAY = re.compile(r"([0-9.,]*[0-9][0-9.,]*)(k?)(?:(?:/|per|an?)?(?:"
                  r"(h|hrs?|hours?|hourly)|(y|yrs?|years?|yearly|annum|annually)))?")


class PayProblem(ValueError):
    """Why a typed amount can't be used, in words for whoever typed it."""


def amount(num: str, indian: bool = True) -> float:
    """60000, 60,000, 60000.00, 27.5, and the way much of the world writes them:
    60.000 and 27,50, or 6,00,000 in India."""
    if indian and re.fullmatch(r"[0-9]{1,2}(,[0-9]{2})+,[0-9]{3}(\.[0-9]{0,2})?", num):
        return float(num.replace(",", ""))
    if re.fullmatch(r"[0-9]{1,3}(,[0-9]{3})+(\.[0-9]{0,2})?", num):
        num = num.replace(",", "")
    elif re.fullmatch(r"[0-9]{1,3}(\.[0-9]{3})+(,[0-9]{0,2})?", num):
        num = num.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"[0-9]+[.,]?[0-9]{0,2}", num):
        num = num.replace(",", ".")
    else:
        raise PayProblem("Check the commas and dots. Write it like 60000 or 60,000.")
    return float(num)


def read_pay(raw, per: str | None = "year", country: str | None = None):
    """(amount, 'year' or 'hour') from whatever was typed; None for blank or 0,
    which mean no minimum. A unit typed with it ('27/hr', '60k a year') beats
    `per`; per=None goes by the size of the number. Raises PayProblem."""
    s = re.sub(r"\s", "", str(raw if raw is not None else "").lower())
    if re.search(r"[0-9]k?(?:-|–|—|to)\W?[0-9]", s):
        raise PayProblem("Use one number: the lowest you would take.")
    mine = currency(country)
    for code in sorted({*_CURRENCIES.values(), "EUR"}, key=lambda c: c != mine):
        for mark in (code.lower(), sign(code).lower()):
            # right before or right after the number: 27hrs is not 27 h + rs
            bare = re.sub(rf"^{re.escape(mark)}(?=[0-9])|(?<=[0-9k]){re.escape(mark)}"
                          r"(?=$|/|per|an?)", "", s)
            if bare != s and mine and mark not in (mine.lower(), sign(mine).lower()):
                raise PayProblem(f"Write it in {mine}, what jobs there pay in.")
            s = bare
    if not s:
        return None
    m = _PAY.fullmatch(s)
    if not m:
        raise PayProblem("Use a number, like 27 or 27.50." if per == "hour"
                         else "Use a number, like 60000 or 60k.")
    n = amount(m[1], country not in USUAL_SIZES) * (1000 if m[2] else 1)
    per = "hour" if m[3] else "year" if m[4] else per or (
        "hour" if n < 1000 else "year")
    n = int(n) if n == int(n) else round(n, 2)
    if not n:
        return None
    if country in USUAL_SIZES:
        if per == "year" and n < 1000:
            raise PayProblem(f"{n:,} a year is too low. Choose Per hour, or write "
                             f"{n:g}k for thousands.")
        if per == "year" and n > 5_000_000:
            raise PayProblem(f"{n:,} a year is too high. Check the zeros.")
        if per == "hour" and n >= 1000:
            raise PayProblem(f"{n:,} an hour is too high. Choose Per year, or write "
                             "it like 27 or 27.50.")
    return n, per


def pay_setting(pay):
    """What profile.yaml keeps: 60000, '27/hr', or '' for no minimum."""
    return "" if pay is None else f"{pay[0]}/hr" if pay[1] == "hour" else pay[0]


def pay_words(pay, country: str | None = "USA") -> str:
    """How a typed amount was understood."""
    code, (n, per) = currency(country), pay
    if per == "year":
        return f"Reads as {money(n, code)} a year."
    return (f"Reads as {money(n, code)} an hour, about "
            f"{money(round(n * HOURS_A_YEAR), code)} a year full time.")


def yearly(raw) -> int | None:
    """Any typed pay as an amount a year; None when blank."""
    pay = read_pay(raw)
    return pay and round(pay[0] * (HOURS_A_YEAR if pay[1] == "hour" else 1))


# ---------------------------------------------------------------- reading ----
def _split(s: str) -> list:
    """'a, "b, c", d' -> ['a', '"b, c"', 'd']: commas inside quotes stay."""
    return [x.strip() for x in re.findall(r"""(?:"[^"]*"|'[^']*'|[^,])+""", s)
            if x.strip()]


def _scalar(v: str):
    v = v.strip()
    if v[:1] == '"':
        try:
            return json.loads(v[:v.rindex('"') + 1])
        except ValueError:
            return v.strip('"')
    if v[:1] == "'":
        return v[1:v.rindex("'")].replace("''", "'")
    v = re.split(r"\s+#", v)[0].strip()
    if v.startswith("[") and v.endswith("]"):
        return [_scalar(x) for x in _split(v[1:-1])]
    if v.startswith("{") and v.endswith("}"):
        return {_scalar(k): _scalar(x) for k, _, x in
                (pair.partition(":") for pair in _split(v[1:-1]))}
    if not v:
        return None
    for kind in (int, float):
        try:
            return kind(v)
        except ValueError:
            pass
    return {"true": True, "false": False, "null": None}.get(v.lower(), v)


def _mini(text: str):
    """The slice of YAML this file uses: nested `key: value`, `- item` lists,
    [inline, lists], quotes and comments. For a computer without pyyaml."""
    rows = [(len(x) - len(x.lstrip()), x.strip()) for x in text.splitlines()
            if x.strip() and not x.lstrip().startswith("#")]

    def block(i: int, indent: int):
        if rows[i][1].startswith("- "):
            out = []
            while i < len(rows) and rows[i][0] == indent and rows[i][1].startswith("- "):
                out.append(_scalar(rows[i][1][2:]))
                i += 1
            return out, i
        out = {}
        while i < len(rows) and rows[i][0] == indent:
            m = re.match(r"""("[^"]*"|'[^']*'|[^:]+):(?:\s+(.*))?$""", rows[i][1])
            if not m:
                raise ValueError(f"can't read this line: {rows[i][1]}")
            key, val = _scalar(m[1]), (m[2] or "").strip()
            i += 1
            if val and not val.startswith("#"):
                out[key] = _scalar(val)
            elif i < len(rows) and (rows[i][0] > indent or (
                    rows[i][0] == indent and rows[i][1].startswith("- "))):
                out[key], i = block(i, rows[i][0])
            else:
                out[key] = None
        return out, i
    if not rows:
        return {}
    out, end = block(0, rows[0][0])
    if end < len(rows):
        raise ValueError(f"can't read this line: {rows[end][1]}")
    return out


def parse(text: str) -> dict:
    """profile.yaml as a dict. Raises ValueError when it can't be read."""
    try:
        import yaml
    except ImportError:
        out = _mini(text)
    else:
        try:
            out = yaml.safe_load(text)
        except yaml.YAMLError as e:
            raise ValueError(str(e)) from None
    if out is None:
        return {}
    if not isinstance(out, dict):
        raise ValueError("expected 'field: value' lines")
    return out


def _blocks(lines: list, indent: int = 0) -> list:
    """[(key, its lines)] for each setting at this indent, comments and blank
    lines going with the setting they sit above."""
    out, waiting = [], []
    key_line = re.compile(rf"^ {{{indent}}}([\w.-]+)\s*:")
    for x in lines:
        m = key_line.match(x)
        if m:
            out.append((m[1], waiting + [x]))
            waiting = []
        elif not x.strip() or x.lstrip().startswith("#"):
            waiting.append(x)
        elif out:
            out[-1] = (out[-1][0], out[-1][1] + waiting + [x])
            waiting = []
        else:
            waiting.append(x)
    return out


def _inside(lines: list) -> list:
    """A setting's lines without its own `key:` line and what sits above it."""
    for i, x in enumerate(lines):
        if x.strip() and not x.lstrip().startswith("#"):
            return lines[i + 1:]
    return []


def _trim(lines: list) -> list:
    """Without the blank lines at either end."""
    while lines and not lines[0].strip():
        lines = lines[1:]
    while lines and not lines[-1].strip():
        lines = lines[:-1]
    return lines


def _metrics(vectors, lines: list, indent: int) -> list:
    """The questions under a `vectors:`; one with a `kind` keeps its lines."""
    raw = dict(_blocks(_inside(lines), indent))
    out = []
    for name, body in (vectors or {}).items():
        body = body or {}
        m = {"name": str(name), "weight": body.get("weight", 1),
             "question": str(body.get("question") or ""),
             "anchors": {f"{float(k):.1f}": str(v)
                         for k, v in (body.get("anchors") or {}).items()}}
        if body.get("kind"):
            m["raw"] = _trim(raw.get(str(name), []))
        out.append(m)
    return out


def _as_list(v) -> list:
    if v in (None, ""):
        return []
    return [str(x) for x in (v.split(",") if isinstance(v, str) else v)]


# the settings of a bridge list the wizard writes itself
_LANE_KNOWN = {"search_terms", "tag_words", "salary_min", "top_n", "labels",
               "level", "boards", "cosine_weight", "startup_boost", "avoid",
               "builder", "tag", "vectors", "max_miles"}
_KNOWN = {"name", "search_terms", "location", "home", "country",
          "radius_miles", "distance_boost", "distance_steps", "max_listing_age_hours", "max_jobs",
          "max_per_company", "level",
          "hide_far_levels", "entry_only", "include_internships", "salary_only", "studied",
          "prefer_my_field", "avoid_degrees", "prefer_startups", "boost_words", "avoid",
          "salary_min", "exclude", "threshold", "wildcard", "vectors", "lanes",
          "top_n", "workplaces", "job_types", "skip_senior", "lower_words"}
SHOW, SHOW_BRIDGE = 15, 10          # jobs a list shows until you say otherwise
PER_COMPANY = 2                     # ...and how many of them from one company
SMALL = 200                         # "Prefer startups": bigger companies get no boost


def size_boost(b: dict | None = None) -> list:
    """config.yaml's size_boost table: [up to this many employees, boost]."""
    b = b or boosts()
    return [[50, b["up_to_50_people"]], [SMALL, b["up_to_200_people"]]]


def size_rows(b: dict | None = None) -> list:
    """(company size, its score change) for showing."""
    b, out, low = b or boosts(), [], 1
    for most, boost in size_boost(b):
        out.append((f"{low} to {most} employees", score_change(boost)))
        low = most + 1
    return out + [(f"More than {low - 1} employees", "0"),
                  ("Size not listed", f"{score_change(b['size_unknown_startup'])} if "
                                      "Ollama thinks it is a startup")]


# "Distance boost": the score change of each level, from near to far, and up to how
# many percent of the miles you would go it reaches. The first three percentages are
# yours to change (`distance_steps`); the fourth level ends where your miles do.
# Farther than that is discarded, with or without the boost
DISTANCE_PARTS = ("distance_closest", "distance_second", "distance_third",
                  "distance_farthest")              # their names in BOOSTS
DISTANCE_STEPS = (25, 50, 75)
TOO_FAR = "Discarded"


def distance_steps(typed) -> list:
    """The three percentages, from the profile or as typed ("40, 60, 80"); blank = the
    usual ones. ValueError says what is wrong with them. Two the same leave out the
    level between them."""
    if typed in (None, "", []):
        return list(DISTANCE_STEPS)
    parts = [str(x).strip().rstrip("%").strip() for x in (
        typed.split(",") if isinstance(typed, str) else typed)]
    if len(parts) != 3 or not all(x.isdigit() and 1 <= int(x) <= 100 for x in parts):
        raise ValueError("use three whole numbers from 1 to 100, like 25, 50, 75")
    steps = [int(x) for x in parts]
    if steps != sorted(steps):
        raise ValueError("each percentage has to be as big as the one before it, or bigger")
    return steps


def distance_levels(radius, steps=DISTANCE_STEPS, b: dict | None = None) -> list:
    """[(from mile, to mile, score change)] for the four levels up to your miles. One
    that starts where it ends is empty: 2 miles have no four parts."""
    out, low, b = [], 0, b or boosts()
    for percent, change in zip((*steps, 100), (b[x] for x in DISTANCE_PARTS)):
        miles = max(low, int(radius * percent / 100 + 0.5))
        out.append((low, miles, change))
        low = miles
    return out


def distance_bands(radius, steps=DISTANCE_STEPS) -> list:
    """config.yaml's distance_adjust table for someone who goes this many miles:
    [under this many miles, score change]."""
    return [[miles, change] for low, miles, change in distance_levels(radius, steps)
            if miles > low]


def distance_rows(radius, steps=DISTANCE_STEPS) -> list:
    """(distance, its score change) for showing."""
    levels = distance_levels(radius, steps)
    return [(f"{low} to {miles} miles", score_change(change))
            for low, miles, change in levels if miles > low] + [
                (f"More than {levels[-1][1]} miles", TOO_FAR)]


def questions(text) -> list:
    """Disqualifying conditions as typed, with ; between two."""
    return [q.strip() for q in str(text or "").split(";") if q.strip()]


def avoid_lines(text, pad: str, of: str) -> list:
    asks = questions(text)
    return [f"{pad}avoid:                  # a yes from Ollama drops the job from {of}"] * bool(
        asks) + [f"{pad}  avoid_{i}: {yv(q)}" for i, q in enumerate(asks, 1)]


def _asked(v) -> str:
    return "; ".join(str(q) for q in v.values()) if isinstance(v, dict) else ""


def _steps(v) -> list:
    try:
        return distance_steps(v)
    except ValueError:
        return list(DISTANCE_STEPS)         # seen, and asked, in the setup


def answers(text: str) -> dict:
    """The wizard's answers from an existing profile.yaml, for filling the
    form in again. Raises ValueError when the file can't be read."""
    d = parse(text)
    lines = text.split("\n")
    top = dict(_blocks(lines))
    try:
        level, near = read_level(d.get("level"), d.get("hide_far_levels"))
    except ValueError:
        level, near = "", False             # asked again
    out = {"name": str(d.get("name") or ""),
           "terms": _as_list(d.get("search_terms")),
           "loc": str(d.get("location") or ""),
           "home": str(d.get("home") or ""),
           "country": str(d.get("country") or "USA"),
           "radius": d.get("radius_miles") or 25,
           "distance_boost": is_yes(d.get("distance_boost")),
           "distance_steps": _steps(d.get("distance_steps")),
           "age": d.get("max_listing_age_hours") or 24,
           "cap": d.get("max_jobs") or "",      # blank = no limit
           "per_company": d.get("max_per_company", PER_COMPANY) or "",
           "level": level, "near": near,
           "entry_only": is_yes(d.get("entry_only")), "interns": wants_interns(d),
           "salary_only": is_yes(d.get("salary_only")),
           "studied": str(d.get("studied") or ""),
           "prefer_my_field": is_yes(d.get("prefer_my_field")),
           "avoid_degrees": _as_list(d.get("avoid_degrees")),
           "prefer_startups": is_yes(d.get("prefer_startups")),
           "boost_words": _as_list(d.get("boost_words")),
           "lower_words": as_list(d.get("lower_words")),
           "places": some_of(d.get("workplaces"), PLACES),
           "job_types": some_of(d.get("job_types"), JOB_TYPES),
           "skip_senior": is_yes(d.get("skip_senior", True)),
           "avoid": _asked(d.get("avoid")),
           "salary": d.get("salary_min") if d.get("salary_min") is not None else "",
           "excludes": _as_list(d.get("exclude")),
           "threshold": d.get("threshold") or 0,
           "top_n": d.get("top_n") or SHOW,
           "wildcard": str(d.get("wildcard") or ""),
           "metrics": _metrics(d.get("vectors"), top.get("vectors", []), 2),
           "bridges": [],
           "extra": [b for k, b in _blocks(lines) if k not in _KNOWN]}
    lane_raw = dict(_blocks(_inside(top.get("lanes", [])), 2))
    for name, body in (d.get("lanes") or {}).items():
        body, raw = body or {}, lane_raw.get(str(name), [])
        parts = dict(_blocks(_inside(raw), 4))
        out["bridges"].append({
            "name": str(name), "terms": _as_list(body.get("search_terms")),
            "words": own_words(body.get("tag_words")),
            "salary": body.get("salary_min") if body.get("salary_min")
            is not None else "",
            "top_n": body.get("top_n") or SHOW_BRIDGE,
            "builder": is_yes(body.get("builder")),
            "tag": str(body.get("tag") or ""),
            "miles": body.get("max_miles") or "",
            "resume_match": float(1 if body.get("cosine_weight") is None
                                  else body["cosine_weight"]) > 0,
            "avoid": _asked(body.get("avoid")),
            "metrics": _metrics(body.get("vectors"), parts.get("vectors", []), 6),
            # written back untouched unless the list is edited
            "raw": _trim(raw),
            "extra": [x for k, b in _blocks(_inside(raw), 4) if k not in _LANE_KNOWN
                      for x in b if x.strip()]})
    return out


# --------------------------------------------------------------- checking ----
def clean_name(raw: str) -> str:
    """'Interview odds' -> 'interview_odds'."""
    s = re.sub(r"[\s-]+", "_", str(raw).strip().lower())
    return re.sub(r"_+", "_", re.sub(r"[^a-z0-9_]", "", s)).strip("_")


def name_problem(name: str, taken=(), what: str = "question") -> str:
    if not name:
        return f"give this {what} a short name, like free_time"
    if name in RESERVED_NAMES or (what == "list" and name == "main"):
        return f"'{name}' is a name automatch uses itself; pick another"
    if name in taken:
        return f"two are called '{name}'; rename one"
    return ""


# last words of a job title that say little about the work: alone they would pull
# jobs off the main list
TOO_GENERAL = frozenset("""
    administrator admin advisor agent aide analyst apprentice assistant associate
    attendant chief clerk consultant coordinator crew designer developer director
    engineer engineering executive expert hand head help helper hire inspector intern
    job lead leader manager management member officer operation operator partner person
    planner position professional representative rep role sale scientist service specialist
    staff supervisor support team tech technician temp trainee worker work
    time shift day night weekend level senior junior""".split())


def main_word(title: str) -> str:
    """'cook' from 'Line Cook II (nights)': the last word of the title itself. ''
    when that says too little."""
    title = re.split(r"\s(?:[-–|]|of|for|in|at)\s", re.sub(r"\(.*?\)", " ", title.lower()))[0]
    words = re.findall(r"[^\W\d_]+|\d+", singular(title))
    while words and (words[-1].isdigit() or words[-1] in ("i", "ii", "iii", "iv", "v")):
        words.pop()
    word = words[-1] if words else ""
    return word if len(word) > 2 and word not in TOO_GENERAL else ""


def title_words(terms: list, main_terms: list = (), own: list | None = None) -> list:
    """What puts a job in a bridge list when its title has it: the job titles
    searched for, and `own` (tag_words in profile.yaml), or without those the main
    word of each title. Not one that is in a title of the main list: Data Analyst
    must not lose jobs to a Lab Analyst list."""
    main = {w for t in main_terms for w in re.findall(r"[^\W\d_]+", singular(str(t)))}
    more = own if own is not None else [
        w for w in map(main_word, terms) if w and w not in main]
    return list(dict.fromkeys(w.lower() for w in (*terms, *more)))


def own_words(raw) -> list | None:
    """tag_words as profile.yaml has it: a list of your own, or None for auto."""
    if raw is None or str(raw).strip().lower() in ("", "auto"):
        return None
    return [w for w in (str(x).strip().strip("'\"").strip().lower() for x in _as_list(raw))
            if w]


def how_many(raw, every: bool = False) -> int | str:
    """How many jobs a list shows: a whole number above 0, or "all" where `every`
    allows it. 0 when it is neither."""
    s = str(raw).strip().lower().replace(",", "")
    return "all" if every and s == "all" else int(s) if s.isdecimal() else 0


def metrics_problem(metrics: list) -> str:
    """What is wrong with a table of questions, in plain words, or ''."""
    if not metrics:
        return "add at least one question"
    seen = set()
    for m in metrics:
        bad, shown = name_problem(m["name"], seen), m["name"].replace("_", " ")
        if bad:
            return bad
        seen.add(m["name"])
        if m.get("raw"):
            continue
        if not m["question"].strip():
            return f"'{shown}' needs a question to ask Ollama"
        if not all(m["anchors"].get(x, "").strip() for x in ("0.0", "1.0")):
            return (f"'{shown}' needs an example for the worst (0) and the best "
                    "(1) score")
        try:
            if float(m.get("weight") or 1) <= 0:
                raise ValueError
        except (TypeError, ValueError):
            return f"the weight of '{shown}' must be a number above 0"
    return ""


def bridge_problem(b: dict, taken=()) -> str:
    bad = name_problem(b["name"], taken, "list")
    if bad:
        return bad
    if not b["terms"]:
        return "add at least one job title to search for"
    if not how_many(b["top_n"], every=True):
        return "how many jobs to show is a whole number, like 10"
    return metrics_problem(b["metrics"])


def country(raw: str) -> str:
    """The name Indeed's search knows, or '' when it has no such country."""
    s = " ".join(str(raw).replace(".", "").split()).lower()
    return _COUNTRY_ALIASES.get(s) or next(
        (c for c in COUNTRIES if c.lower() == s), "")


# ---------------------------------------------------------------- writing ----
def yv(s) -> str:
    """One value, quoted only when YAML would misread it."""
    s = " ".join(str(s).split())
    if _PLAIN_OK.match(s) and not s.endswith(":") and ": " not in s \
            and s.lower() not in _YAML_WORDS and not re.fullmatch(r"[\d.,_-]+", s):
        return s
    return json.dumps(s, ensure_ascii=False)


def for_bridge(m: dict) -> dict:
    """A copy of a main list question for a bridge list, which sits four spaces
    deeper in profile.yaml."""
    m = deepcopy(m)
    if m.get("raw"):
        m["raw"] = ["    " + x if x.strip() else x for x in m["raw"]]
    return m


def metric_lines(metrics: list, indent: int = 2) -> list:
    pad, out = " " * indent, []
    for m in metrics:
        if m.get("raw"):
            out += m["raw"] + [""]
            continue
        out += [f"{pad}{m['name']}:", f"{pad}  weight: {m.get('weight') or 1}",
                f"{pad}  question: {yv(m['question'])}", f"{pad}  anchors:"]
        out += [f"{pad}    {s}: {yv(m['anchors'][s])}" for s in STEPS
                if m["anchors"].get(s, "").strip()]
        out.append("")
    return out


def bridge_lines(b: dict) -> list:
    """One bridge list as it goes under `lanes:`."""
    if b.get("raw") and not b.get("changed"):
        return b["raw"] + [""]
    out = [f"  {b['name']}:", "    search_terms:           # searched beside your main job titles"]
    out += [f"      - {yv(t)}" for t in b["terms"]]
    out += ["    # A job goes in this list when its TITLE has one of the job titles above",
            "    # or one of these words. auto = the main word of each: cook, from Line Cook.",
            "    # Your own instead: [cook, kitchen]"]
    out += ["    tag_words: auto"] if b.get("words") is None else [
        "    tag_words:" if b["words"] else "    tag_words: []",
        *(f"      - {yv(w)}" for w in b["words"])]
    out += [f"    top_n: {b.get('top_n') or SHOW_BRIDGE}"
            "               # how many jobs it shows, on top of the main list",
            f"    salary_min: {b['salary'] if b.get('salary') not in (None, '') else 0}"
            "           # a year, or an hour: 18/hr",
            "    labels: [healthcare]    # shows health coverage: yes, no or not listed",
            "    level: any              # every level, no nudge",
            "    startup_boost: 0"]
    if b.get("resume_match"):
        out += ["    cosine_weight: 1        # compared with your resume too"]
    else:
        out += ["    cosine_weight: 0        # not compared with your resume",
                "    boards: jobspy          # Indeed and LinkedIn only"]
    if b.get("miles"):
        out += [f"    max_miles: {b['miles']}            # farther jobs are discarded"]
    if b.get("builder"):
        out += ["    builder: true           # a resume for each job, not one for the list"]
    if b.get("tag"):
        out += [f"    tag: {yv(b['tag'])}", "    # the skill that goes where your resume says "
                "<tag>, for all of these jobs"]
    out += avoid_lines(b.get("avoid"), "    ", "this list")
    out += b.get("extra") or []
    return out + ["    vectors:"] + metric_lines(b["metrics"], 6)


def lanes_block(bridges: list) -> list:
    if not bridges:
        return []
    out = [LANES_MARKER,
           "# Extra lists, ranked apart from your main one, each with its own",
           "# searches and questions.", "lanes:"]
    for b in bridges:
        out += bridge_lines(b)
    return out


def render(a: dict) -> str:
    """The whole profile.yaml from the wizard's answers."""
    L = ["# ====== YOUR JOB SEARCH (written by the setup wizard) ======",
         "# Edit by hand anytime, or run the wizard again: start.py --setup", ""]
    if a.get("name"):
        L += ["# your first name: Ollama uses it when it reasons about what your day",
              "# to day would look like. Blank = \"the user\"", f"name: {yv(a['name'])}", ""]
    L += ["# your major: what your degree was in, not its level. Blank = none",
          f"studied: {yv(a['studied']) if a.get('studied') else ''}",
          "# true = a posting that lists your degree moves up. One that doesn't is",
          "# never penalized for it. (`boosts:` in config.yaml has the numbers for this",
          "# and everything else below that moves a job)",
          f"prefer_my_field: {str(bool(a.get('prefer_my_field'))).lower()}",
          "# degrees that sound like yours but are very different work: a job that",
          "# only asks for one of them moves down",
          "avoid_degrees:" if a.get("avoid_degrees") else "avoid_degrees: []",
          *[f"  - {yv(x)}" for x in a.get("avoid_degrees") or []], ""]
    L += ["search_terms:"] + [f"  - {yv(t)}" for t in a["terms"]]
    L += ["", f"location: {yv(a['loc'])}",
          f"country: {yv(a.get('country') or 'USA')}",
          f"radius_miles: {a['radius']}",
          "# your address, for the USA: its ZIP code tells how far away a job is, and one",
          "# farther than radius_miles is discarded. It never leaves this computer.",
          f"home: {yv(a['home']) if a.get('home') else ''}",
          "# true = closer jobs move up and farther ones move down, by how much of",
          "# radius_miles they are away. Needs the ZIP code above",
          f"distance_boost: {str(bool(a.get('distance_boost'))).lower()}",
          "# where the first three of its four parts end, in percent of radius_miles",
          f"distance_steps: {list(a.get('distance_steps') or DISTANCE_STEPS)}",
          f"max_listing_age_hours: {a['age']}    # skip posts older than this",
          "# max jobs scraped per run (new ones only). Blank = no limit. If your computer",
          "# takes too long, lower it to scrape fewer jobs.",
          f"max_jobs: {a['cap']}".rstrip(),
          "# how many jobs from the same company a list can show. Blank = no limit",
          f"max_per_company: {a.get('per_company', PER_COMPANY)}".rstrip(), "",
          "# the level of role you are targeting, by the years of experience they ask",
          "# for. Jobs at that level move up the list, and each level away from it",
          "# counts a little less:",
          *[f"#   {key:8} {years}" for key, _, _, years, _ in LEVELS],
          f"level: {a['level'] or 'default'}",
          "# true = only show jobs at most one level from your target (and ones that",
          "# state no level)",
          f"hide_far_levels: {str(bool(a.get('near'))).lower()}",
          "# true = for fresh grads (level: entry): grade only jobs asking for "
          f"{FRESH_YEARS} years",
          "# or less, so a run is much shorter. Jobs that state no level are kept",
          f"entry_only: {str(bool(a.get('entry_only'))).lower()}",
          "# true = with entry_only: internships too",
          f"include_internships: {str(bool(a.get('interns'))).lower()}", "",
          "# true = for entry, level 1 and level 2: senior jobs (6 years or more, or a",
          "# title like Senior, Lead or Manager) are skipped before grading, so a run is",
          "# shorter. Words that are in your own search_terms don't count",
          f"skip_senior: {str(bool(a.get('skip_senior', True))).lower()}",
          "# where you want to work: local (on site), hybrid, remote. Local and hybrid",
          "# jobs have to be within radius_miles; a fully remote one may be anywhere",
          f"workplaces: [{', '.join(a.get('places') or PLACES)}]",
          "# full time, part time, contract. Jobs that don't say are kept",
          f"job_types: [{', '.join(a.get('job_types') or JOB_TYPES)}]", "",
          "# Lowest pay you would take, a year (60000 or 60k) or an hour (27/hr),",
          f"# in your country's currency ({currency(a.get('country') or 'USA')}).",
          "# Drops jobs that LIST less; jobs that list no pay are kept. Blank =",
          "# no minimum.",
          f"salary_min: {a['salary'] if a.get('salary') is not None else ''}",
          "# true = hide jobs paid by the hour or by commission only. Jobs that",
          "# don't say how they pay are kept",
          f"salary_only: {str(bool(a.get('salary_only'))).lower()}", "",
          f"# true = jobs at companies of up to 50, and up to {SMALL}, people move up.",
          "# Bigger companies still show up, without a boost.",
          f"prefer_startups: {str(bool(a.get('prefer_startups'))).lower()}", "",
          "# A job with one of these words in its title or description moves up. Each",
          "# further word counts half as much as the one before.",
          "boost_words:" if a.get("boost_words") else "boost_words: []",
          *[f"  - {yv(x)}" for x in a.get("boost_words") or []], "",
          "# A job with one of these words in its title moves down. It isn't dropped:",
          "# that is what exclude is for.",
          "lower_words:" if a.get("lower_words") else "lower_words: []",
          *[f"  - {yv(x)}" for x in a.get("lower_words") or []], "",
          "# Drop a job if any of these words appear in its title, company",
          "# name, or company industry (job types or specific companies).",
          "exclude:" if a["excludes"] else "exclude: []"]
    L += [f"  - {yv(x)}" for x in a["excludes"]]
    L += ["", "# Minimum weighted-average score a job needs to appear in",
          "# matches.html. 0 = show everything, ranked. Change it and the",
          "# next run re-ranks instantly (no Ollama calls).",
          f"threshold: {a.get('threshold') or 0}", "",
          "# How many jobs your main list shows each run; the Discord bot builds a",
          "# resume for each. The wild card and bridge lists come on top of it.",
          f"top_n: {a.get('top_n') or SHOW}", "",
          "# WILD CARD: one extra pick per run (W slot): the job best",
          "# matching this description, even if it scored below your top",
          "# matches. Blank = off.",
          f"wildcard: {yv(a['wildcard']) if a.get('wildcard') else ''}", ""]
    if questions(a.get("avoid")):
        L += ["# Disqualifying conditions, asked about every job of your main list.",
              *avoid_lines(a["avoid"], "", "your main list"), ""]
    for b in a.get("extra") or []:
        L += [x for x in b if x.strip()] + [""]
    L += [METRICS_MARKER, *METRICS_HELP, "vectors:"] + metric_lines(a["metrics"])
    L += lanes_block(a.get("bridges") or [])
    return "\n".join(L).rstrip() + "\n"


def replace_lanes(text: str, bridges: list) -> str:
    """The same profile with only its `lanes:` block rewritten."""
    keep = [x for x in text.split("\n")]
    start = next((i for i, x in enumerate(keep) if re.match(r"^lanes\s*:", x)), None)
    if start is not None:
        end = next((j for j in range(start + 1, len(keep))
                    if keep[j].strip() and not keep[j][:1].isspace()
                    and not keep[j].startswith("#")), len(keep))
        while start and keep[start - 1].startswith("#"):
            start -= 1
        keep[start:end] = []
    return "\n".join(keep).rstrip() + "\n\n" + "\n".join(lanes_block(bridges)).rstrip() + "\n"


def save(path, text: str) -> None:
    """Written whole and swapped in, so a crash can't leave half a file. The
    text is parsed first: a file the app can't read is never saved."""
    parse(text)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
