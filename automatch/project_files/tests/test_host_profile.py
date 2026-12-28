"""profile.yaml: what the wizard writes reads back the same, with and without
pyyaml, and settings it doesn't know about are kept. Runs on this computer:

    python3 tests/test_host_profile.py
"""
import copy
import shutil
import sys

import sample
from sample import check

root = sample.setup()

from core import profile, zips  # noqa: E402

ANSWERS = {
    "name": "John", "terms": ["Mechanic", "C++ Developer", "yes"],
    "loc": "Philadelphia, PA", "home": "1 Main St, Philadelphia, PA 19103",
    "country": "USA", "radius": 25, "distance_boost": True, "distance_steps": [40, 60, 80], "age": 48, "cap": 100, "per_company": 3, "level": "entry", "near": False,
    "entry_only": True, "interns": True, "salary_only": True, "studied": "Physics: Applied",
    "prefer_my_field": True, "avoid_degrees": ["Civil Engineering", "Art: Modern"],
    "prefer_startups": True, "boost_words": ["C++", "claude code"],
    "places": ["local", "remote"], "job_types": ["part time"], "skip_senior": False,
    "lower_words": ["night shift", "C#: any"], "salary": 60000, "excludes": ["Bad: Corp", "amazon"], "threshold": 0.4,
    "avoid": "Do I need a clearance?; Is it: a # 1 job?",
    "wildcard": 'a "fast" startup: many skills', "extra": [],
    "metrics": [copy.deepcopy(profile.INTERVIEW_ODDS)],
    "bridges": [{"name": "kitchen", "terms": ["Prep Cook"], "words": ["cook"],
                 "salary": "18.5/hr", "miles": 12, "top_n": 5, "resume_match": False, "tag": "Safety: # 1",
                 "avoid": "Would I work nights?; Is it a # 1 job?",
                 "metrics": copy.deepcopy(profile.BRIDGE_METRICS)},
                {"name": "retail", "terms": ["Cashier"], "words": None,
                 "salary": "", "miles": "", "top_n": 10, "resume_match": True, "avoid": "", "tag": "",
                 "metrics": copy.deepcopy(profile.BRIDGE_METRICS[1:])}]}


def same(a: dict, b: dict) -> list:
    """The answers that differ, ignoring what only the reader adds."""
    out = [k for k in ANSWERS if k != "bridges" and str(a[k]) != str(b[k])]
    for x, y in zip(a["bridges"], b["bridges"]):
        out += [f"{x['name']}.{k}" for k in ANSWERS["bridges"][0]
                if str(x[k] or 0) != str(y[k] or 0)]
    return out + (["count"] if len(a["bridges"]) != len(b["bridges"]) else [])


# levels: yours gets the most, each one away a step less, both ways
kept = profile.settings.config
profile.settings.config = lambda: {"boosts": {"target_level": 0.3, "each_level_away": "x",
                                              "boost_word": 5, "nonsense": 1}}
check("your own boost numbers count, and a wrong one is left out",
      profile.boosts() == {**profile.BOOSTS, "target_level": 0.3}
      and profile.level_boosts("level 2")["level 3"] == 0.25)
profile.settings.config = kept
check("a score change is written the same everywhere", [profile.score_change(x) for x in (
    0.1, -0.05, 0.175, 0, 0.0001, 1)] == ["+0.10", "-0.05", "+0.175", "0", "0", "+1.00"])
check("level 2 is boosted most, its neighbours less", profile.level_boosts("level 2")
      == {"intern": -0.15, "entry": 0.0, "level 1": 0.05, "level 2": 0.1,
          "level 3": 0.05, "level 4": 0.0, "staff+": -0.05, "unstated": 0.0})
check("both ends of the scale work",
      profile.level_boosts("entry")["staff+"] == -0.15
      and profile.level_boosts("senior")["entry"] == -0.15
      and profile.level_boosts("senior")["staff+"] == 0.1)
check("a level is read however it is typed",
      [profile.read_level(x, False)[0] for x in ("2", 2, "Level 2", "Senior", "staff+")]
      == ["level 2"] * 3 + ["senior"] * 2)
check("older profiles keep their meaning", profile.read_level("entry") == ("entry", True)
      and profile.read_level("senior only") == ("senior", True)
      and profile.read_level("default") == profile.read_level(None) == ("", False)
      and profile.read_level("entry", False) == ("entry", False)
      and profile.read_level("level 3", "yes") == ("level 3", True))
check("hiding far levels keeps one either way", profile.near_levels("level 1")
      == ["entry", "level 1", "level 2", "unstated"])

text = profile.render(ANSWERS)
full = profile.parse
for label, parse in (("pyyaml", full), ("no pyyaml", profile._mini)):
    profile.parse = parse
    try:
        diff = same(ANSWERS, profile.answers(text))
    except ValueError as e:
        diff = [str(e)]
    check(f"written answers read back the same ({label}) {diff or ''}", not diff)
    check(f"no job limit stays no limit ({label})", profile.answers(
        profile.render({**ANSWERS, "cap": ""}))["cap"] == "" and profile.answers(
        text.replace("max_jobs: 100", "max_jobs:   # old comment"))["cap"] == "")
