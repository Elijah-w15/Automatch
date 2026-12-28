"""The terminal wizard and edit.py, typed through on a COPY of the app in a
temporary folder, with installs faked. Runs on this computer:

    python3 tests/test_host_terminal.py
"""
import contextlib
import io
import re
import shutil
import sys

import sample
from sample import check

APP = sample.copy_app()

import desktop_icon  # noqa: E402
import edit  # noqa: E402
import setup  # noqa: E402
from core import profile  # noqa: E402

assert setup.HERE == APP                       # never the real folder
ok = {"ok": True, "say": "running", "cmd": None, "admin": False, "link": "", "after": ""}
setup.system_checks = lambda: [{**ok, "key": "docker", "label": "Docker"},
                               {**ok, "key": "ollama", "label": "Ollama"}]
setup._ollama_models = lambda: ["nomic-embed-text:latest", "mistral-nemo:latest"]
setup._gpu_info = lambda: ("Test Card", 8192)
TYPOS = {"Mechanical Enginering": "Mechanical Engineering", "Mechanik": "Mechanic", "Lien Cook": "Line Cook", "FDES": "Data Engineer",
         "welder": "Welder"}
setup._fix_one = lambda model, text, rule, context: TYPOS.get(text, text)
(APP.parent / "resume.txt").write_text("John Doe\nSkills: engines")


def typed(fn, *answers) -> tuple:
    """Run fn with these answers typed in; (what it printed, exit code)."""
    left, out = list(answers), io.StringIO()

    def answer(prompt=""):
        out.write(prompt)
        if not left:
            raise EOFError(f"asked for more than was typed: {prompt!r}")
        out.write(left[0] + "\n")
        return left.pop(0)
    setup.input = edit.input = edit.edit_metrics.input = answer
    code = 0
    with contextlib.redirect_stdout(out):
        try:
            fn()
        except SystemExit as e:
            code = e.code
        except EOFError as e:
            code = str(e)
        except KeyboardInterrupt:
            code = "cancelled"
    if left:
        code = f"never asked for: {left}"
    if code:
        print(out.getvalue()[-1500:], file=sys.__stdout__)
    return out.getvalue(), code


text, code = typed(
    setup.main,
    "n",                                    # advanced?
    "", "y",                                # the recommended model, confirm
    "John", "y", "Mechanical Enginering", "y", "mechanical", "Civil Engineering", "Mechanik, Diesel Technician", "Narnia", "usa",
    "1 Main St", "1 Main St, Philadelphia, PA 19103", "Philadelphia, PA",
    "30 miles", "y", "40, 30", "40, 60, 80",
    "n", "n", "n", "y", "y", "n", "y", "n", "y",    # no place at all, then local + hybrid; types
    "", "", "3", "5 years", "2", "y", "", "lots", "$60k", "y",
    "y", "welding, forklift", "night shift", "amazon",  # startups, words up and down
    "n",                                    # Work at a Startup, asked with the startups
    "y", "y",                               # interview odds, one of my own
    "level", "Dirty hands", "Would I work with my hands?",
    "desk all day", "a", "b", "c", "d", "in the shop all day",
    "n", "lots", "20",                      # no more, how many to show
    "Will I be working nights?; Do I need a clearance?", "n",   # disqualifying, wild card
    str(APP.parent / "resume.txt"),         # before the bridge lists, as in the window
    "y",                                    # a bridge list
    "Kitchen", "Lien Cook, Prep Cook", "18/hr", "50", "12", "8", "n",
    "Would I work nights?", "n",            # disqualifying; my main questions too?
    "y", "y", "n", "n",                     # hire speed, pay, no own one, no more
    "y")                                    # the desktop icon
check(f"the whole wizard runs {code or ''}", code == 0)
d = profile.parse(setup.PROFILE.read_text())
check("the search is saved", d["name"] == "John" and d["country"] == "USA"
      and d["radius_miles"] == 30 and d["salary_min"] == 60000 and d["threshold"] == 0)
check("the distance boost shows its levels and is saved", d["distance_boost"] is True
      and "0 to 8 miles" in text and re.search(r"More than 30 miles +Discarded", text))
