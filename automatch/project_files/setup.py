#!/usr/bin/env python3
"""automatch setup in the terminal, for computers that can't show the window
(setup_window.py). Same questions, same files.

Also holds what both share: checking what is installed, downloading the model,
reading a resume, the Discord login. Standard library only on purpose: this
runs BEFORE anything is installed. Rerun anytime: python3 setup.py
"""
import sys

if sys.version_info < (3, 10):
    sys.exit("automatch needs Python 3.10+; you have "
             + sys.version.split()[0])

import difflib
import json
import os
import re
import shutil
import subprocess
import textwrap
import threading
import time
import urllib.error
import urllib.request
from copy import deepcopy
from pathlib import Path

# Windows installs no python3.exe ("python3" there hits the Store stub)
PY = "python" if os.name == "nt" else "python3"

try:
    import readline  # noqa: F401; arrow-key editing + history in input()
except ImportError:
    pass


class GoBack(Exception):
    """User typed 'back'; redo the previous question."""

import desktop_icon
from core import degree, profile, tailor, zips
from core.models import FALLBACK_JUDGE, JUDGE_TIERS, MIN_JOBS, TIER_JOBS
from core.profile import METRICS_HELP, STEPS as ANCHOR_STEPS, yv  # noqa: F401
from core.text import strip_marker

HERE = Path(__file__).resolve().parent
PROFILE = HERE / "config" / "profile.yaml"
RESUME = HERE / "config" / "resume.txt"
RESUME_TEMPLATE = HERE / "config" / "resume_template.txt"
CONFIG = HERE / "config" / "config.yaml"
ENV = HERE / ".env"
OLLAMA = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
MARKER = "<tag>"
# shown at the end of setup, with the link between the two
DONATE = "https://ko-fi.com/myuex"
SUPPORT = ("I hope this software helps you find the position you were looking for. If it "
           "does and you would like to support the person who made it, feel free to do "
           "so at:", "Thanks in advance and good luck with your search!")

def ask(prompt: str, default: str = "", example: str = "",
        space: bool = True, note: str = "") -> str:
    """Standard block: the question on top, 'user input:' directly under it."""
    if example:                            # custom example text wins
        tag = f" (example: {example})"
    elif default:
        tag = f" (example: {default})"     # enter accepts the example as-is
    else:
        tag = ""
    if note:
        tag += f" ({note})"
    if prompt:
        text = f"  {prompt}{tag}\n    user input: "
    else:
        text = "    user input: "           # question was print()ed above
    val = input(text).strip() or default
    if val.lower() == "back":
        raise GoBack
    if space:
        print()                   # blank line: visually segment each block
    if val.startswith("[") and val.endswith("]"):   # user retyped an example
        val = val[1:-1].strip()
    return val


def ask_nb(*args, **kwargs) -> str:
    """ask() for places where there's nothing to go back to."""
    while True:
        try:
            return ask(*args, **kwargs)
        except GoBack:
            print("  (nothing to go back to here)")


def ask_secret(prompt: str) -> str:
    """Input echoed as ******: for tokens. Falls back to plain input
    when there's no real terminal (pipes/tests) or no termios (Windows)."""
    if not sys.stdin.isatty():
        return input(prompt).strip()
    try:
        import termios
        import tty
    except ImportError:
        import getpass
        return getpass.getpass(prompt).strip()
    sys.stdout.write(prompt)
    sys.stdout.flush()
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    chars = []
    shown = 0

    def redraw():
        nonlocal shown
        disp = "*" * max(0, len(chars) - 3) + "".join(chars[-3:])
        sys.stdout.write("\b" * shown + " " * shown + "\b" * shown + disp)
        shown = len(disp)
        sys.stdout.flush()

    try:
        tty.setraw(fd)
        while True:
            c = sys.stdin.read(1)
            if c in ("\r", "\n"):
                break
            if c == "\x03":                  # ctrl-c
                raise KeyboardInterrupt
            if c == "\x7f":                  # backspace
                if chars:
                    chars.pop()
                    redraw()
            elif c >= " ":
                chars.append(c)
                redraw()
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
    print()
    return "".join(chars).strip()


_yn_taught = False    # first y/n prompt teaches "--> enter"; the rest show "(y/n)"


def wrapped(text: str) -> str:
    """A longer explanation under a question in the terminal."""
    return textwrap.fill(text, 74, initial_indent="\n  ", subsequent_indent="  ")


def ask_yn(prompt: str, default: str = "y") -> bool:
    global _yn_taught
    hint = "y/n --> enter" if not _yn_taught else "y/n"
    _yn_taught = True
    while True:
        v = (input(f"  {prompt} ({hint})\n    user input: ")
             .strip() or default).lower()
        if v in ("y", "yes", "n", "no"):
            print()
            return v in ("y", "yes")
        print("  please answer y or n")


def ask_int(prompt: str, default: int | None, note: str = "", example: str = ""):
    """A whole number. default=None: blank is an answer too, and gives None."""
    while True:
        v = ask(prompt, "" if default is None else str(default), example=example,
                note=note)
        if default is None and not v:
            return None
        m = re.search(r"-?\d[\d,]*", v)      # pull the number out of "25 miles"
        if m:
            try:
                return int(m.group().replace(",", ""))
            except ValueError:
                pass
        print("  enter just a number (example: 25)")


def _listify(raw: str) -> list:
    """'a, b, and "c d"' -> ['a', 'b', 'c d']. People write lists like
    humans; surrounding quotes are theirs to type but ours to remove."""
    out = []
    for x in raw.split(","):
        x = re.sub(r"^and\s+", "", x.strip(), flags=re.I).strip("'\"").strip()
        if x:
            out.append(x)
    return out


def ask_pay(prompt: str, example: str, country: str):
    """A typed pay as profile.yaml keeps it (60000, '27/hr'), '' for no minimum. The
    currency is the country's own, so nobody has to be asked."""
    prompt += f".\n  in {profile.currency(country)}, a year or an hour. blank = no minimum"
    while True:
        try:
            pay = profile.read_pay(ask(prompt, example=example), None, country)
        except profile.PayProblem as e:
            print(f"  {e} or leave it blank")
            continue
        if pay:
            print(f"  {profile.pay_words(pay, country)}\n")
        return profile.pay_setting(pay)