try:
    import yaml
    check("both readers agree on the sample profile",
          profile._mini(sample.PROFILE) == yaml.safe_load(sample.PROFILE))
    check("both readers agree on a written one",
          profile._mini(text) == yaml.safe_load(text))
    shipped = (sample.APP / "config" / "profile.example.yaml").read_text()
    check("both readers agree on the shipped example",
          profile._mini(shipped) == yaml.safe_load(shipped))
except ImportError:
    print("  (no pyyaml here: comparison with it skipped)")
profile.parse = full

again = profile.answers(text)
check("saving twice changes nothing", profile.render(again) == text)

by_hand = text.replace("vectors:\n  interview_odds:",
                       "note_to_self: keep me\n\nvectors:\n  fit:\n"
                       "    kind: cosine\n    weight: 2\n  interview_odds:", 1) \
    .replace("    startup_boost: 0\n    cosine_weight: 0",
             "    startup_boost: 0\n    skip_title_levels: [staff+]\n"
             "    cosine_weight: 0", 1)
kept = profile.answers(by_hand)
back = profile.render(kept)
check("a setting added by hand is kept", "note_to_self: keep me" in back)
check("a question with a kind is kept, once", profile.parse(back)["vectors"]
      == profile.parse(by_hand)["vectors"] and back.count("\nvectors:") == 1)
check("...and the rest of the file still means the same",
      profile.parse(back) == profile.parse(by_hand))
kept["bridges"][0]["changed"] = True
kept["bridges"][0]["top_n"] = 7
back = profile.render(kept)
check("an edited list keeps the settings the wizard doesn't know",
      "skip_title_levels: [staff+]" in back and "top_n: 7" in back)

only = profile.replace_lanes(text, again["bridges"][:1])
check("removing one list leaves the rest of the file alone",
      only.split(profile.LANES_MARKER)[0] == text.split(profile.LANES_MARKER)[0]
      and list(profile.parse(only)["lanes"]) == ["kitchen"])
check("removing every list removes the block",
      "lanes" not in profile.parse(profile.replace_lanes(text, [])))

check("pay is understood however it is typed",
      [profile.yearly(x) for x in ("$60k", "60,000", "18/hr", "", None)]
      == [60000, 60000, 37440, None, None])
YEAR = ("60k", "60K", "60,000", "60000", "60000.00", "$60,000", " 60 000 ", "60.000",
        "60k a year", "60000/yr")
HOUR = ("27", "27.00", "$27", "27,00", "27/hr", "27 an hour", "27 per hour", "27hourly")
check("a year's pay in every spelling",
      {profile.read_pay(x, "year", "USA") for x in YEAR} == {(60000, "year")})
check("an hour's pay in every spelling",
      {profile.read_pay(x, "hour", "USA") for x in HOUR} == {(27, "hour")})
check("cents are kept", profile.read_pay("27.5", "hour") == (27.5, "hour")
      and profile.pay_setting((27.5, "hour")) == "27.5/hr"
      and profile.yearly("27.5/hr") == 57200)
check("a unit in the box beats the choice beside it",
      profile.read_pay("25/hr", "year", "USA") == (25, "hour")
      and profile.read_pay("60k/yr", "hour", "USA") == (60000, "year"))
check("blank and 0 mean no limit",
      [profile.read_pay(x) for x in ("", None, "0", "  ")] == [None] * 4)


def refused(raw, per="year", country="USA"):
    try:
        return f"accepted {profile.read_pay(raw, per, country)}"
    except profile.PayProblem as e:
        return str(e)


check("words are refused with an example", all(
    refused(x).startswith("Use a number, like 60000")
    for x in ("sixty", "abc", "-5", "60kk", "nan", "inf", "1e5", "negotiable", "k", "."
              )) and "27.50" in refused("lots", "hour"))
check("a range asks for one number", all("one number" in refused(x)
      for x in ("50-60k", "50k to 60k", "$50,000 - $60,000")))
check("broken commas are named", "commas" in refused("60,0000")
      and "commas" in refused("6,00,000"))
check("the wrong size is caught", "27k for thousands" in refused("27")
      and "Choose Per year" in refused("60000", "hour")
      and "Check the zeros" in refused("60000000"))
check("...but not where such numbers are normal",
      profile.read_pay("1200", "hour", "Japan") == (1200, "hour"))
check("the main word of a job title", [profile.main_word(x) for x in (
      "Line Cook", "Line Cooks", "Cook II (nights)", "Barista - Downtown", "Bakery Clerks",
      "Retail Associate", "Project Managers", "Lab Technician", "Director of Nursing", "RN", "")]
      == ["cook", "cook", "cook", "barista", "", "", "", "", "", "", ""])
check("a bridge list takes its full job titles and their main words",
      profile.title_words(["Line Cook", "Prep Cook", "Retail Associate"], ["Mechanic"])
      == ["line cook", "prep cook", "retail associate", "cook"])