check("...with your own percentages, once they make sense", d["distance_steps"] == [40, 60, 80]
      and "use three whole numbers" in text and "0 to 12 miles" in text)
check("a blank job limit is saved as none", d["max_jobs"] is None)
check("the limit per company is saved", d["max_per_company"] == 3)
check("an address without its ZIP code is asked again",
      d["home"] == "1 Main St, Philadelphia, PA 19103" and "add the ZIP code" in text)
s, code = {}, 0
said, code = typed(lambda: s.update(setup.step_search()),
                   "", "n", "Chef", "UK", "London", "back", "London", "25",
                   *[""] * 6, "", "0", "40", "0",
                   "entry", "n", "n", "", "", "n", "n", "", "", "")
check("...and 0 means no limit", s.get("per_company") == "")
check("a job limit under 25 is asked again", s.get("cap") == 40 and "25 or more" in said)
check(f"outside the USA no address is asked, and back still works {code or ''}",
      code == 0 and "your address" not in said and s["home"] == "")
check("the experience level is saved", d["level"] == "level 2"
      and d["hide_far_levels"] is True and d["entry_only"] is False)
check("salary only is saved", d["salary_only"] is True)
check("where you want to work and the job types are saved", "say yes to at least one" in text
      and d["workplaces"] == ["local", "hybrid"] and d["job_types"] == ["full time", "contract"])
check("senior jobs are skipped unless you say no", d["skip_senior"] is True)
check("words that move a job down are saved", d["lower_words"] == ["night shift"])
check("a bridge list can have a shorter maximum distance", "can't go farther" in text
      and d["lanes"]["kitchen"]["max_miles"] == 12)
check("what you prefer is saved, spelled right", d["studied"] == "Mechanical Engineering"
      and d["prefer_my_field"] is True and d["prefer_startups"] is True
      and d["boost_words"] == ["welding", "forklift"])
check("the degrees to avoid are saved, never your own", "is what you studied" in text
      and d["avoid_degrees"] == ["Civil Engineering"])
check("typos are fixed by the local AI", d["search_terms"][0] == "Mechanic")
check("...in a bridge list too",
      d["lanes"]["kitchen"]["search_terms"] == ["Line Cook", "Prep Cook"])
check("the title words follow the job titles by themselves", "lien cook, prep cook, cook" in text
      and d["lanes"]["kitchen"]["tag_words"] == "auto")
old = setup.PROFILE.read_text()
_, code = typed(edit.edit_search, "John", "n", "Chef", "usa", "", "Philadelphia, PA", "25",
                "", "", "", "", "", "", "", "", "", "2", "n", "n", "60k", "n", "n", "", "", "")
new = profile.parse(setup.PROFILE.read_text())
check(f"edit.py changes them too {code or ''}", code == 0 and not new["studied"]
      and new["skip_senior"] is False and new["workplaces"] == ["local", "hybrid", "remote"]
      and new["lower_words"] == []
      and new["prefer_my_field"] is False and new["prefer_startups"] is False
      and new["boost_words"] == [] and new["avoid_degrees"] == [] and new["vectors"] == d["vectors"])
setup.PROFILE.write_text(old)
a = {"loc": "philadelphia", "terms": ["FDES", "welder", "Mechanik"], "excludes": [],
     "metrics": [profile.INTERVIEW_ODDS], "bridges": [
         {"terms": ["Mechanik"], "words": None, "metrics": []}]}
TYPOS["philadelphia"] = "Philadelphia, PA"
fixes = setup.find_typos(a, "mistral-nemo")
check("made-up and capitals-only corrections are ignored",
      fixes == {"philadelphia": "Philadelphia, PA", "Mechanik": "Mechanic"})
check("what was saved before is not questioned again",
      setup.find_typos(a, "mistral-nemo", setup.saved_texts(a)) == {})
b = setup.use_fixes(a, fixes)
check("a list that wasn't edited is left alone", b["terms"] == ["FDES", "welder", "Mechanic"]
      and b["bridges"] == a["bridges"] and a["terms"][2] == "Mechanik")