# ---------------------------------------------------------------- search ----
def step_search() -> dict:
    print("==== [3] your job search " + "=" * 39)
    print()
    print("  this is your main list of positions you want. later you can add another")
    print("  section to search for a job just to pay the bills in an unrelated field.")
    print()
    print('  Type "back" at any question to redo the previous one.')
    print()
    boosts = profile.boosts()

    def gets(key):
        return profile.score_change(boosts[key])

    def q_country():
        while True:
            print("  the country to search in (USA, Canada, UK, Germany ...)")
            c = profile.country(ask("", "USA"))
            if c:
                return c
            print("  Indeed has no site for that country; try another name")

    def q_home():
        while s["country"] == "USA":        # nobody else is asked
            home = ask("your address, to know how far away a job is. it never leaves\n"
                       "  your computer. blank = skip",
                       example="1 Main St, Philadelphia, PA 19103")
            if not home or zips.find(home):
                return home
            print("  add the ZIP code, like 19103")
        return ""

    def q_radius():
        miles = ask_int("maximum job distance, in miles (just the number)", 25)
        s["distance_boost"] = bool(s["home"]) and ask_yn(
            "distance boost? closer jobs move up and farther ones move down.\n"
            + "\n".join(f"    {far:<24}{change}"
                        for far, change in profile.distance_rows(miles)) + "\n ", "n")
        s["distance_steps"] = list(profile.DISTANCE_STEPS)
        while s["distance_boost"]:
            try:
                s["distance_steps"] = profile.distance_steps(ask(
                    "the first three levels end at 25%, 50% and 75% of your maximum.\n"
                    "  type your own to fit how far you don't mind driving, like 40, 60, 80,\n"
                    "  or leave it blank to keep them. comma separated", example="25, 50, 75"))
            except ValueError as e:
                print(f"  {e}")
                continue
            if s["distance_steps"] != list(profile.DISTANCE_STEPS):
                print("\n".join(f"    {far:<24}{change}" for far, change in
                                profile.distance_rows(miles, s["distance_steps"])) + "\n")
            break
        return miles

    def pick(rows):
        """yes or no for each; [] = all of them, which is no preference."""
        while True:
            out = [key for key, name, *about in rows if ask_yn(
                name.lower() + "?" + (" " + wrapped(about[0]) if about else ""), "y")]
            if out:
                return [] if len(out) == len(rows) else out
            print("  say yes to at least one")

    def q_places():
        print("  where do you want to work?")
        return pick(WORKPLACES)

    def q_types():
        print("  what types of job do you want? jobs that don't say are kept.")
        return pick(JOB_TYPES)

    def q_cap():
        while True:
            n = ask_int(f"max jobs scraped per run. {jobs_hint()}\n"
                        "  blank = no limit.\n"
                        "  if your computer is taking too long and you want to scrape fewer\n"
                        f"  jobs, lower this number ({MIN_JOBS}+ minimum to run)", None,
                        example=str(TIER_JOBS[0]))
            if n is None or n >= MIN_JOBS:
                return n or ""
            print(f"  use {MIN_JOBS} or more, or leave it blank for no limit")

    def q_terms():
        while True:
            terms = _listify(ask("desired job titles, comma separated",
                                 example="Financial Analyst, Data Analyst"))
            if terms:
                return terms
            print("  need at least one title")

    def q_level():
        print("  select the level of role you are targeting, based on the years of")
        print("  experience they are asking for. jobs at that level move up the list,")
        print("  and each level away counts a little less:")
        print()
        for key, _, _, years, titles in profile.LEVELS:
            print(f"    {key.removeprefix('level '):8} {years:18} {titles}")
        print()
        while True:
            try:
                level = profile.read_level(ask("the level you are targeting"))[0]
            except ValueError:
                level = ""
            if level:
                break
            print("  type one of: entry, 1, 2, 3, 4, senior")
        s["entry_only"] = level == "entry" and ask_yn(
            f"are you a fresh grad? then only jobs that are asking for {profile.FRESH_YEARS} years\n"
            "  or less are graded, which makes the runtime of the program much shorter.\n"
            "  jobs that state no level are kept", "n")
        s["interns"] = s["entry_only"] and ask_yn("include internships too?", "n")
        s["near"] = not s["entry_only"] and ask_yn(
            "hide jobs more than one level away from your target?", "n")
        s["skip_senior"] = True
        if level in profile.JUNIOR and not s["entry_only"]:
            s["skip_senior"] = ask_yn("skip senior jobs? " + wrapped(SKIP_SENIOR), "y")
        return level

    def q_salary():
        pay = ask_pay("lowest pay you would take", "60k, or 27/hr", s["country"])
        s["salary_only"] = not str(pay).endswith("/hr") and ask_yn(
            "salary only? hides jobs paid by the hour or by commission alone", "n")
        return pay

    def q_studied():
        s["prefer_my_field"], s["avoid_degrees"] = False, []
        if not ask_yn("do you have a college degree, or get one soon?", "n"):
            return ""
        while True:
            studied = ask("what was your degree in? your major, not the level of the "
                          "degree.\n  comma separated if you have two",
                          example="Mechanical Engineering")
            if not studied or degree.looks_for(studied):
                break
            print("  type just the name of your degree, or leave it blank.")
        if studied:
            print(f"  looks for: {', '.join(degree.looks_for(studied))}")
            s["prefer_my_field"] = ask_yn(
                "prefer jobs that suit this field? if a posting lists your degree, it\n"
                f"  gets {gets('your_degree')} to its score. if it doesn't, nothing changes: a job is never\n"
                "  penalized for not listing it", "n")
        while studied:
            away = _listify(ask(
                "any similar-sounding degrees you want to avoid? some job postings share\n"
                "  similar words but are very different work: project management can mean\n"
                "  anything from building houses to launching software. list the degrees\n"
                "  that typically fill the positions you don't want. a posting that only\n"
                f"  asks for one of them gets {gets('avoided_degree')} to its score. "
                "if a specific type of\n"
                "  posting keeps coming up in your list and it's unrelated, this is a good\n"
                "  way to trim it. blank = none. comma separated",
                example="your degree is in Business and you want project management\n"
                "  jobs, so you list Construction Management, Civil Engineering"))
            same = degree.clash(away, studied)
            if not same:
                s["avoid_degrees"] = away
                break
            print(f"  {same} is what you studied; leave it out")
        return studied

    fields = [
        ("name", lambda: ask("your first name (optional). Ollama uses it when it reasons "
                             "about\n  what your day to day would look like. leave it "
                             "blank to be called\n  \"the user\"", example="John")),
        ("studied", q_studied),
        ("terms", q_terms),
        ("country", q_country),
        ("home", q_home),
        ("loc", lambda: ask("the city to search around", "Philadelphia, PA")),
        ("radius", q_radius),
        ("places", q_places),
        ("job_types", q_types),
        ("age", lambda: ask_int(
            "skip posts older than how many hours? 24 covers all jobs if you\n"
            "  run it every day at the same time", 24)),
        ("cap", q_cap),
        ("per_company", lambda: max(0, ask_int(
            "max jobs per company: how many jobs from the same company a list can\n"
            "  show, best ones first. 0 = no limit", profile.PER_COMPANY)) or ""),
        ("level", q_level),
        ("salary", q_salary),
        ("prefer_startups", lambda: ask_yn(
            "prefer startups? jobs at small companies move up your list, bigger\n"
            "  ones still show up without a boost.\n"
            + "\n".join(f"    {size:<24}{boost}" for size, boost in profile.size_rows())
            + "\n ", "n")),
        ("boost_words", lambda: _listify(ask(
            "words that boost a job's score: a job with any of these words in its job\n"
            "  title or job description gets a boost:\n"
            f"  {profile.word_boost_says(boosts)}.\n"
            "  1 to 3 words work best, but list as many as you want. blank = none.\n"
            "  comma separated",
            example="spanish, forklift, security clearance, 401k, health insurance, "
                    "python, hybrid"))),
        ("lower_words", lambda: _listify(ask(
            "words that lower a job's score: a job with any of these words in its job\n"
            f"  title gets {gets('lower_word')} to its score. it moves down, but it isn't removed.\n"
            "  blank = none. comma separated", example="professor, phd, night shift"))),
        ("excludes", lambda: _listify(ask(
            "never show me: a job with any of these words in its job title,\n"
            "  company name or company industry is discarded and not considered. the\n"
            "  job description is not searched. blank = none. comma separated",
            example="amazon, construction, management, defense",
            space=False))),    # section ends: blank, not divider
    ]
    s, i = {}, 0
    while i < len(fields):
        key, fn = fields[i]
        try:
            s[key] = fn()
            i += 1
        except GoBack:
            if i:
                i -= 1
                if fields[i][0] == "home" and s["country"] != "USA":
                    i -= 1                  # that one was never asked
            else:
                print("  (this is the first question)")
    return s


# --------------------------------------------------------------- metrics ----
def collect_metric(n: int, taken: set) -> tuple[str, str, dict]:
    print(f"\n  ---- metric #{n} " + "-" * 47)
    print()

    def q_name():
        while True:
            nm = ask("name this metric", example="interview_odds")
            nm = re.sub(r"[^a-z0-9_]", "", nm.lower().replace(" ", "_"))
            if nm in profile.RESERVED_NAMES:
                print(f"  '{nm}' is a name automatch uses itself; pick another")
            elif nm in taken:
                print(f"  '{nm}' is already one of your metrics; pick "
                      "another name")
            elif nm:
                return nm
            else:
                print("  one or two words (example: free_time)")

    name = question = None
    part = 0
    while part < 2:
        try:
            if part == 0:
                name = q_name()
            else:
                print(f"  the question Ollama is asked about every job to "
                      f"score '{name}'")
                print("  (example: How likely am I to land an interview "
                      "given my experience level?)")
                question = ask("")
                if not question:
                    print("  give a short question")
                    continue
            part += 1
        except GoBack:
            if part:
                part -= 1
            else:
                print("  (this is the first question of the metric)")

    print(f"  describe what each score looks like for '{name}'. these are anchor")
    print("  points: a job can land between them, like 0.73. short, concrete")
    print("  phrases work best.")
    print()
    print("  levels:")
    # the list builds line by line as the user types each one (the example
    # rubric is shown up in the rubric intro, so no per-score hints here)
    anchors = {}
    i = 0
    while i < len(ANCHOR_STEPS):
        step = ANCHOR_STEPS[i]
        try:
            while True:
                d = input(f"    {step}: ").strip()
                if d.lower() == "back":
                    raise GoBack
                if d:
                    break
                print("    (enter a short phrase)")
        except GoBack:
            if i == 0:
                print("    (this is the first score; nothing to undo)")
                continue
            i -= 1
            anchors.pop(ANCHOR_STEPS[i], None)
            continue
        anchors[step] = d
        i += 1
    print()
    return name, question, anchors


def collect_metrics(ready: tuple = (profile.INTERVIEW_ODDS,), have=()) -> list:
    """Offer each ready-made question, then loop 'add your own'. Returns a list
    of {name, weight, question, anchors}. Shared by the setup steps and the
    editor's 'replace all'. `have` are questions the list already holds."""
    metrics = list(have)
    for m in ready:
        print(f"\n  ready-made question: '{m['name']}'")
        print(f"\n  what Ollama is asked: {m['question']}\n")
        for step, text in m["anchors"].items():
            print(f"    {step}: {text}")
        if ask_yn(f"\n  use '{m['name']}'?", "y"):
            metrics.append(deepcopy(m))
    while not metrics or ask_yn("\n  add a question of your own? "
                                "(commute, free time, interesting ...)", "n"):
        name, question, anchors = collect_metric(
            len(metrics) + 1, {m["name"] for m in metrics})
        metrics.append({"name": name, "weight": 1, "question": question,
                        "anchors": anchors})
    return metrics


def ask_count(question: str, default: int) -> int:
    while True:
        n = profile.how_many(ask_nb(f"{question}\n  blank = {default}",
                                    example="10") or default)
        if n:
            return n
        print("  a whole number, like 10")


def tag_problem(tag: str) -> str:
    """Why a skill can't go on a bridge list's resume, or ""."""
    return "" if tailor.fits_tag(tag) else (
        f"the skill to add can be {tailor.max_tag_chars()} characters at most, or it "
        "won't fit on your resume's skills line")


def ask_tag() -> str:
    while True:
        tag = ask_nb("one skill to add to this list's resume, where it says <tag>.\n"
                     "  blank = your usual resume", example="Food Safety")
        if not tag_problem(tag):
            return tag
        print("  " + tag_problem(tag))


def far_problem(miles, radius) -> str:
    """A bridge list can't look farther than the search it comes from."""
    if miles and not str(miles).isdigit():
        return "use a whole number of miles for its maximum distance"
    return "" if not miles or int(miles) <= int(radius) else (
        f"a bridge list can't go farther than your maximum job distance ({radius} miles)")


def collect_bridge(taken: set, country: str, main: list, main_terms: list,
                   advanced: bool, radius: int = 0) -> dict:
    """One bridge list, asked question by question."""
    while True:
        name = profile.clean_name(ask_nb("a short name for this list",
                                         example="kitchen"))
        bad = profile.name_problem(name, taken, "list")
        if not bad:
            break
        print(f"  {bad}")
    terms = []
    while not terms:
        terms = _listify(ask_nb("job titles to search for, comma separated",
                                example="Line Cook, Prep Cook"))
    print("  a job goes in this list when its title has: "
          + ", ".join(profile.title_words(terms, main_terms)))
    while True:
        try:
            salary = ask_pay("lowest pay you'd take here",
                             "18/hr, or 35000 a year", country)
            break
        except GoBack:
            print("  (nothing to go back to here)")
    miles = ""
    while country == "USA" and radius:
        miles = ask_int("maximum distance for these jobs, in miles. blank = the same as your\n"
                        f"  main list ({radius})", None, example="10") or ""
        if not far_problem(miles, radius):
            break
        print("  " + far_problem(miles, radius))
    top_n = ask_count("how many of these jobs to show each run, on top of your main "
                      "list", profile.SHOW_BRIDGE)
    match = ask_yn("compare how similar the job description is to your resume?\n"
                   "  no if these jobs don't have to be related to your resume's\n"
                   "  history, yes if you are looking in the same field", "n")
    avoid = ask_nb("disqualifying conditions: a question where yes = the job is not\n"
                   "  considered. blank = none. separated by ; if you have more than one",
                   example="Will I be working nights?")
    builder = advanced and ask_yn("build a custom resume for each of these jobs too?\n"
                                  "  no = you apply to all of them with one resume", "n")
    tag = ask_tag() if advanced and not builder else ""
    print("  now the questions Ollama scores these jobs on. two are ready-made.")
    mine = [profile.for_bridge(m) for m in main] if main and ask_yn(
        "use your main questions here, instead of the two ready-made ones?\n  ("
        + ", ".join(m["name"].replace("_", " ") for m in main) + ")", "n") else []
    return {"name": name, "terms": terms, "words": None,
            "salary": salary, "top_n": top_n, "builder": builder, "tag": tag, "miles": miles,
            "resume_match": match, "avoid": avoid,
            "metrics": collect_metrics(() if mine else profile.BRIDGE_METRICS, mine),
            "changed": True}