check("...but no word the main list searches for",
      profile.title_words(["Forklift Mechanic"], ["Diesel Mechanics"]) == ["forklift mechanic"])
check("...and your own words instead, when you wrote some", [profile.title_words(
      ["Line Cook"], [], profile.own_words(x)) for x in ("kitchen, Chef", [], "auto", None)] == [
      ["line cook", "kitchen", "chef"], ["line cook"], ["line cook", "cook"], ["line cook", "cook"]])
check("a ZIP code is found in an address", [zips.code(x) for x in (
      "1 Main St, Philadelphia, PA 19103", "19103", "19103-1234", "12345 Main St, Erie, PA",
      "12345 Main St, Erie, PA 16501-0001, USA", "", "Apt 5, Erie")]
      == ["19103", "19103", "19103", "", "16501", "", ""])
check("the distance levels follow the miles you would go", profile.distance_bands(20) == [
      [5, 0.1], [10, 0.05], [15, 0.0], [20, -0.05]]
      and profile.distance_bands(100)[0] == [25, 0.1])
check("...and the percentages you set", profile.distance_bands(100, [40, 60, 80])[:3] == [
      [40, 0.1], [60, 0.05], [80, 0.0]] and profile.distance_bands(100, [40, 40, 100]) == [
      [40, 0.1], [100, 0.0]])
def steps(x):
    try:
        return profile.distance_steps(x)
    except ValueError as e:
        return str(e)[:9]
check("only percentages that make sense are taken", [steps(x) for x in (
      "40%, 60 ,80", "", [30, 50, 100], "40, 30, 80", "25, 50", "0, 5, 10", "a, b, c", "50, 75, 120")]
      == [[40, 60, 80], [25, 50, 75], [30, 50, 100], "each perc"] + ["use three"] * 4)
check("...also when that is hardly any", profile.distance_bands(2) == [
      [1, 0.1], [2, 0.0]])
check("...and are shown in words", profile.distance_rows(20)[0] == ("0 to 5 miles", "+0.10")
      and profile.distance_rows(20)[-1] == ("More than 20 miles", "Discarded"))
check("an address is taken apart for its two boxes", [zips.split(x) for x in (
      "1 Main St, Philadelphia, PA 19103-1234", "19103", "12345 Main St", "")]
      == [("1 Main St, Philadelphia, PA", "19103"), ("", "19103"), ("12345 Main St", ""),
          ("", "")])
check("an address is placed, a PO box ZIP by its neighbours, a made-up one never",
      zips.find("PA 19103") == (39.95, -75.17) and zips.find("PA 19101")[0] > 39.8
      and zips.find("XX 00000") is None and zips.find("no zip") is None)
check("only countries Indeed has a site for are listed", len(set(profile.COUNTRIES)) == 62
      and profile.country("Bulgaria") == "" and profile.country("vietnam") == "Vietnam")
check("every country has a currency", all(
      len(profile.currency(c)) == 3 for c in profile.COUNTRIES)
      and set(profile._CURRENCIES) <= set(profile.COUNTRIES)
      and [profile.currency(c) for c in ("UK", "Germany", "Canada", "India", "Narnia")]
      == ["GBP", "EUR", "CAD", "INR", ""])
check("your own currency may be typed", all(
      profile.read_pay(raw, "hour", c) == (n, per) for raw, c, n, per in (
          ("£27", "UK", 27, "hour"), ("27,50 €", "Germany", 27.5, "hour"),
          ("CAD 60,000/yr", "Canada", 60000, "year"), ("27 hrs", "USA", 27, "hour"),
          ("₹6,00,000 a year", "India", 600000, "year"), ("R250", "South Africa", 250, "hour"),
          ("6000 zł/yr", "Poland", 6000, "year"))))
check("another currency is pointed out", "Write it in GBP" in refused("€60k", country="UK")
      and "Write it in USD" in refused("£60,000"))
check("amounts are shown the local way",
      "£27 an hour, about £56,160" in profile.pay_words((27, "hour"), "UK")
      and "60,000 PLN a year" in profile.pay_words((60000, "year"), "Poland"))
check("without a choice, the size decides",
      [profile.read_pay(x, None) for x in ("27", "60000", "60k")]
      == [(27, "hour"), (60000, "year"), (60000, "year")])
check("the words under the box are right",
      "$27 an hour, about $56,160 a year" in profile.pay_words((27, "hour"))
      and "$60,000 a year" in profile.pay_words((60000, "year")))
m = copy.deepcopy(profile.INTERVIEW_ODDS)
check("the ready-made questions are complete",
      not profile.metrics_problem([m]) and
      not profile.metrics_problem(profile.BRIDGE_METRICS))
m["anchors"].pop("1.0")
check("a missing best example is explained", "best (1)" in profile.metrics_problem([m]))
check("a name automatch uses itself is refused",
      "pick another" in profile.name_problem("level"))
check("two with one name are refused", "rename one" in profile.metrics_problem(
    [profile.INTERVIEW_ODDS, profile.INTERVIEW_ODDS]))
shutil.rmtree(root, ignore_errors=True)
sample.done()