check("no AI, no check", setup.find_typos(a, "not-installed") is None)
check("a reserved name was refused", list(d["vectors"]) == ["interview_odds", "dirty_hands"])
check("the bridge list is saved", d["lanes"]["kitchen"]["salary_min"] == "18/hr"
      and list(d["lanes"]["kitchen"]["vectors"]) == ["hire_speed", "pay"]
      and d["lanes"]["kitchen"]["avoid"] == {"avoid_1": "Would I work nights?"})
check("the main list's disqualifying conditions are saved", d["avoid"] == {
    "avoid_1": "Will I be working nights?", "avoid_2": "Do I need a clearance?"})
check("each company size is shown with its boost", "1 to 50 employees" in text
      and "+0.10" in text)
_, code = typed(edit.edit_scoring, "", "", "Will I travel a lot?", "")
kept = profile.parse(setup.PROFILE.read_text())
check(f"edit.py changes them {code or ''}", code == 0
      and kept["avoid"] == {"avoid_1": "Will I travel a lot?"} and kept["vectors"] == d["vectors"])
_, code = typed(edit.edit_scoring, "", "", "off", "")
check(f"...and takes them out {code or ''}", code == 0
      and not profile.parse(setup.PROFILE.read_text()).get("avoid"))
setup.PROFILE.write_text(old)
check("how many jobs each list shows is saved", d["top_n"] == 20
      and d["lanes"]["kitchen"]["top_n"] == 8)
card, judge = setup._gpu_info, setup.judge_model()
setup._gpu_info = lambda: None
said, code = typed(lambda: setup.step_model([], True), "y", "", "y")
check(f"no graphics card: the terminal asks too, and picks the light model {code or ''}",
      code == 0 and "2 hours" in said and setup.judge_model() == "llama3.1:8b")
_, code = typed(lambda: setup.step_model([], True), "n")
check("...and no stops the setup", code == "cancelled")
setup._gpu_info = card
setup._set_judge(judge)
got = {}
_, code = typed(lambda: got.update(setup.collect_bridge(
    set(), "USA", [{**profile.INTERVIEW_ODDS}, {**profile.BRIDGE_METRICS[1], "weight": 2}],
    ["Mechanic"], True)), "Retail", "Cashier", "", "", "n", "", "y", "y", "n")
check(f"main questions can take the place of a bridge list's {code or ''}", code == 0
      and [(m["name"], m["weight"]) for m in got["metrics"]]
      == [("interview_odds", 1), ("pay", 2)])
check("...and it can have a resume per job", got["builder"] is True
      and got["top_n"] == profile.SHOW_BRIDGE)
got = {}
said, code = typed(lambda: got.update(setup.collect_bridge(set(), "USA", [], [], True)),
                   "Retail", "Cashier", "", "", "n", "", "n", "x" * 26, "Cash Handling",
                   "y", "y", "n")
check(f"...or one skill on its one resume, if it fits {code or ''}", code == 0
      and got["tag"] == "Cash Handling" and "25 characters" in said)
check("the model is saved", setup.judge_model() == "mistral-nemo")

main_part = setup.PROFILE.read_text().split(profile.LANES_MARKER)[0]
word, mine = setup.RESUME_TEMPLATE.with_suffix(".docx"), APP.parent / "mine.txt"
kept = {f: f.read_bytes() if f.exists() else None for f in (word, setup.RESUME_TEMPLATE, setup.RESUME)}
word.write_bytes(b"an older Word resume")
mine.write_text("skills: Excel, <tag>, SQL")
_, code = typed(edit._upload_tagged, str(mine))
check(f"a new text resume replaces an older Word one {code or ''}", not word.exists()
      and "Excel, <tag>, SQL" in setup.RESUME_TEMPLATE.read_text())
for f, was in kept.items():
    f.write_bytes(was) if was is not None else f.unlink(missing_ok=True)
_, code = typed(edit.main, "6",
                "a", "Retail", "Cashier", "", "", "", "n", "", "n", "n", "y", "n",
                "1", "2", "Line Cook, Fry Cook",
                "1", "3", "20/hr", "1", "5", "lots", "1", "5", "12", "1", "7", "Food Safety", "1", "6",
                "1", "1", "3", "hire_speed", "4", "2", "5",
                "2", "4", "y",
                "", "8")