def step_bridges(country: str, main: list, main_terms: list, advanced: bool,
                 radius: int = 0) -> list:
    print("\n==== [6] bridge lists (optional) " + "=" * 31)
    print()
    print("  your main list holds the jobs you really want. a bridge list is a")
    print("  second one, ranked apart: a job to pay the bills while you look, or")
    print("  another field you would also take. each has its own searches and its")
    print("  own questions, and you can have several.")
    print(f"  (you can also add one later: {PY} edit.py)")
    lists = []
    while ask_yn("\n  add another bridge list?" if lists else
                 "\n  set up a bridge list now?", "n"):
        lists.append(collect_bridge({b["name"] for b in lists}, country, main,
                                    main_terms, advanced, radius))
        print(f"  '{lists[-1]['name']}' added.")
    return lists


WILD_CARD = "a job that wants several of my skills but asks for more experience than I have"
WILD_STARTUP = "a fast-paced startup that wants several of my skills but asks for more experience"


def step_metrics() -> tuple:
    print("\n==== [4] your scoring rubric " + "=" * 35)
    print()
    print("  Each job gets scored on the things you care about. A 'metric' is")
    print("  one thing, scored 0.0 to 1.0, where you write a short example of")
    print("  what each score looks like (your 0.0, your 0.6, your 1.0...).")
    print()
    print("  For best results, keep each metric to a single idea so Ollama can")
    print("  score it cleanly. e.g. make 'commute distance' one metric and")
    print("  'free time' a separate one.")
    print()
    print("  the bot averages your metrics, and the best jobs make the list.")
    metrics = collect_metrics()
    top_n = ask_count("how many jobs to show each run", profile.SHOW)
    avoid = ask_nb("disqualifying conditions: a question where yes = the job is not\n"
                   "  considered. each one makes a run longer. blank = none.\n"
                   "  separated by ; if you have more than one", example="Will I be working nights?")
    print("  add a WILD CARD? one extra job each run that you would normally")
    print("  miss, like one that wants several of your skills but asks for more")
    print("  experience. you describe it, and the best match is shown (marked W)")
    print("  even if it scored too low for your list")
    wc = ""
    if ask_yn("  include a wild card?", "n"):
        print(f"  1. default: {WILD_CARD}")
        print(f"  2. startup: {WILD_STARTUP}")
        print("  3. write your own")
        pick = ask_nb("pick 1, 2 or 3", example="1")
        if pick == "2":
            wc = WILD_STARTUP
        elif pick == "3":
            wc = ask_nb("describe a job you would take a chance on, in one sentence about\n"
                        "  the job itself. Ollama scores how well each job matches it, so\n"
                        "  \"something different\" is too general",
                        example="a remote-first company hiring my exact "
                                "skills in a different industry")
        else:
            wc = WILD_CARD
    return metrics, top_n, wc, avoid


# -------------------------------------------------------------- spellfix ----
def _fix_one(model: str, text: str, rule: str, context: str) -> str:
    """One focused correction call per string; the model is far better at
    'fix this phrase' than at fixing 17 strings inside one big JSON."""
    prompt = ("You fix typos for a job-search app. Correct the spelling of "
              "this text, inferring the intended English words even from "
              f"heavy typos. {context} Do not rephrase or change the "
              f"meaning. {rule} "
              'Reply with ONLY this JSON: {"fixed": "<corrected text>"}\n'
              f'Text: "{text}"')
    req = urllib.request.Request(
        f"{OLLAMA}/api/generate",
        data=json.dumps({"model": model, "prompt": prompt, "stream": False,
                         "format": "json", "options": {"temperature": 0}}).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        fixed = str(json.loads(json.load(r).get("response", "{}"))
                    .get("fixed", "")).strip()
    return fixed or text


def _letters(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.lower())


def _checked(a: dict) -> list:
    """(text, how to fix it, what it is) for every answer worth spell-checking:
    not the ready-made questions, nor a bridge list that wasn't touched."""
    out = []
    if str(a.get("country") or "USA").upper() == "USA":
        out.append((a["loc"], "Reply in the form 'City, ST' with the 2-letter state "
                    "abbreviation (so 'philadelphia' becomes 'Philadelphia, PA').",
                    "It is the US city the user wants to find jobs in."))
    title = ("Use Title Case. Do not add or drop words.",
             "It is a job title to search for.")
    out += [(t, *title) for t in a["terms"]]
    if a.get("studied"):
        out.append((a["studied"], "Use Title Case. Do not add or drop words.",
                    "It is the major of the user's college degree."))
    out += [(x, "Use Title Case. Do not add or drop words.", "It is the major of a "
             "college degree.") for x in a.get("avoid_degrees") or []]
    out += [(x, "Use its normal spelling. Do not add or drop words.", "It is a skill, "
             "tool or word the user wants to see in job postings.")
            for x in a.get("boost_words") or []]
    out += [(x, "Use its normal spelling and capitalization. Do not add or drop "
             "words.", "It is a company name or job-category word the user wants to "
             "avoid.") for x in a["excludes"]]
    asked = list(a["metrics"])
    for b in a.get("bridges") or []:
        if b.get("changed"):
            out += [(t, *title) for t in b["terms"]]
            asked += b["metrics"]
    ours = {t for m in (profile.INTERVIEW_ODDS, *profile.BRIDGE_METRICS,
                        *profile.EXAMPLE_METRICS)
            for t in (m["question"], *m["anchors"].values())}
    for m in asked:
        if m.get("raw"):
            continue
        out.append((m["question"], "Sentence case, ending with a question mark. Do "
                    "not add or drop words.", "It is a question the user wants "
                    "answered about every job posting."))
        out += [(t, "Keep it lowercase except proper nouns. Drop stray typo "
                 "fragments that are not real words.", "It is an example answer to "
                 f'the question "{m["question"]}" about a job.')
                for t in m["anchors"].values()]
    seen = set(ours)
    return [x for x in out if not (x[0] in seen or seen.add(x[0]))]


def saved_texts(a: dict) -> set:
    """What an existing profile.yaml already says: kept once, so not asked again."""
    lists = [{**b, "changed": True} for b in a.get("bridges") or []]
    return {text for text, *_ in _checked({**a, "bridges": lists})}


def find_typos(a: dict, model: str, known=()) -> dict | None:
    """{as typed: corrected} for the wizard's answers, asked of the local AI one
    text at a time ('engeener' finds no jobs at all). None when Ollama isn't
    there to ask. A change of capitals or punctuation only is no typo, and a
    "correction" that barely resembles the text is the model making things up.
    `known` texts are skipped (saved_texts)."""
    have = _ollama_models()
    if have is None or not _model_present(model, have):
        return None
    out = {}
    for text, rule, context in _checked(a):
        if text in known or len(text.strip()) < 4:  # it invents words for fragments
            continue
        try:
            new = _fix_one(model, text, rule, context)
        except (OSError, ValueError):
            continue
        x, y = _letters(text), _letters(new)
        if x == y and text != a["loc"] or new == text:
            continue
        if text == a["loc"] and y.startswith(x) or \
                difflib.SequenceMatcher(None, x, y).ratio() >= 0.6:
            out[text] = new
    return out


def use_fixes(a: dict, fixes: dict) -> dict:
    """The answers with these corrections in them."""
    a = deepcopy(a)

    def fix(owner, keys):
        for k in keys:
            v = owner.get(k)
            owner[k] = [fixes.get(t, t) for t in v] if isinstance(v, list) \
                else fixes.get(v, v)
    fix(a, ("loc", "studied", "avoid_degrees", "terms", "boost_words", "lower_words", "excludes"))
    lists = [b for b in a.get("bridges") or [] if b.get("changed")]
    for b in lists:
        fix(b, ("terms",))
    for m in [m for x in (a, *lists) for m in x["metrics"] if not m.get("raw")]:
        fix(m, ("question",))
        fix(m["anchors"], list(m["anchors"]))
    return a


# --------------------------------------------------------------- profile ----
def write_profile(s: dict, metrics: list, bridges: list = ()) -> None:
    profile.save(PROFILE, profile.render(
        {**s, "metrics": metrics, "bridges": list(bridges)}))
    print("\n  profile complete.")


# ---------------------------------------------------------------- resume ----
def step_resume(advanced: bool = False) -> None:
    print("\n==== [5] your resume " + "=" * 43)
    print()
    if advanced:
        _resume_template_upload()
    else:
        _resume_upload()


def _read_resume(src: Path) -> str:
    """Plain text from .txt/.md; or .docx, converted with stdlib only
    (a .docx is a zip; the text lives in word/document.xml)."""
    if src.suffix.lower() == ".docx":
        import html as html_
        import zipfile
        with zipfile.ZipFile(src) as z:
            xml = z.read("word/document.xml").decode("utf-8", "ignore")
        xml = (xml.replace("</w:p>", "\n").replace("<w:tab/>", "\t")
                  .replace("<w:br/>", "\n"))
        return html_.unescape(re.sub(r"<[^>]+>", "", xml))
    raw = src.read_bytes()
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:             # Notepad's older format
        return raw.decode("cp1252", "replace")


def save_resume(src: Path, tagged: bool) -> str:
    """Copy a resume into config/. Returns what is wrong with it in plain words,
    or '' when it is in place. `tagged` (advanced): it must hold <tag>, and the
    plain copy jobs are scored against is made from it."""
    if not src.exists():
        return f"can't find {src}"
    if src.suffix.lower() not in (".txt", ".md", ".docx", ""):
        return f"{src.suffix} files can't be read; save it as .docx or .txt"
    try:
        text = _read_resume(src)
    except Exception:
        return "couldn't read that file. Is it a normal .docx or .txt?"
    if not text.strip():
        return "that file has no text in it"
    if not tagged:
        RESUME.write_text(strip_marker(text, MARKER), encoding="utf-8")
        return ""
    if MARKER not in text:
        return (f"no {MARKER} found in that file. Add it to your skills line, "
                f"like this:  skills: microsoft suite, {MARKER}, python  "
                "(a full example: docs/resume_tag.example.docx)")
    RESUME_TEMPLATE.write_text(text, encoding="utf-8")
    RESUME.write_text(strip_marker(text, MARKER), encoding="utf-8")
    # keep the ORIGINAL docx too: per-job resumes can then be real .docx files
    # with the user's formatting intact. Only touched on a NEW upload; keeping
    # the existing template must not delete it.
    docx_keep = HERE / "config" / "resume_template.docx"
    if src.suffix.lower() == ".docx":
        if src.resolve() != docx_keep.resolve():
            shutil.copy(src, docx_keep)
    elif src.resolve() != RESUME_TEMPLATE.resolve():
        docx_keep.unlink(missing_ok=True)       # a new txt replaces an old docx
    (HERE / "config" / "approvedskills.txt").touch(exist_ok=True)
    return ""


def _resume_template_upload() -> None:
    """ADVANCED: one upload (the <tag>'d resume). The plain scoring copy
    (config/resume.txt) is auto-made from it with the tag stripped."""
    print("  HOW TO MODIFY YOUR RESUME TO WORK WITH THE DISCORD BOT")
    print()
    print("  the discord bot needs to know where to place the skill once selected.")
    print(f"  type \"{MARKER},\" with the comma, in your skills section, between two skills")
    print(f"  example:  skills: microsoft suite, {MARKER}, python, etc.")
    print("  (a working example resume: docs/resume_tag.example.docx)")
    print()
    print("  save it as .docx (Word/Google Docs) or .txt; both work")
    print()
    print("  once you add the tag, tell me where the file is:")
    while True:
        p = ask_nb("path to your tagged resume .txt\n  I'll copy it into place",
                   example="/home/you/Documents/resume.txt")
        src = Path(p.strip("'\"")).expanduser() if p else RESUME_TEMPLATE
        if not src.exists():
            if not p and ask_yn("  config/resume_template.txt still missing\n  "
                                "continue anyway?", "n"):
                print("  ok. the bot refuses to start until it exists.")
                return
            if p:
                print(f"  can't find {src}")
            continue
        bad = save_resume(src, tagged=True)
        if bad:
            print(f"  {bad}")
            continue
        print(f"\n  {MARKER} recognized")
        return


def _resume_upload() -> None:
    if RESUME.exists():
        print(f"  found config/resume.txt ({RESUME.stat().st_size} bytes)")
        if not ask_yn("  replace it with a different resume?", "n"):
            return
    print("  your resume can be .docx (Word/Google Docs) or plain .txt")
    while True:
        p = ask_nb("path to your resume .txt\n  I'll copy it into place",
                   example="/home/you/Documents/resume.txt")
        if not p:
            if RESUME.exists():
                print("  found it. good.")
                return
            if ask_yn("  config/resume.txt still missing\n  continue anyway?", "n"):
                print("  ok. the app will remind you before its first run.")
                return
            continue
        src = Path(p.strip("'\"")).expanduser()
        bad = save_resume(src, tagged=False)
        if bad:
            print(f"  {bad}")
            continue
        print(f"  copied to {RESUME}. good.")
        return


# ------------------------------------------------------------------ deps ----
def judge_model() -> str:
    try:
        for line in CONFIG.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("judge:"):
                return line.split(":", 1)[1].split("#")[0].strip().strip("\"'")
    except OSError:
        pass
    return FALLBACK_JUDGE


def _set_judge(model: str) -> None:
    """Persist the chosen judge model to config.yaml's `judge:` line so
    judge_model() and the scorer pick it up. Leaves the rest untouched."""
    try:
        lines = CONFIG.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for i, line in enumerate(lines):
        if line.strip().startswith("judge:"):
            indent = line[:len(line) - len(line.lstrip())]
            lines[i] = f'{indent}judge: "{model}"'
            CONFIG.write_text("\n".join(lines) + "\n", encoding="utf-8")
            return


def source_on(site: str) -> bool:
    """Is this job site (or other part) switched on in config.yaml?"""
    from core import settings
    return settings.get_bool(site, "enabled", False)


def set_source(site: str, on: bool) -> None:
    """Switch a job site (or other part) on or off in config.yaml, leaving the
    rest alone."""
    s = CONFIG.read_text(encoding="utf-8")
    new, n = re.subn(rf"(?m)^({site}:[^\n]*\n(?:[ \t]*(?:#.*)?\n)*[ \t]+enabled:)[ \t]*\w+",
                     rf"\1 {'true' if on else 'false'}", s, count=1)
    if n:
        CONFIG.write_text(new, encoding="utf-8")


def set_value(section: str, key: str, value) -> None:
    """Change one setting in config.yaml; its comment and all the rest stay. One that
    an older config.yaml doesn't have yet is added."""
    s = CONFIG.read_text(encoding="utf-8")
    new, n = re.subn(rf"(?m)^({section}:[^\n]*\n(?:(?:[ \t#][^\n]*)?\n)*?  {key}:)"
                     r"[ \t]*(?:\[[^\]\n]*\]|[^\s#]*)", lambda m: f"{m[1]} {value}", s, count=1)
    if not n:
        new, n = re.subn(rf"(?m)^{section}:[^\n]*\n", lambda m: f"{m[0]}  {key}: {value}\n",
                         s, count=1)
    if not n:
        new = s.rstrip("\n") + f"\n\n{section}:\n  {key}: {value}\n"
    CONFIG.write_text(new, encoding="utf-8")


BOARDS = (("indeed", "Indeed"), ("linkedin", "LinkedIn"), ("builtin", "Built In (USA only)"))


# (what it is about, [(its name in config.yaml's `boosts:`, what it says)])
# "Where Do You Want to Work?": what each place is called, and what it means
WORKPLACES = (
    ("local", "Local (on site)", "You go in every day. Has to be within your maximum job distance. "
     "Jobs that don't say where you work count as this."),
    ("hybrid", "Hybrid", "Some days at home, some in the office. That office has to be within "
     "your maximum job distance too: no hybrid jobs in another part of the country."),
    ("remote", "Fully remote", "You work from home, so it can be anywhere."))
JOB_TYPES = (("full time", "Full time"), ("part time", "Part time"),
             ("contract", "Contract or temporary"))
SKIP_SENIOR = ("They ask for 6 years or more, or have a title like Senior, Lead or Manager. "
               "They are skipped before Ollama grades them, so a run takes less time. Words that "
               "are in your own desired job titles don't count: search for Project Manager and "
               "you still get them.")
LOWER_WORDS = ("A job with any of these words in its job title gets {} to its score. It moves "
               "down, but it isn't removed: that is what Never Show Me is for. Comma separated. "
               "Example: professor, phd, night shift")
ICON = {True: "Double-click it and a terminal opens and starts your Discord bot, the same as "
              "typing automatch there. The bot is on for as long as that terminal is open.",
        False: "Double-click it and a terminal opens and starts a run, the same as opening the "
               "start file."}
EVERY_LIST, MAIN_LIST = "Main list and bridge lists", "Main list only"


def boost_rows(a: dict, b: dict) -> list:
    """The boost values as the Config page explains them, with your own answers `a` in
    the words: [(group, the lists it counts on, what it goes by, is it on,
    [(name, when it is added)])]."""
    says = profile.score_change
    level = {key: name for key, _, name, *_ in profile.LEVELS}.get(a["level"], "")
    near, far = (says(b["target_level"] + n * b["each_level_away"]) for n in (1, 2))
    steps = (0, *a["distance_steps"], 100)
    parts = [f"The job is {low} to {to} miles from your home ({p} to {q}% of your maximum)"
             if to > low else f"Not used: no miles between {p} and {q}% of your maximum"
             for (low, to, _), p, q in zip(profile.distance_levels(
                 a["radius"], a["distance_steps"], b), steps, steps[1:])]

    def mine(words, none):
        return ": " + ", ".join(words[:4]) + " and more" * (len(words) > 4) if words else none
    major = [a["studied"]] if a["studied"] else []
    return [
        ("Target Level", MAIN_LIST, "A job's level comes from its title and the years of experience it "
         "asks for.", bool(level), [
             ("target_level", "The job is at your target level" + (f", {level}" if level else "")),
             ("each_level_away", "Added on top of that for every level above or below yours: one "
              f"level away gets {near} in total, two levels away {far}"),
             ("internships_included", "The job is an internship, and \"Include internships\" is on"),
             ("internships_not_included", "The job is an internship, and \"Include "
              "internships\" is off")]),
        ("Distance Boost", EVERY_LIST, f"Your maximum job distance is {a['radius']} miles. Remote jobs and jobs that name no "
         "city get 0.",
         bool(a["distance_boost"]), list(zip(profile.DISTANCE_PARTS, parts))),
        ("Your Degree", MAIN_LIST, "The degrees a posting lists, compared with yours.",
         bool(major and a["prefer_my_field"] or a["avoid_degrees"]), [
             ("your_degree", "The posting lists your degree" + mine(major, "")),
             ("avoided_degree", "The posting only asks for a degree you want to avoid"
              + mine(a["avoid_degrees"], ""))]),
        ("Prefer Startups", MAIN_LIST, "How many people work at the company.", bool(a["prefer_startups"]), [
            ("up_to_50_people", "The company has 1 to 50 employees"),
            ("up_to_200_people", f"The company has 51 to {profile.SMALL} employees"),
            ("size_unknown_startup", "The company's size isn't listed, but Ollama thinks it is "
                                     "a startup")]),
        ("Boost Words", EVERY_LIST, "Your boost words, in the job title or the job description.",
         bool(a["boost_words"]), [
             ("boost_word", "The posting has one of your boost words" + mine(a["boost_words"], "")
              + f". Two of them get {says(b['boost_word'] * 1.5)} in total, three "
              f"{says(b['boost_word'] * 1.75)}, and never more than {says(b['boost_word'] * 2)}")]),
        ("Words That Lower a Score", EVERY_LIST, "Your words that lower a score, in the job title "
         "only.", bool(a.get("lower_words")), [
             ("lower_word", "The job title has one of these words" + mine(
                 a.get("lower_words"), "") + ". More than one of them counts once")])]


BOOST_OFF = "Not used now: you left this off on the Job Search page."


def read_boost(typed: str) -> float | None:
    """'+0.10', '-.05' or '0,1' as a number from -1 to 1; None = it isn't one."""
    try:
        n = float(typed.strip().replace(",", "."))
    except ValueError:
        return None
    return n if -1 <= n <= 1 else None


def read_config() -> dict:
    """The settings of config.yaml that the Config page shows. Nobody is asked for
    them at first: they work as they come."""
    from core import outreach, settings
    sites = settings._value("scrape", "sites")
    sites = ["indeed"] if sites is None else [str(x) for x in sites]
    try:
        match = float(settings._value("score", "cosine_weight"))
    except (TypeError, ValueError):
        match = 1.0
    return {"sites": [k for k, _ in BOARDS if k in sites
                      or k == "builtin" and settings.get_bool("builtin", "enabled", True)],
            "match": f"{match:g}",
            "days": settings.get_int("score", "shown_memory_days", 45)
            if settings.get_bool("score", "hide_shown", True) else 0,
            "wait": -(-settings.get_int("bot", "reply_timeout_seconds", 600) // 60),
            "skills": settings.get_int("score", "max_keyword_candidates", 3),
            "postdocs": settings.get_bool("score", "include_postdocs", False),
            "limit": tailor.max_tag_chars(),
            "note": settings.get_bool("note", "enabled", True),
            "note_company": settings.get_bool("note", "what_they_do", True),
            "note_text": outreach.template().strip(),
            "boosts": profile.boosts()}


def write_config(new: dict) -> None:
    """Save what differs from config.yaml, and touch no other line."""
    from core import outreach
    old = read_config()
    changed = {k for k in old if k in new and new[k] != old[k]}
    if "sites" in changed:
        set_value("scrape", "sites", "[" + ", ".join(
            x for x in new["sites"] if x != "builtin") + "]")
        set_value("builtin", "enabled", str("builtin" in new["sites"]).lower())
    if "match" in changed:
        set_value("score", "cosine_weight", new["match"])
    if "days" in changed:
        set_value("score", "hide_shown", str(new["days"] > 0).lower())
        if new["days"]:
            set_value("score", "shown_memory_days", new["days"])
    if "wait" in changed:
        set_value("bot", "reply_timeout_seconds", new["wait"] * 60)
    if "skills" in changed:
        set_value("score", "max_keyword_candidates", new["skills"])
    for key, section, name in (("postdocs", "score", "include_postdocs"),
                               ("limit", "score", "max_tag_chars"),
                               ("note", "note", "enabled"),
                               ("note_company", "note", "what_they_do")):
        if key in changed:
            set_value(section, name, str(new[key]).lower())
    if "note_text" in changed:
        outreach.paths.NOTE_TEMPLATE.write_text(new["note_text"].strip() + "\n", encoding="utf-8")
    for key, value in new.get("boosts", {}).items():
        if value != old["boosts"][key]:
            set_value("boosts", key, f"{value:g}")


def step_startup_site(startups: bool) -> None:
    """Work at a Startup, only asked of who prefers startups."""
    if not startups:
        set_source("waas", False)
        return
    print()
    print("  Work at a Startup (startup jobs) only shows its jobs to people with")
    print("  a free account. you sign in once, in a window of automatch's own;")
    print("  after that automatch keeps the login working by itself.")
    if not ask_yn("\n  search Work at a Startup too?", "y" if source_on("waas") else "n"):
        set_source("waas", False)
        return
    rc = subprocess.run([sys.executable, str(HERE / "get_cookies.py"),
                         "--setup", "waas"], cwd=HERE).returncode
    set_source("waas", rc == 0)
    if rc:
        print("  left off for now. try again anytime:  "
              f"{PY} setup.py, or {PY} get_cookies.py --setup")


def _gpu_info() -> tuple[str, int] | None:
    """(name, total VRAM in MB) for the largest NVIDIA GPU, or None when
    there's no nvidia-smi (CPU-only, or a non-NVIDIA / Apple GPU we can't
    size)."""
    if not shutil.which("nvidia-smi"):
        return None
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5)
    except OSError:
        return None
    if out.returncode != 0:
        return None
    best = None
    for line in out.stdout.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 2 and parts[-1].isdigit():
            mb = int(parts[-1])
            if best is None or mb > best[1]:
                best = (",".join(parts[:-1]).strip(), mb)
    return best


def _recommended_tier() -> int:
    """Index into JUDGE_TIERS suggested by detected VRAM. No card found: the
    lightest, the only one a processor alone gets through in reasonable time."""
    info = _gpu_info()
    if info is None:
        return 0
    vram = info[1]
    if vram >= 22000:
        return 3
    if vram >= 11000:
        return 2
    if vram >= 6000:
        return 1
    return 0


# measured 2026-12-27 with the light model: 47 to 60 seconds a job on a fast 8 core
# processor (i7-11700K), about 9 on a 12GB card with a bigger model
NO_CARD = ("Your computer can still run Automatch, but it will be slow: 100 jobs can "
           "take 2 hours or more, instead of about 15 minutes. Do you want to try it?")
NO_CARD_TIP = (f"The recommended {TIER_JOBS[0]} jobs take about 2 to 3 hours. For shorter "
               "runs, lower \"Max Jobs Scraped Per Run\".")


def recommended_jobs() -> int:
    """How many new jobs a run suits this computer's graphics card. 0 = no limit."""
    return TIER_JOBS[_recommended_tier()]


def jobs_hint() -> str:
    return ("Recommended " + ("for your graphics card" if _gpu_info() else
                              "without a graphics card")
            + f": {recommended_jobs() or 'no limit'}.")


def step_model(have: list, first: bool = False) -> None:
    """Pick the local judge model (the one that scores every job), sized to
    the user's hardware. Writes the choice to config.yaml; the pull step
    then downloads ONLY that model (plus the embedder), never all four.
    `first` = in setup: without a graphics card, ask whether to go on at all."""
    info = _gpu_info()
    rec = _recommended_tier()
    print("\n  ---- scoring model " + "-" * 45)
    print("  the Ollama model that judges every job on your questions. heavier")
    print("  = sharper, more decisive scores, but needs more GPU/RAM and runs")
    print("  slower per job. pick one; change it any time with !model 1-4 on")
    print("  Discord, or by editing config.yaml.")
    print()
    if info:
        print(f"  Detected: {info[0]}, {round(info[1] / 1024)}GB VRAM")
    else:
        print("  No NVIDIA graphics card was found")
        if first:
            print(textwrap.fill(NO_CARD, 70, initial_indent="  ",
                                subsequent_indent="  "))
            if not ask_yn("  try it?", "y"):
                raise KeyboardInterrupt         # main says it was cancelled
            print(textwrap.fill(NO_CARD_TIP, 70, initial_indent="  ",
                                subsequent_indent="  "))
    while True:
        print()
        for i, (model, tier, who, size) in enumerate(JUDGE_TIERS, 1):
            owned = "  [already downloaded]" if _model_present(model, have) else ""
            star = "  <- recommended for detected hardware" if i - 1 == rec else ""
            print(f"   {i}) {model:<13} {tier:<9} {who} ({size}){owned}{star}")
        print()
        raw = input(f"  pick 1-{len(JUDGE_TIERS)} (enter = {rec + 1}): ").strip()
        idx = (int(raw) - 1 if raw.isdigit()
               and 1 <= int(raw) <= len(JUDGE_TIERS) else rec)
        chosen = JUDGE_TIERS[idx][0]
        if ask_yn(f"  confirm chosen model: {chosen}?", "y"):
            break
    _set_judge(chosen)
    print(f"  {chosen} set. change it anytime with !model 1-4 on Discord, "
          "or in config.yaml")


OVERRIDE = Path("/etc/systemd/system/ollama.service.d/override.conf")
WINGET = ("winget install -e --id {} --accept-package-agreements "
          "--accept-source-agreements")


def _user() -> str:
    import getpass
    return getpass.getuser()


def _in_docker_group() -> bool:
    """Linux: is this account in the docker group on disk (even if this login
    session started before it was added)?"""
    try:
        import grp
        return _user() in grp.getgrnam("docker").gr_mem
    except (ImportError, KeyError):
        return False


def system_checks() -> list:
    """What automatch needs on this computer, in the order to install it. Each
    is {key, label, ok, say, cmd, admin, link, after}: `cmd` is what fixes it
    (None = by hand, see `link`), `admin` whether it needs your password, and
    `after` what you have to do once it ran."""
    linux = sys.platform.startswith("linux")
    apt = linux and bool(shutil.which("apt") or shutil.which("apt-get"))
    winget = os.name == "nt" and bool(shutil.which("winget"))
    relogin = ("Log out of your computer and back in, then open the start file "
               "again. Your answers are kept.")
    out = []

    def item(key, label, ok, say="", cmd=None, admin=False, link="", after=""):
        out.append({"key": key, "label": label, "ok": ok, "say": say, "cmd": cmd,
                    "admin": admin, "link": link, "after": after})

    # Docker: the box automatch runs in, so it can't touch the rest of the PC
    docker = shutil.which("docker")
    info = None
    if docker:
        try:
            info = subprocess.run(["docker", "info"], capture_output=True,
                                  text=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            pass
    running = info is not None and info.returncode == 0
    if running:
        item("docker", "Docker", True, "running")
        compose = subprocess.run(["docker", "compose", "version"],
                                 capture_output=True).returncode == 0
        if not compose:
            item("compose", "Docker Compose", False, "missing",
                 "apt-get update && apt-get install -y docker-compose-v2" if apt else None, True,
                 "https://docs.docker.com/compose/install/")
    elif docker and info and "permission denied" in info.stderr.lower():
        if _in_docker_group():
            item("docker", "Docker", False, "installed, but it needs a fresh "
                 "login before you can use it. " + relogin)
        else:
            item("docker", "Docker", False, "installed, but your account isn't "
                 "allowed to use it yet", f"usermod -aG docker {_user()}", True,
                 after=relogin)
    elif docker and linux:
        item("docker", "Docker", False, "installed, but not running",
             "systemctl enable --now docker", True)
    elif docker:
        item("docker", "Docker", False, "installed, but not running. Open the "
             "Docker Desktop app and wait until it says it is running")
    elif apt:
        item("docker", "Docker", False, "not installed",
             "apt-get update && apt-get install -y docker.io docker-compose-v2 "
             f"&& usermod -aG docker {_user()}", True, after=relogin)
    elif winget:
        item("docker", "Docker", False, "not installed",
             WINGET.format("Docker.DockerDesktop"),
             link="https://docs.docker.com/desktop/",
             after="Open Docker Desktop once. It asks you to sign in: a free "
                   "account or \"Continue with Google\" both work.")
    else:
        item("docker", "Docker", False, "not installed",
             link="https://docs.docker.com/engine/install/" if linux else
             "https://docs.docker.com/desktop/")

    # Ollama: runs the AI on this computer
    if _ollama_models() is not None:
        item("ollama", "Ollama", True, "running")
    elif shutil.which("ollama") and linux:
        item("ollama", "Ollama", False, "installed, but not running",
             "systemctl enable --now ollama", True)
    elif shutil.which("ollama"):
        item("ollama", "Ollama", False, "installed, but not running. Open the "
             "Ollama app")
    elif apt:
        item("ollama", "Ollama", False, "not installed",
             "apt-get update && apt-get install -y curl && "
             "curl -fsSL https://ollama.com/install.sh | sh", True,
             "https://ollama.com/download")
    elif winget:
        item("ollama", "Ollama", False, "not installed",
             WINGET.format("Ollama.Ollama"), link="https://ollama.com/download")
    else:
        item("ollama", "Ollama", False, "not installed",
             link="https://ollama.com/download")

    # Linux only: Docker can't reach ollama until it listens beyond localhost
    if linux and (out[-1]["ok"] or shutil.which("ollama")):
        try:
            fixed = "0.0.0.0" in OVERRIDE.read_text(encoding="utf-8")
        except OSError:
            fixed = False
        item("network", "Docker can reach Ollama", fixed,
             "set up" if fixed else "one-time setting needed", None if fixed else
             "mkdir -p /etc/systemd/system/ollama.service.d && "
             "printf '[Service]\\nEnvironment=\"OLLAMA_HOST=0.0.0.0\"\\n' "
             "> /etc/systemd/system/ollama.service.d/override.conf && "
             "systemctl daemon-reload && systemctl restart ollama", True,
             after="Ollama now also answers other computers on your network. On "
                   "a network you don't trust, block port 11434 in your "
                   "firewall.")
    return out


def offer(cmd: str, why: str, admin: bool = True) -> bool:
    """Show the exact command, offer to run it right here. Returns True if
    it ran and succeeded; the command stays on screen for copy-paste if not."""
    print(f"\n  {why}")
    if admin:                   # one password prompt for the whole line
        import shlex
        cmd = "sudo sh -c " + shlex.quote(cmd)
    priv = " with administrative privileges" if admin else ""
    print(f"  run this command{priv} to continue:")
    print(f"\n      {cmd}\n")
    if ask_yn(f"  run {'the permission command' if admin else 'that command'} "
              "now?", "y"):
        ok = subprocess.run(cmd, shell=True).returncode == 0
        print("  done." if ok else
              f"  that command failed; fix it, then rerun: {PY} setup.py")
        return ok
    return False


def _model_present(model: str, have: list) -> bool:
    """Exact match when a tag like :3b is given; base match when untagged."""
    return any(h == model or (":" not in model and h.split(":")[0] == model)
               for h in have)


def _ollama_models() -> list | None:
    """Installed model names (with tags) if ollama is reachable, else None."""
    try:
        with urllib.request.urlopen(f"{OLLAMA}/api/tags", timeout=3) as r:
            return [m["name"] for m in json.load(r).get("models", [])]
    except OSError:
        return None


def _human(n: float) -> str:
    """Bytes as a short human size, e.g. 1.9GB."""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}TB"


def _draw_bar(label: str, done: int, total: int, width: int = 26) -> None:
    """Redraw an in-place percent bar on the current line. With no byte
    total (manifest / verify / write phases) it shows the phase, no number."""
    if total > 0:
        frac = max(0.0, min(1.0, done / total))
        filled = int(frac * width)
        bar = "#" * filled + "." * (width - filled)
        line = (f"  {label:<20.20} [{bar}] {frac * 100:5.1f}%  "
                f"{_human(done)}/{_human(total)}")
    else:
        line = f"  {label:<20.20} [{'.' * width}]    ...   "
    # trailing pad clears leftovers when a line gets shorter
    sys.stdout.write("\r" + line + "        ")
    sys.stdout.flush()


def pull_progress(model: str):
    """Download an ollama model, yielding (what it is doing, bytes done, bytes
    in all) as it goes. Every layer is summed, so it covers the whole model.
    Raises OSError with the reason when the download fails."""
    req = urllib.request.Request(
        f"{OLLAMA}/api/pull",
        data=json.dumps({"model": model, "stream": True}).encode(),
        headers={"Content-Type": "application/json"})
    layers: dict[str, tuple[int, int]] = {}   # digest -> (completed, total)
    with urllib.request.urlopen(req, timeout=None) as r:
        for raw in r:
            if not raw.strip():
                continue
            msg = json.loads(raw)
            if msg.get("error"):
                raise OSError(msg["error"])
            digest, total = msg.get("digest"), msg.get("total")
            if digest and total:
                layers[digest] = (msg.get("completed", 0), total)
                yield ("downloading", sum(c for c, _ in layers.values()),
                       sum(t for _, t in layers.values()))
            else:
                yield msg.get("status", "") or "working", 0, 0


def _pull_model(model: str) -> bool:
    """pull_progress with a bar. The ollama CLI's spinner can hide the percentage
    in some terminals; this always shows how far along the download is."""
    print(f"\n  downloading {model} ...")
    try:
        for status, done, total in pull_progress(model):
            _draw_bar(status, done, total)
    except (OSError, ValueError) as e:
        print(f"\n  [--] download failed: {e}")
        print(f"       you can retry by hand:  ollama pull {model}")
        return False
    print(f"\n  [ok] {model} downloaded successfully")
    return True


def _run_with_bar(label: str, cmd: list, cwd: str | None = None) -> int:
    """Run a command that gives no parseable percentage (e.g. an image
    build) while animating an indeterminate progress bar, so the step never
    looks frozen. Returns the process return code; output stays captured."""
    result: dict = {}

    def _go():
        result["proc"] = subprocess.run(cmd, cwd=cwd,
                                         capture_output=True, text=True)

    t = threading.Thread(target=_go, daemon=True)
    t.start()
    width, pos, span = 26, 0, 2 * (26 - 4)
    while t.is_alive():
        block = pos % span
        if block > width - 4:        # bounce the lit block back across the bar
            block = span - block
        bar = ["."] * width
        for i in range(4):
            bar[block + i] = "#"
        sys.stdout.write(f"\r  {label:<18.18} [{''.join(bar)}]   working ...   ")
        sys.stdout.flush()
        pos += 1
        time.sleep(0.15)
    t.join()
    sys.stdout.write("\r" + " " * (width + 44) + "\r")   # clear the line
    sys.stdout.flush()
    return result["proc"].returncode if result.get("proc") else 1


def _reboot_pending() -> bool:
    """Windows: True if a reboot is queued (e.g. the Docker install just enabled
    the WSL2 / Virtual Machine Platform features). Checks the standard pending-
    reboot markers; returns False on any error or non-Windows, so we never block
    setup on a bad read (Docker Desktop also prompts on first launch if needed)."""
    checks = [
        ["reg", "query", r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion"
         r"\Component Based Servicing\RebootPending"],
        ["reg", "query", r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion"
         r"\WindowsUpdate\Auto Update\RebootRequired"],
        ["reg", "query", r"HKLM\SYSTEM\CurrentControlSet\Control\Session Manager",
         "/v", "PendingFileRenameOperations"],
    ]
    for cmd in checks:
        try:
            if subprocess.run(cmd, capture_output=True).returncode == 0:
                return True
        except OSError:
            return False        # no `reg` (non-Windows): not our concern here
    return False


def _offer_restart() -> None:
    """Windows: Docker's WSL2 setup needs a reboot. Ask whether to reboot now
    (shutdown /r, cancellable with `shutdown /a`) or let the user do it. Either
    way setup STOPS here -- it can't continue until WSL2 is active. The next
    launch of WINDOWS_START_HERE.cmd resumes (everything is saved)."""
    print()
    if ask_yn("  reboot now to finish the install?", "y"):
        subprocess.run(["shutdown", "/r", "/t", "10"])
        print("\n  rebooting in 10 seconds (cancel with: shutdown /a). when "
              "you're back,")
        print("  double-click WINDOWS_START_HERE.cmd again to finish. your "
              "progress is saved.")
    else:
        print("\n  ok. reboot your PC yourself, then double-click "
              "WINDOWS_START_HERE.cmd")
        print("  again to finish. your progress is saved.")
        print("  (setup stops here: it can't continue until WSL2 is active "
              "after the reboot.)")
    # exit 2 (not 0): start.py then prints "finish later" instead of firing a
    # doomed `docker compose run` (docker isn't usable until the reboot). the
    # relaunch of WINDOWS_START_HERE.cmd after the reboot resumes.
    sys.exit(2)


def step_deps(advanced: bool = False) -> bool:
    print("==== [2] dependencies " + "=" * 42)
    print()
    said, tried = set(), set()
    while True:         # one fix can change what the next check finds
        checks = system_checks()
        for c in checks:
            if c["ok"] and c["key"] not in said:
                print(f"  [ok] {c['label']}: {c['say']}")
                said.add(c["key"])
        todo = next((c for c in checks
                     if not c["ok"] and c["key"] not in tried), None)
        if todo is None:
            break
        tried.add(todo["key"])
        why = f"[--] {todo['label']}: {todo['say']}"
        if todo["cmd"] and offer(todo["cmd"], why, admin=todo["admin"]):
            if todo["after"]:
                print(f"  IMPORTANT: {todo['after']}")
            if todo["key"] == "docker" and os.name == "nt" and _reboot_pending():
                print("  a reboot is required to finish enabling WSL2.")
                _offer_restart()             # offers reboot, then stops setup
            time.sleep(3)                    # let a fresh service come up
        elif not todo["cmd"]:
            print(f"  {why}")
            if todo["link"]:
                print(f"       {todo['link']}")
    ready = all(c["ok"] for c in checks)
    daemon = next(c["ok"] for c in checks if c["key"] == "docker")
    have = _ollama_models()

    # advanced mode runs the bot inside a discord.py-equipped image; build it
    # here (BEFORE the model blobs) so it doesn't stall on first launch. the
    # Discord ACCOUNT was already confirmed back in step_choose.
    if advanced and daemon:
        # auto-build (no gate): the user already opted into advanced + has an
        # account, so just do it and report status like the other deps
        print("  [ok] discord is installing")
        rc = _run_with_bar("discord", ["docker", "compose", "--profile",
                                       "advanced", "build", "bot"],
                           cwd=str(HERE))
        if rc == 0:
            print("  [ok] discord installed successfully")
        else:
            ready = False
            print("  [--] bot build failed; it'll retry on first run")

    if have is None:
        ready = False
        judge = judge_model()
        print(f"  once ollama is up:  ollama pull nomic-embed-text "
              f"&& ollama pull {judge}")
        print("  (no GPU? see the 'No GPU?' note in docs/manual-setup.md)")
    else:
        step_model(have, True)      # AI-blob section: choose the judge, then
        judge = judge_model()       # download ONLY it + the embedder below
        # no gate here: confirming the model above IS the consent. just pull
        # the embedder + the chosen judge, nothing else
        for model in ("nomic-embed-text", judge):
            # exact match when a tag like :3b is specified; base match
            # only for untagged names (resolves to :latest)
            if _model_present(model, have):
                print(f"  [ok] {model} already downloaded")
            elif not _pull_model(model):
                ready = False
    return ready


# -------------------------------------------------------------- advanced ----
# Every click of making the bot, for the window and the terminal alike: a key (what
# box or button goes with it), a title, what to do, and the pages it links to.
# {token} and so on become that step's number.
BOT_PAGE = "https://discord.com/developers/applications"
_DISCORD_STEPS = (
    ("account", "Sign In to Discord",
     ("Discord is a free chat app. Your bot will message you there.",),
     (("Make a free account", "https://discord.com/register"),
      ("Sign in", "https://discord.com/login"))),
    ("phone", "Have an Authenticator App Ready",
     ("Discord may ask for a code from one before you can make a bot. It is a free "
      "app on your phone that shows a new 6 digit code every 30 seconds.",
      "Never used one? On your phone, search the App Store or Play Store for \"Google "
      "Authenticator\" and install it. Then set it up with Discord's manual below, and "
      "save the backup codes it gives you."),
     (("Discord's manual for the authenticator app",
       "https://support.discord.com/hc/en-us/articles/"
       "26304482627095-Using-an-Authenticator-App-on-Discord"),)),
    ("create", "Make the Bot",
     ("Open the page below and sign in there too. A box asks for a name: type any "
      "name, like Automatch, accept the terms and click Create.",
      "No box? Click New Application at the top right."),
     (("Open Discord's page for making bots",
       "https://discord.com/developers/applications?new_application=true"),)),
    ("intent", "Let It Read Your Messages",
     ("You are now on your bot's own page. (Closed it? Open the page below and click "
      "your bot.)",
      "In the menu on the left, click Bot.",
      "Scroll down to the heading Privileged Gateway Intents. There are three switches "
      "under it.",
      "Turn ON the one called Message Content Intent, usually the last. Leave Presence "
      "Intent and Server Members Intent off.",
      "If Save Changes shows up at the bottom, click it, or the switch goes back off.",
      "Leave every other setting as it is. Older guides also send you to the OAuth2 "
      "page to tick permissions. You don't need to: the invite in step {invite} asks "
      "for them by itself."),
     (("Open your bot's page", BOT_PAGE),)),
    ("token", "Copy Its Token",
     ("Still on the Bot page, find Token. Click Reset Token, then Yes, do it!",
      "Discord may ask for your password or a code. Then click Copy and paste it here.",
      "It works like a password, so never show it to anyone."), ()),
    ("server", "Make a Server",
     ("A bot can only message people it shares a server with. Already have a server "
      "of your own? Skip this step.",
      "In Discord, click the + at the bottom of the list on the far left, then Create "
      "My Own, then For me and my friends. Give it any name and click Create."),
     (("Open Discord", "https://discord.com/channels/@me"),
      ("Discord's own guide", "https://support.discord.com/hc/en-us/articles/"
       "204849977-How-do-I-create-a-server"))),
    ("invite", "Invite the Bot to Your Server",
     ("Open the bot's invite, pick your server, click Continue, then Authorize.",
      "The invite already asks for every permission the bot needs: sending messages, "
      "attaching files and reading the chat. Leave them ticked.",
      "Does Discord say \"Integration requires code grant\"? Go back to the Bot page, "
      "turn OFF Requires OAuth2 Code Grant, save, and open the invite again."), ()),
    ("id", "Copy Your User ID",
     ("In Discord, click the gear at the bottom left. Open Developer (some versions "
      "call it Advanced) and turn ON Developer Mode. Close the settings.",
      "Click your own picture at the bottom left, then Copy User ID, and paste it "
      "here. It is a long number."), ()),
    ("test", "Try It", ("The bot sends you a message in Discord.",), ()),
    ("review", "Review (Optional)",
     ("Off unless you turn it on.",
      "At the end of each list you grade every job Great, OK or Bad, say why when it "
      "wasn't great, and pick up to 3 you liked most.",
      "It isn't necessary, but your answers are compiled, and you can tune the program "
      "with them. docs/tuning.md explains how.",
      "Tuning is not automatic. This only turns on collecting the data: you do the "
      "tuning yourself, based on what you gather."), ()),
)
STEP = {key: n for n, (key, *_) in enumerate(_DISCORD_STEPS, 1)}


def discord_steps() -> list:
    return [(key, title, [x.format(**STEP) for x in todo], links)
            for key, title, todo, links in _DISCORD_STEPS]


def _discord(path: str, token: str, data: dict | None = None):
    """One call to Discord as the bot. Raises OSError (HTTPError when Discord said
    no) or ValueError."""
    req = urllib.request.Request(
        "https://discord.com/api/v10" + path,
        data=json.dumps(data).encode() if data else None,
        headers={"Authorization": f"Bot {token}", "Content-Type": "application/json",
                 "User-Agent": "automatch-setup"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.load(r)


def bot_check(token: str) -> tuple[dict, str]:
    """(what Discord says about the bot, what is wrong with the token). The first
    holds its name, id, invite link, whether it may read messages (intent) and the
    servers it is in; None for the last two when Discord doesn't say."""
    again = f"Click Reset Token and copy it again (step {STEP['token']})."
    try:
        me = _discord("/users/@me", token)
    except urllib.error.HTTPError as e:
        return {}, (f"Discord doesn't accept this token. {again}" if e.code == 401 else
                    f"Discord answered with error {e.code}. Try again in a minute.")
    except OSError:
        return {}, "Discord can't be reached. Is this computer online?"
    except ValueError:              # letters no token has
        return {}, f"That isn't a token. {again}"
    # the link asks for exactly what the bot uses: Send Messages (0x800), Attach
    # Files (0x8000) and Read Message History (0x10000)
    out = {"name": me.get("username"), "id": str(me.get("id")),
           "invite": "https://discord.com/oauth2/authorize?client_id="
                     f"{me.get('id')}&scope=bot&permissions=100352",
           "intent": None, "servers": None}
    try:                            # the two Message Content flags, big bots and small
        out["intent"] = bool(int(_discord("/applications/@me", token)["flags"])
                             & (1 << 18 | 1 << 19))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        out["servers"] = [str(g["name"]) for g in _discord("/users/@me/guilds", token)]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return out, ""


def cli_path() -> Path:
    """Where the `automatch` command lives."""
    if os.name == "nt":
        return (Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft"
                / "WindowsApps" / "automatch.bat")
    return Path.home() / ".local" / "bin" / "automatch"


def other_install() -> str:
    """The folder an existing `automatch` command starts, when that isn't this
    one. '' = there is none, or it is ours to update."""
    try:
        text = cli_path().read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""
    m = re.search(r'(?m)^cd (?:/d )?"([^"]+)"', text)
    return m[1] if m and Path(m[1]) != HERE else ""


def _install_cli() -> bool:
    """Install a global `automatch` command that starts the bot from
    anywhere. Generated per-OS. Returns True when it's ready to use."""
    try:
        if os.name == "nt":      # native Windows: a .bat on the default PATH
            bindir = (Path(os.environ.get("LOCALAPPDATA", ""))
                      / "Microsoft" / "WindowsApps")
            if not bindir.is_dir():
                return False
            (bindir / "automatch.bat").write_text(
                "@echo off\r\n"
                "chcp 65001 >nul\r\n"      # the folder's name may hold any letter
                f'cd /d "{HERE}"\r\n'
                "python start.py --bot\r\n",
                encoding="utf-8", newline="")
            return True
        bindir = Path.home() / ".local" / "bin"   # linux / mac / WSL
        bindir.mkdir(parents=True, exist_ok=True)
        cli = bindir / "automatch"
        cli.write_text(
            "#!/bin/sh\n"
            f'cd "{HERE}" || exit 1\n'
            "# start.py checks the site logins, stops a bot that is still on, and opens\n"
            "# the setup window when you send the bot !edit\n"
            "exec python3 start.py --bot\n", encoding="utf-8")
        cli.chmod(0o755)
        return str(bindir) in os.environ.get("PATH", "")
    except OSError:
        return False


def hello(token: str, uid: str, cid: str, start_hint: str) -> str:
    """One message from the bot, so you SEE it is alive and learn where it talks to
    you. '' when it was sent, else what went wrong and which step fixes it."""
    msg = ("I'm alive! this chat is where I'll talk to you.\n"
           f"start me by {start_hint},\n"
           "then DM me `!match` to start scraping!")
    try:
        if not cid:
            cid = _discord("/users/@me/channels", token, {"recipient_id": uid})["id"]
        _discord(f"/channels/{cid}/messages", token, {"content": msg})
        return ""
    except urllib.error.HTTPError as e:
        try:
            said = json.load(e)
        except ValueError:
            said = {}
        code = said.get("code")
        if e.code == 401:
            return f"Discord doesn't accept the token (step {STEP['token']})."
        if code == 50278:
            return ("You and the bot don't share a server yet "
                    f"(steps {STEP['server']} and {STEP['invite']}).")
        if code == 50007:
            return ("Discord blocked the message. Is the bot in your server (step "
                    f"{STEP['invite']})? If it is, right-click the server's icon, open "
                    "Privacy Settings, turn ON Direct Messages and try again.")
        if code in (10013, 50033, 50035):
            return f"That isn't your user ID. Copy it again (step {STEP['id']})."
        return f"Discord said no: {said.get('message') or e.code}."
    except (OSError, ValueError, KeyError):
        return "Discord can't be reached. Is this computer online?"


def _save_env(lines: list) -> None:
    """.env holds the bot's token, so only you can read it."""
    ENV.touch(mode=0o600)
    ENV.chmod(0o600)
    ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_env(updates: dict) -> None:
    """Update .env keeping every non-DISCORD line that's already there."""
    lines = []
    if ENV.exists():
        lines = [l for l in ENV.read_text(encoding="utf-8").splitlines()
                 if not l.startswith("DISCORD_")]
    lines += [f"{k}={v}" for k, v in updates.items() if v]
    _save_env(lines)


def _env() -> dict:
    try:
        lines = ENV.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    return dict(x.split("=", 1) for x in lines if "=" in x and not x.startswith("#"))


def login() -> dict:
    return {k: v for k, v in _env().items() if k.startswith("DISCORD_")}


def bot_wanted() -> bool:
    """You chose the Discord bot, so that is what start.py starts."""
    env = _env()
    return bool(env.get("DISCORD_BOT_TOKEN")) and RESUME_TEMPLATE.exists() \
        and env.get("AUTOMATCH_BOT") != "off"


def set_bot(on: bool) -> None:
    """Remember the choice. Off keeps the bot's login, for changing your mind."""
    if on == bot_wanted() or not _env().get("DISCORD_BOT_TOKEN"):
        return
    lines = [x for x in ENV.read_text(encoding="utf-8").splitlines()
             if not x.startswith("AUTOMATCH_BOT=")]
    _save_env(lines + ([] if on else ["AUTOMATCH_BOT=off"]))


def step_choose() -> bool:
    print("==== [1] what version of automatch do you want? " + "=" * 16)
    print()
    print("  simple:   finds and ranks jobs based on your metrics (less setup). you")
    print("            get an html page that automatically opens when the program is")
    print("            done. it lists your top jobs, each with a link")
    print()
    print("  full:     everything in simple, and it builds a custom resume for each")
    print("            of your top jobs (more setup). the list comes to your Discord")
    print("            instead of opening as a page.")
    print()
    print("            during the evaluation, Ollama searches the job description for")
    print("            skills they are seeking in a candidate that aren't on your")
    print("            resume yet. the bot then asks you in Discord if you have them.")
    print("            you can then pick one, and it's added to that job's resume.")
    print("            the skill is then stored in your skills keyword bank: if the")
    print("            bot ever sees it in another job, it adds it automatically,")
    print("            without asking again.")
    print()
    print("            each resume is saved as a PDF and a .docx file in")
    print("            automatch/project_files/output/resumes/, in a folder for each")
    print("            job: J01, J02 and so on, and W1 for the wild card.")
    print()
    print("            this version requires a free Discord account. the setup walks")
    print("            you through making the bot. adds about 15 minutes.")
    print()
    if not ask_yn("use the full version?\n ", "n"):
        return False
    # full REQUIRES a Discord account; a script can't create one, so just
    # make sure they have it (open the signup page) before going further
    print("  the full version needs a free Discord account.")
    print("  don't have one? make one here: https://discord.com/register")
    print()
    while not ask_yn("  do you have a Discord account?", "y"):
        print("  make one first (free, ~1 min): https://discord.com/register")
    return True


def step_discord() -> bool:
    """ADVANCED ONLY: bot credentials walkthrough -> .env."""
    print("\n==== [7] discord bot " + "=" * 43)
    print()
    (HERE / "output" / "resumes").mkdir(parents=True, exist_ok=True)
    print("  the bot is yours alone and messages only you. do one step at a time;")
    print("  paste what a step asks for, or just press enter to go on.")
    token = uid = cid = ""
    bot: dict = {}
    for n, (key, title, todo, links) in enumerate(discord_steps(), 1):
        if key == "test":               # done below, once everything is saved
            break
        print(f"\n   {n}. {title}")
        for x in todo:
            print(textwrap.fill(x, 70, initial_indent="      - ",
                                subsequent_indent="        "))
        for words, url in links:
            print(f"      {words}: {url}")
        if key == "invite" and bot:
            print(f"      the invite: {bot['invite']}")
        if key == "invite" and not bot:
            print("      no invite link without a working token. in the page for making")
            print("      bots: OAuth2 -> URL Generator -> scope 'bot' + Send Messages,")
            print("      Attach Files, Read Message History -> open the URL")
        while key == "token" and not token:
            token = ask_secret("      user input (paste the token, "
                               "then enter): ")
            if token and ask_yn("    show the token to double-check it?", "n"):
                print(f"      token: {token}")
            if token:
                bot, bad = bot_check(token)
                if bot:
                    print(f"      it works. your bot is called {bot['name']}")
                    if bot["intent"] is False:
                        print("      but Message Content Intent is still off: do step "
                              f"{STEP['intent']} again")
                else:
                    print(f"      {bad}")
                    if not ask_yn("    save it anyway?", "n"):
                        token = ""
        if key == "id":
            uid = input("      user input (your USER ID; blank to use a channel "
                        "instead): ").strip()
            cid = "" if uid else ask_nb("channel ID for the bot to post in",
                                        example="112233445566778899")
        elif key != "token":
            input("      --> enter ")
    _write_env({"DISCORD_BOT_TOKEN": token,
                "DISCORD_USER_ID": uid, "DISCORD_CHANNEL_ID": cid})
    other = other_install()
    cli_ok = (not other or ask_yn(
        f"the `automatch` command already starts another copy, in\n  {other}\n"
        "  make it start this one instead?", "n")) and _install_cli()
    hint = ("typing `automatch` in your terminal" if cli_ok else
            "running `docker compose --profile advanced run --rm bot` "
            "in the project folder")
    print()
    bad = hello(token, uid, cid, hint)
    if bad:
        print(textwrap.fill(bad, 70, initial_indent="  ", subsequent_indent="  "))
        print("  (the bot will try again when it starts)")
    else:
        print("  the bot messaged you on Discord")
    _, title, todo, _ = discord_steps()[STEP["review"] - 1]
    print(f"\n   {STEP['review']}. {title}")
    for x in todo:
        print(textwrap.fill(x, 70, initial_indent="      - ",
                            subsequent_indent="        "))
    set_source("review", ask_yn("      turn on the review?", "n"))
    return cli_ok


def step_icon(advanced: bool) -> None:
    """Offered at the first setup; after that a plain enter keeps it as it is."""
    want = ask_yn("put an Automatch icon on your desktop?" + wrapped(ICON[advanced]),
                  "y" if desktop_icon.there() or not desktop_icon.other() else "n")
    bad = desktop_icon.put(want, lambda folder: ask_yn(
        f"the icon there already starts another copy, in\n  {folder}\n"
        "  make it start this one instead?", "n"))
    if bad:
        print(f"  the icon couldn't be made: {bad}")
    print()


def main() -> None:
    # user-owned BEFORE docker can create it as root on a fresh clone
    (HERE / "output").mkdir(exist_ok=True)
    # .env is gitignored, so a fresh clone ships without one; create it up
    # front so nothing downstream (compose, the bot build) trips on it missing
    if not ENV.exists():
        ENV.write_text("", encoding="utf-8")
    print("=" * 66)
    print("  automatch setup: answer a few questions, then it just runs")
    print("=" * 66)
    print()
    print("  automatch scrapes and grades large amounts of job descriptions, based")
    print("  on metrics you define. it uses a program called Ollama, which lets your")
    print("  computer run an AI locally on your GPU/CPU. that keeps your data safe:")
    print("  everything is read and graded on your own computer, never by an AI")
    print("  company, and you get to choose which companies receive your resume.")
    print()
    advanced = step_choose()
    ready = step_deps(advanced)     # installs first: the questionnaire's
    print()                         # spellcheck needs ollama running
    old = {}
    if PROFILE.exists():
        try:
            old = profile.answers(PROFILE.read_text(encoding="utf-8"))
        except ValueError as e:
            print(f"  your profile.yaml can't be read ({e}); starting fresh.")
    redo = not old or ask_yn(
        "config/profile.yaml already exists\n  redo it from scratch?", "n")
    spell = None                    # background spell-check handle
    fixes: dict = {}
    if redo:
        s = step_search()
        step_startup_site(s["prefer_startups"])
        metrics, s["top_n"], s["wildcard"], s["avoid"] = step_metrics()
        s["threshold"] = old.get("threshold") or 0      # not asked: see tuning.md
        s["extra"] = old.get("extra") or []
        step_resume(advanced)       # first: a bridge list asks what to do with it
        bridges = old.get("bridges") or []
        if not bridges or not ask_yn(
                f"keep your bridge lists ({', '.join(b['name'] for b in bridges)})?",
                "y"):
            bridges = step_bridges(s["country"], metrics, s["terms"], advanced,
                                   s["radius"] if s["home"] else 0)
        # spell-check is the slow part on a weak CPU (one model call per
        # answer). Run it in the background while the user does the
        # Discord step, then join it just before writing the profile, so a
        # slow machine never stalls the questionnaire.
        s.update(metrics=metrics, bridges=bridges)

        def _spell():
            try:
                known = saved_texts(old) if old.get("terms") else ()
                fixes.update(find_typos(s, judge_model(), known) or {})
            except Exception:       # never lose the answers to a spell-fail
                fixes.clear()
        spell = threading.Thread(target=_spell, daemon=True)
        spell.start()
    else:
        print("  keeping your existing profile.")
        step_resume(advanced)
    cli_ok = True
    if advanced:
        cli_ok = step_discord()
    if spell is not None:
        if spell.is_alive():
            print("\n  finishing spell-check of your answers...")
        spell.join()
        if fixes:
            print("\n  spell-check fixed:")
            for typed, right in fixes.items():
                print(f"    {typed} -> {right}")
        s = use_fixes(s, fixes)
        write_profile(s, s["metrics"], s["bridges"])
    print()
    step_icon(advanced)
    if not (ready and RESUME.exists()):
        print("  (finish the [--] items flagged above first)")
        print()
    if advanced:
        start = ('"automatch"' if cli_ok else
                 '"docker compose --profile advanced run --rm bot"')
        print(f"  to start the bot: run {start} in the terminal and keep it")
        print("  open. then in Discord, reply to the bot's DM with !match to")
        print("  start the program.")
        print()
        print(f"  to re-run later (no setup needed): run {start} again and send")
        print("  commands to the bot's DMs. !commands lists them all.")
    else:
        print(f"  to run it (anytime, no setup needed): {PY} start.py")
    print()
    print(textwrap.fill(SUPPORT[0], 70, initial_indent="  ", subsequent_indent="  "))
    print(f"  {DONATE}")
    print(f"  {SUPPORT[1]}")
    set_bot(advanced)
    # for start.py: 2 = don't run docker yet, 4 = start the bot
    sys.exit(2 if not ready else 4 if advanced else 0)


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\n  setup cancelled; nothing else was changed.")
        sys.exit(1)