check(f"edit.py adds, changes and removes lists {code or ''}", code == 0)
text = setup.PROFILE.read_text()
d = profile.parse(text)
check("the changes are saved", list(d["lanes"]) == ["kitchen"]
      and d["lanes"]["kitchen"]["search_terms"] == ["Line Cook", "Fry Cook"]
      and d["lanes"]["kitchen"]["tag_words"] == "auto"
      and d["lanes"]["kitchen"]["salary_min"] == "20/hr"
      and d["lanes"]["kitchen"]["top_n"] == 12 and d["lanes"]["kitchen"]["builder"]
      and d["lanes"]["kitchen"]["tag"] == "Food Safety"
      and d["lanes"]["kitchen"]["vectors"]["hire_speed"]["weight"] == 2)
check("the rest of the file is untouched", text.split(profile.LANES_MARKER)[0] == main_part)
from core import settings  # noqa: E402
real, plain = settings.config(), settings._parse_without_yaml(setup.CONFIG.read_text())
check("a computer without the yaml library reads the same config", all(
    str(real[a][b]).lower() == str(plain[a][b]).lower() for a, b in (
        ("scrape", "sites"), ("builtin", "enabled"), ("score", "cosine_weight"),
        ("score", "hide_shown"), ("score", "shown_memory_days"),
        ("score", "max_keyword_candidates"), ("bot", "reply_timeout_seconds"))))
kept, note = setup.CONFIG.read_text(), setup.read_config()["note_text"]
said, code = typed(edit.main, "7", "google", "linkedin, builtin", "1.5", "x", "1", "20", "",
                   "30", "y", "", "n", "y", "0.2", "far", *[""] * 14, "8")
check(f"edit.py changes the config {code or ''}", code == 0 and "only these" in said
      and setup.read_config() == {"sites": ["linkedin", "builtin"], "match": "1.5",
                                  "days": 1, "wait": 20, "skills": 3,
                                  "limit": 30, "postdocs": True, "note": True,
                                  "note_company": False, "note_text": note,
                                  "boosts": {**profile.BOOSTS, "target_level": 0.2}})
changed = [(a, b) for a, b in zip(kept.splitlines(), setup.CONFIG.read_text().splitlines())
           if a != b]
check("...only those lines, their comments kept", len(changed) == 8 and all(
    a.partition("#")[2] == b.partition("#")[2] for a, b in changed))
setup.write_config({"days": 0, "sites": ["builtin"]})
check("0 days hides nothing, and one site alone is fine", "hide_shown: false" in
      setup.CONFIG.read_text() and "sites: []" in setup.CONFIG.read_text()
      and setup.read_config()["days"] == 0 and setup.read_config()["sites"] == ["builtin"])
setup.CONFIG.write_text("score:\n  top_n: 5\n")
setup.write_config({"boosts": {**profile.BOOSTS, "boost_word": 0.2}, "skills": 4})
check("a setting an older config.yaml doesn't have is added", setup.CONFIG.read_text() ==
      "score:\n  max_keyword_candidates: 4\n  top_n: 5\n\nboosts:\n  boost_word: 0.2\n"
      and setup.read_config()["boosts"]["boost_word"] == 0.2)
setup.CONFIG.write_text(kept)
_, code = typed(edit.main, "1", "3", "Dirty hands", "3", "dirty_hands", "2",
                "Hands on?", "5", "8")
d = profile.parse(setup.PROFILE.read_text())
check(f"edit.py changes a main question {code or ''}",
      code == 0 and d["vectors"]["dirty_hands"]["question"] == "Hands on?"
      and list(d["lanes"]) == ["kitchen"])
check("the icon asked for is on the desktop", desktop_icon.there())
said, code = typed(setup.main, "n", "", "y", "n", "n", "n")
check("...and gone after a no", not desktop_icon.places()[0].exists())
check("the terminal setup ends with the support link", setup.DONATE in said)
check(f"running setup again can keep everything {code or ''}",
      code == 0 and profile.parse(setup.PROFILE.read_text()) == d)
shutil.rmtree(APP.parent, ignore_errors=True)
sample.done()
