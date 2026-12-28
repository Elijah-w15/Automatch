"""The setup window, filled in and clicked through from start to finish on a COPY
of the app in a temporary folder, with the installs and Discord faked. Needs a
screen; to keep it off yours, run it on a virtual one:

    xvfb-run -a python3 tests/test_host_window.py

SHOTS=<folder> also saves a picture of every page (needs imagemagick).
"""
import json
import os
import shutil
import subprocess
import sys
import threading
import time

import sample
from sample import check

if not os.environ.get("XAUTHORITY", "").startswith("/tmp/xvfb-run") \
        and not os.environ.get("AUTOMATCH_TEST_WINDOW"):
    print("  skipped: run it with xvfb-run -a (see the top of this file)")
    sys.exit(0)

APP = sample.copy_app()

import tkinter as tk  # noqa: E402
import desktop_icon  # noqa: E402
import get_cookies  # noqa: E402
import setup  # noqa: E402
import setup_window as sw  # noqa: E402
from core import profile  # noqa: E402

assert setup.HERE == APP                       # never the real folder
state = {"docker": False, "models": []}
setup.system_checks = lambda: [
    {"key": "docker", "label": "Docker", "ok": state["docker"], "admin": True,
     "say": "running" if state["docker"] else "not installed", "link": "https://x",
     "cmd": "apt-get install -y docker.io", "after": ""},
    {"key": "ollama", "label": "Ollama", "ok": True, "say": "running", "cmd": None,
     "admin": False, "link": "", "after": ""}]
setup._ollama_models = lambda: list(state["models"])
hold = threading.Event()
FIXED = {"Diesel Technicain": "Diesel Technician", "amazn": "Amazon",
         "Mechanic": "Marketing Lead"}          # the last one is made up: ignored


def fix_one(model, text, rule, context):
    hold.wait(20)
    return FIXED.get(text, text)


setup._fix_one = fix_one
setup._gpu_info = lambda: ("Test Card", 12288)
discord = {"intent": False, "servers": [], "hello": "no server (step 7)"}
setup.bot_check = lambda t: ({"name": "JobBot", "id": "42", "intent": discord["intent"],
                              "invite": "https://discord.example/invite",
                              "servers": discord["servers"]}, "") if t == "good" \
    else ({}, "Discord can't be reached. Is this computer online?") if t == "offline" \
    else ({}, "Discord doesn't accept this token. Copy it again (step 3).")
setup.hello = lambda *a: discord["hello"]


def pull(model):
    for i in range(1, 4):
        yield "downloading", i * 100, 300
    state["models"].append(model)


setup.pull_progress = pull
asked = []
sw.messagebox.askyesno = lambda *a, **k: asked.append(a) or True
sw.messagebox.showerror = lambda *a, **k: asked.append(a)
sw.messagebox.showinfo = lambda *a, **k: asked.append(a)


def fake_run(cmd, admin):
    state["docker"] = True
    return ""


sw.run_command = fake_run
sw.system_picker = lambda: []
errors = []
tk.Tk.report_callback_exception = lambda self, *e: errors.append(repr(e[1]))


def settle(w, secs=0.35):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        w.root.update()
        time.sleep(0.01)


def shot(w, name):
    if os.environ.get("SHOTS"):
        settle(w, 0.2)
        subprocess.run(["import", "-window", "root",
                        f"{os.environ['SHOTS']}/{name}.png"])


def put(t, value):
    t.delete("1.0", "end")
    t.insert("1.0", value)


def start(bot_on=False):
    w = sw.Wizard(tk.Tk(), bot_on)
    settle(w)
    return w


def on(w, kind):
    return isinstance(w.pages[w.at], kind)


# ---- a computer without a graphics card
card, setup._gpu_info = setup._gpu_info, lambda: None
w = start()
w.jump(w.PAGES.index(sw.Installs))
settle(w)
p = w.pages[w.at]
check("no graphics card: it says how slow that is and asks", "2 hours" in p.slow["text"]
      and p.ask.winfo_ismapped())
check("...and suggests the lightest model, with its job limit",
      w.judge == sw.JUDGE_TIERS[0][0] and p.cap.get() == "150")
shot(w, "0-nocard")
p.ask.winfo_children()[0].invoke()
settle(w)
check("yes goes on, with a tip for short runs", "Max Jobs Scraped" in p.slow["text"]
      and not p.ask.winfo_ismapped())
w.jump(0)
w.jump(w.PAGES.index(sw.Installs))
settle(w)
check("...and is not asked twice", not w.pages[w.at].ask.winfo_ismapped())
w.end()
sw.DRAFT.unlink(missing_ok=True)
setup._gpu_info = card

# ---- a first setup, advanced, with two bridge lists
w = start()
check("a ticked box shows a filled dot, not an x", "Radiobutton.indicator" in str(
    sw.ttk.Style(w.root).layout("TCheckbutton")))
shot(w, "1-start")
p = w.pages[w.at]
p.name.var.set("John")
p.kind.set(True)
p.pick()
w.forward()
settle(w)
check("the install page says what is missing", any("Docker" in x for x in w.unready()))
p = w.pages[w.at]
check("a 12GB card gets its own job limit", p.cap.get() == "800")
p.cap.var.set("lots")
w.forward()
check("a job limit that is no number is stopped", on(w, sw.Installs)
      and "leave it blank for no limit" in w.problem["text"])
back = lambda: w.back_btn.invoke()                                      # noqa: E731
for typed_jobs, how in (("0", w.forward), ("24", back), ("-5", lambda: w.jump(0))):
    p.cap.var.set(typed_jobs)
    how()
    check(f"{typed_jobs} jobs goes nowhere and becomes 25", on(w, sw.Installs)
          and p.cap.get() == "25" and "under 25" in w.problem["text"])
p.cap.var.set("lots")
back()
check("Back waits for a real number too", on(w, sw.Installs))
p.cap.var.set("25")
check("25 is fine", p.leave() == "" and w.a["cap"] == 25 and not p.cap.ghost.winfo_manager())
p.cap.var.set("1,500")
check("a job limit is kept", p.leave() == "" and w.a["cap"] == 1500)
p.age.var.set("soon")
check("so is only a number of hours", "how old" in p.leave() and w.a["age"] == 24)
p.age.var.set("24")
check("two jobs per company, until you say otherwise", w.a["per_company"] == 2)
p.same.var.set("many")
check("...which takes only a number", "per company" in p.leave())
p.same.var.set("")
check("...or nothing", p.leave() == "" and w.a["per_company"] == ""
      and p.same.ghost.winfo_manager() == "pack")
p.same.var.set("3")
check("...and is kept", p.leave() == "" and w.a["per_company"] == 3)
check("the hours sit inside their sentence", abs(
    p.age.box.winfo_rooty() - p.age.box.master.winfo_children()[0].winfo_rooty()) < 12)
p.cap.var.set("")
check("blank means no job limit, and the box says so", p.leave() == ""
      and w.a["cap"] == "" and p.cap.ghost["text"] == "(no limit)"
      and p.cap.ghost.winfo_manager() == "pack" and p.cap.get() == "")
shot(w, "2-programs")
p = w.pages[w.at]
p.fix(w.checks[0], sw.ttk.Button(w.root))
p.download()
settle(w, 0.8)
check("installing and downloading clears the list", w.unready() == [])
check("the model that fits this card is picked", w.judge == "qwen2.5:14b")
w.forward()
settle(w)
w.forward()
check("an empty search is stopped with a reason",
      on(w, sw.Search) and "job title" in w.problem["text"])
p = w.pages[w.at]
p.terms.var.set("Mechanic, Diesel Technicain")
c = p.college
check("a degree is a no until you say yes", not c.went.get() and not c.area.winfo_ismapped()
      and c.read() == {"studied": "", "prefer_my_field": False, "avoid_degrees": []})
c.went.set(True)
c.show()
settle(w)
check("yes asks for your major", c.field.box.winfo_ismapped() and not c.prefer.get())
check("...and that can't be left empty", "your major" in p.leave())
c.field.var.set("BA")
check("...or be only the level of a degree", "your major" in p.leave())
c.field.var.set("Mechanical Engineering")
check("it shows what it looks for in a posting", "mechanical, mechatronics" in c.words["text"])
c.avoid.var.set("mechanical")
check("your own degree can't be one to avoid", "what you studied" in p.leave())
c.avoid.var.set("Civil Engineering")
check("it shows what it looks for to avoid", "civil, structural" in c.away["text"])
c.prefer.set(True)
check("startups are not preferred until you tick it", not p.startups.get())
p.startups.set(True)
p.boost.var.set("welding, claude code")
p.excludes.var.set("amazn")
p.loc.var.set("Philadelphia, PA")
pay = p.salary
pay.var.set("6")
check("nothing is called wrong while you type", "Blank" in pay.said["text"])
pay.look(done=True)
check("...but it is once you are done", "too low" in pay.said["text"])
pay.var.set("lots")
w.forward()
check("pay that is no number is stopped", "Use a number" in w.problem["text"])
pay.only.set(True)
pay.var.set("60k")
check("a year's pay is read back", "$60,000 a year" in pay.said["text"]
      and pay.salary_only())
pay.var.set("25/hr")
check("a typed unit moves the choice", pay.per.get() == "hour"
      and "$25 an hour, about $52,000" in pay.said["text"])
check("salary only is off for hourly pay", not pay.salary_only()
      and pay.toggle.instate(["disabled"]))
pay.per.set("year")
pay.switch()
check("clicking the other choice drops the typed unit", pay.var.get() == "25"
      and "too low" in pay.said["text"])
pay.var.set("sixty")
pay.switch()
check("...but leaves other text alone", pay.var.get() == "sixty")
pay.var.set("25")
pay.per.set("hour")
pay.switch()
p.country.var.set("Atlantis")
w.forward()
check("an unknown country is stopped", "country" in w.problem["text"])
p.country.var.set("UK")
check("no address, ZIP code or distance boost outside the USA",
      p.home.frame.winfo_manager() == "" and p.near_me.winfo_manager() == ""
      and p.zip.frame.winfo_manager() == "" and p.loc.title["text"] == "City")
check("the currency follows the country", pay.unit["text"] == "GBP £"
      and "£25 an hour" in pay.said["text"])
p.country.var.set("united states")
settle(w)
tops = [x.frame.winfo_rooty() for x in (p.terms, p.country, p.home, p.loc, p.radius)]
check("in the USA: job titles, country, address, city and state, then the miles",
      p.home.frame.winfo_manager() == "pack" and tops == sorted(set(tops)))
first = w.pages[w.PAGES.index(sw.Installs)]
def fits(box, var, *typed):
    """Does all of it show, cursor at the end included?"""
    was, ok = var.get(), []
    for x in typed:
        var.set(x)
        box.icursor("end")
        box.xview("end")
        w.root.update()
        ok.append(box.xview() == (0.0, 1.0))
    var.set(was)
    return all(ok)
check("each number box fits the number you'd type", fits(first.cap.box, first.cap.var, "8000")
      and fits(first.age.box, first.age.var, "168") and fits(p.radius.box, p.radius.var, "100")
      and fits(p.zip.box, p.zip.var, "19103")
      and fits(p.salary.box, p.salary.var, "100,000", "60000.00"))
check("...and is no bigger than that", not fits(first.cap.box, first.cap.var, "80000")
      and not fits(first.age.box, first.age.var, "2400")
      and not fits(p.radius.box, p.radius.var, "2500"))
unit = p.radius.box.master.winfo_children()[-1]
check("the miles stand beside their box, under the title", unit["text"] == "miles"
      and unit.winfo_rootx() > p.radius.box.winfo_rootx() + p.radius.box.winfo_width()
      and p.radius.title.winfo_rooty() < p.radius.box.winfo_rooty())
check("...with the ZIP code beside the state", p.loc.title["text"] == "City and State"
      and p.zip.frame.winfo_rooty() == p.loc.frame.winfo_rooty()
      and p.zip.frame.winfo_rootx() > p.loc.box.winfo_rootx() + p.loc.box.winfo_width())
for turn in ("<Button-5>", "<Button-4>", "<MouseWheel>"):
    p.country.box.event_generate(turn, x=5, y=5)
settle(w)
check("the country is picked from the list Indeed knows, not typed",
      str(p.country.box["state"]) == "readonly"
      and tuple(p.country.box["values"]) == profile.COUNTRIES)
canvas, tcl = w.views[w.at].canvas, w.root.tk
canvas.yview_moveto(0.2)
tcl.call("ttk::combobox::Post", p.country.box)
settle(w)
rows = tcl.call("ttk::combobox::PopdownWindow", p.country.box) + ".f.l"
was, top = canvas.yview(), tcl.call(rows, "yview")
for _ in range(3):
    tcl.call("event", "generate", rows, "<Button-5>")
settle(w)
check("scrolling an open list moves the list, not the page",
      canvas.yview() == was and tcl.call(rows, "yview") != top)
tcl.call("ttk::combobox::Unpost", p.country.box)
settle(w)
canvas.event_generate("<Button-5>")
settle(w)
check("...and the page scrolls again once it is closed", canvas.yview() != was)
canvas.yview_moveto(0)
check("scrolling over a dropdown leaves its choice alone",
      p.country.get() == "united states")
check("...and back", pay.unit["text"] == "USD $" and "$25 an hour" in pay.said["text"])
w.forward()
check("the experience level has to be picked", "targeting" in w.problem["text"])
p.level.pick("level 3")
check("each level shows what it does to a score",
      [p.level.moves[j]["text"] for j in ("level 3", "level 4", "entry")]
      == ["+0.10", "+0.05", "-0.05"])
p.level.fresh.set(True)
check("entry only goes with entry", not p.level.entry_only()
      and p.level.grad.instate(["disabled"]))
p.level.pick("entry")
settle(w)
check("...and can be picked there", p.level.entry_only()
      and p.level.grad.instate(["!disabled"]))
check("then it asks about internships, off by default", p.level.more.winfo_ismapped()
      and not p.level.with_interns())
p.level.interns.set(True)
p.level.fresh.set(False)
p.level.show()
check("...only then", not p.level.with_interns() and not p.level.more.winfo_manager())
p.level.fresh.set(True)
p.level.show()
p.home.var.set("1 Main St")
w.forward()
check("an address needs its ZIP code", "ZIP code" in w.problem["text"])
p.zip.var.set("191")
check("half a ZIP code is stopped", "5 numbers" in p.leave())
p.zip.var.set("")
p.home.var.set("1 Main St, Philadelphia, PA 19103")
check("a ZIP code typed with the address counts", p.leave() == ""
      and w.a["home"] == "1 Main St, Philadelphia, PA 19103")
p.home.var.set("")
p.zip.var.set("19103")
check("a ZIP code alone is enough", p.leave() == "" and w.a["home"] == "19103")
p.home.var.set("1 Main St")
check("both are saved as one address", p.leave() == "" and w.a["home"] == "1 Main St 19103")
p.country.var.set("UK")
check("an address typed before switching country is not saved",
      p.leave() == "" and w.a["home"] == "")
p.country.var.set("USA")
check("...and is still there when switching back",
      p.leave() == "" and w.a["home"].endswith("19103"))
check("the distance boost is off, and shows nothing, until you tick it",
      w.a["distance_boost"] is False and not p.bands.winfo_manager())
p.boosted.set(True)
p.show_distance()
miles = lambda: [x["text"] for x in p.miles]
check("ticked, it shows what each distance does", miles() == [
    "0 to 6 miles", "6 to 13 miles", "13 to 19 miles", "19 to 25 miles", "More than 25 miles"]
    and p.bands.winfo_children()[0].winfo_children()[-1]["text"] == "Discarded")
w.root.update()
row = p.bands.winfo_children()[0].grid_slaves(row=1)
check("the boost stands under the maximum, and its table goes distance, percent, score",
      p.near_me.winfo_rooty() > p.radius.frame.winfo_rooty()
      and p.salary.box.winfo_rooty() > p.near_me.winfo_rooty()
      and [x.winfo_class() for x in sorted(row, key=lambda x: x.winfo_rootx())]
      == ["TLabel", "TEntry", "TLabel", "TLabel"])
p.radius.var.set("100")
check("...and follows the miles", miles()[0] == "0 to 25 miles")
check("left alone, the usual percentages are saved", p.leave() == ""
      and w.a["distance_boost"] is True and w.a["distance_steps"] == [25, 50, 75])
p.steps[0].set("40")
p.steps[1].set("40")
check("...and the percentages you type", miles()[:3] == ["0 to 40 miles", "none", "40 to 75 miles"])
p.steps[1].set("30")
check("...unless they go down", "as big as the one before" in p.leave() and miles()[0] == "")
p.steps[1].set("60")
check("your own are saved", p.leave() == "" and w.a["distance_steps"] == [40, 60, 75])
shot(w, "3-distance")
p.radius.var.set("25")
p.leave()
p.home.var.set("")
p.zip.var.set("")
check("the boost needs a ZIP code", "needs your ZIP code" in p.leave())
p.boosted.set(False)
p.show_distance()
check("every workplace and job type is ticked at first, which is no filter",
      w.a["places"] == [] and w.a["job_types"] == [] and not p.places.none())
for v in p.places.vars.values():
    v.set(False)
check("no place at all says why you can't go on", "at least one place" in p.leave())
p.places.vars["local"].set(True)
p.places.vars["hybrid"].set(True)
p.types.vars["part time"].set(False)
check("where you want to work is saved", p.leave() == "" and w.a["places"] == ["local", "hybrid"]
      and w.a["job_types"] == ["full time", "contract"])
p.lower.var.set("night shift, Welding")
check("a word can't both boost and lower a score", "can't both" in p.leave())
p.lower.var.set("night shift")
check("words that lower a score are saved", p.leave() == ""
      and w.a["lower_words"] == ["night shift"])
was, seen = p.level.get(), []
p.level.fresh.set(False)
for level in ("entry", "level 2", "level 3"):
    p.level.pick(level)
    settle(w, 0.1)
    seen.append(p.level.junior.winfo_ismapped())
check("skipping senior jobs is offered below level 3, ticked", seen == [1, 1, 0]
      and p.level.senior.get())
p.level.fresh.set(True)
p.level.pick("entry")
settle(w, 0.1)
check("...and not to a fresh grad, who has them skipped already",
      not p.level.junior.winfo_ismapped())
p.level.pick(was)
shot(w, "3-search")
w.forward()
settle(w)
check("on to the questions", on(w, sw.Rubric))
p = w.pages[w.at]


def offered(table):
    end = table.menu.index("end")
    return [] if end is None else [
        table.menu.entrycget(i, "label").split(":")[0] for i in range(end + 1)]


count = len(offered(p.table))
check("a question already in the table is not offered", count == len(
    profile.EXAMPLE_METRICS) - 1 and "interview odds" not in offered(p.table))
p.table.menu.invoke(offered(p.table).index("stability"))
check("one that was added is not offered again", len(offered(p.table)) == count - 1
      and "stability" not in offered(p.table))
p.avoid.var.set("Will I be working nights?")
p.leave()
check("the main list can have disqualifying conditions",
      w.a["avoid"] == "Will I be working nights?")
check("the wild card is off until you tick it", not p.wild_on.get()
      and p.wildcard() == "" and not p.wild.frame.winfo_ismapped())
p.wild_on.set(True)
p.tick_wild()
settle(w)
box = p.wild.box
check("...in view, without scrolling", box.winfo_rooty() + box.winfo_height()
      <= w.views[w.at].winfo_rooty() + w.views[w.at].winfo_height())
check("ticked, it asks what to look for and suggests something",
      p.wild.frame.winfo_ismapped() and p.wildcard() == setup.WILD_CARD)
p.wild.var.set("")
check("...and that can't be left empty", "wild card" in p.leave())
p.wild.var.set("a long shot")
p.leave()
check("...what you write is kept", w.a["wildcard"] == "a long shot")
p.wild_on.set(False)
p.show_wild()
p.leave()
check("unticked, there is none", w.a["wildcard"] == "" and not p.wild.frame.winfo_ismapped())
p.table.rows[-1]["weight"].set("2")
p.table.offer()
check("...also when only its weight was changed", "stability" not in offered(p.table))
p.table.rows[-1]["name"].set("Safe job")
check("a renamed one can be picked again", "stability" in offered(p.table))
p.table.rows[-1]["name"].set("stability")
check("...until it has its own name back", "stability" not in offered(p.table))
put(p.table.rows[-1]["cells"][0], "gig work")
p.table.offer()
check("...also after a step was edited", "stability" not in offered(p.table))
while offered(p.table):
    p.table.menu.invoke(0)
check("with all of them added the button is off", p.table.ready.instate(["disabled"])
      and len(p.table.rows) == len(profile.EXAMPLE_METRICS))
check("downtime is there for people who like it and for people who hate it",
      {"downtime_good", "downtime_bad"} <= {m["name"] for m in p.table.read()})
for r in p.table.rows[1:]:
    p.table.remove(r)
check("a removed one is offered again", len(offered(p.table)) == count
      and p.table.ready.instate(["!disabled"]))
p.table.add()
row = p.table.rows[-1]
check("a new question has weight 1", row["weight"].get() == "1")
weight = next(c for part in row["parts"] for foot in part.winfo_children()
              for c in foot.winfo_children() if isinstance(c, sw.ttk.Combobox))
row["weight"].set("")
weight.event_generate("<FocusOut>")
settle(w)
check("an emptied weight goes back to 1", weight.get() == "1")
row["name"].set("Dirty hands")
put(row["question"], "Would I work with my hands?")
w.forward()
check("a question without examples is stopped",
      on(w, sw.Rubric) and "dirty hands" in w.problem["text"])
tall = int(p.table.rows[0]["cells"][1]["height"])
settle(w)
check(f"a row grows until its longest example fits ({tall} lines)",
      tall >= sw.lines_in(p.table.rows[0]["cells"][1]) > 6)
put(row["cells"][0], "desk all day: # paperwork")
put(row["cells"][5], 'in the shop "all" day')
row["weight"].set("2")
shot(w, "4-questions")
w.forward()
settle(w)
check("the resume comes before the bridge lists", on(w, sw.Resume))
p = w.pages[w.at]
plain, tagged = APP.parent / "plain.txt", APP.parent / "tagged.txt"
plain.write_text("John Doe\nSkills: engines")
tagged.write_text(sample.RESUME)
sw.filedialog.askopenfilename = lambda **k: str(plain)
check("no resume: it says to choose one", p.leave() == "Choose your resume first.")
p.choose()
check("a resume without <tag> is explained", "<tag>" in p.said["text"])
w.forward()
check("...and you can't go on without it, with the reason in red", on(w, sw.Resume)
      and "has no <tag>" in w.problem["text"] and not setup.RESUME_TEMPLATE.exists())
check("a picture shows where <tag> goes", p.image and p.image.width() > 500
      and p.picture.winfo_manager() == "pack")
w.advanced = False
p.shown()
said = w.views[w.at].title["text"], p.help["text"]
check("without the bot, the page says you apply with your own resume",
      said[0] == "Upload Your Resume" and "you apply with your own" in said[1])
check("...only when the bot builds resumes", p.picture.winfo_manager() == "")
w.advanced = True
p.shown()
check("...and with it, that the bot asks about skills",
      "Custom Skills Per Job" in w.views[w.at].title["text"] and "asks in Discord" in p.help["text"])
shot(w, "5-resume")
sw.filedialog.askopenfilename = lambda **k: str(tagged)
p.choose()
sw.filedialog.askopenfilename = lambda **k: str(plain)
p.choose()
check("a refused new resume leaves the earlier one in use, and says so", p.leave() == ""
      and "earlier resume is still" in p.said["text"]
      and "<tag>" in setup.RESUME_TEMPLATE.read_text())
check("the page says where the saved resume is", str(p.saved_at()) in p.place["text"]
      and p.saved_at() == setup.RESUME_TEMPLATE)
word = setup.RESUME_TEMPLATE.with_suffix(".docx")
word.write_bytes(b"x")
p.tell()
check("...your Word file when it was one", str(word) in p.place["text"])
word.unlink()
w.advanced = False
p.tell()
check("...also without the bot", str(setup.RESUME) in p.place["text"])
w.advanced = True
p.tell()
w.forward()
settle(w)
p = w.pages[w.at]
shot(w, "6-bridge-question")
p.on.set(True)
p.show()
settle(w)
form = p.forms[0]
check("a bridge list starts with hire speed and pay",
      [m["name"] for m in form.table.read()] == ["hire_speed", "pay"])
form.name.var.set("Kitchen")
form.terms.var.set("Line Cook, Prep Cook")
check("it shows which titles go in the list",
      form.words["text"].endswith("title has: line cook, prep cook, cook"))
form.salary.var.set("18/hr")
shot(w, "6-bridge")
p.add()
w.forward()
check("an unfinished second list is stopped", on(w, sw.Bridges)
      and "New list" in w.problem["text"])
p.forms[1].name.var.set("lab tech")
p.forms[1].terms.var.set("Lab Technician")
p.forms[1].match.set(True)
# one click: the main list's questions instead of these
two = p.forms[1].table
before = len(asked)
two.copy.invoke()
check("main questions take the place of a bridge list's own", [
    (m["name"], str(m["weight"])) for m in two.read()] == [
    ("interview_odds", "1"), ("dirty_hands", "2")]
    and two.read()[1]["anchors"] == w.a["metrics"][1]["anchors"])
check("...without asking, as nothing of yours was lost", len(asked) == before)
check("...once", two.copy.instate(["disabled"]))
two.rows[1]["name"].set("wet hands")
check("...and again after a change here", two.copy.instate(["!disabled"]))
yes, sw.messagebox.askyesno = sw.messagebox.askyesno, lambda *a, **k: asked.append(a)
two.copy.invoke()
check("it asks before it removes something you wrote, and no keeps it",
      len(asked) == before + 1 and two.read()[1]["name"] == "wet_hands")
sw.messagebox.askyesno = yes
two.copy.invoke()
check("...yes replaces it", [m["name"] for m in two.read()] == ["interview_odds", "dirty_hands"])
check("no custom resumes for bridge jobs unless asked", not p.forms[1].builder.get()
      and p.forms[1].custom.winfo_manager() == "pack")
check("one skill can go on a bridge list's one resume",
      p.forms[1].tag.frame.winfo_manager() == "pack")
form.tag.var.set("x" * 26)
p.forms[1].builder.set(True)
p.forms[1].look()
check("...not when each job gets its own", p.forms[1].tag.frame.winfo_manager() == "")
w.forward()
check("...and it has to fit on the skills line", "25 characters" in w.problem["text"])
form.tag.var.set("Food Safety")
p.forms[1].count.var.set("some")
w.forward()
check("how many to show has to be a number", "how many jobs" in w.problem["text"])
p.forms[1].count.var.set("3")
form.miles.var.set("500")
w.forward()
check("a bridge list can't go farther than the main list", "can't go farther" in w.problem["text"])
form.miles.var.set("12")
w.forward()
settle(w)
p = w.pages[w.at]
check("no page of its own for one job site", on(w, sw.Discord))
shot(w, "8-discord")
opened = []
sw.webbrowser.open = opened.append
w.forward()
check("a missing token names its step", "step 5" in w.problem["text"]
      and p.invite.instate(["disabled"]))
p.token.var.set("bad")
p.check()
settle(w)
check("a wrong token is explained", "accept" in p.said["text"]
      and p.invite.instate(["disabled"]))
p.uid.var.set("123456789")
w.forward()
check("a wrong token keeps you on the page", on(w, sw.Discord)
      and "doesn't accept" in w.problem["text"])
p.token.var.set("bad too")
w.forward()
check("...and one that isn't checked yet is checked first", on(w, sw.Discord)
      and "Checking the token" in w.problem["text"])
settle(w)
check("......and then says what is wrong", on(w, sw.Discord)
      and "doesn't accept" in p.said["text"] and "doesn't accept" in w.problem["text"])
p.token.var.set("offline")
p.check()
settle(w)
check("...but no internet is no reason to stay", "can't be reached" in p.said["text"]
      and p.leave() == "")
p.uid.var.set("")
p.token.var.set("good")
p.check()
settle(w)
check("the bot token is checked", "JobBot" in p.said["text"]
      and p.invite.instate(["!disabled"]) and not w.problem["text"])
w.views[w.at].canvas.yview_moveto(.36)
shot(w, "8-discord-middle")
check("a setting left off is shown at its step", "still off" in p.marks["intent"]["text"])
check("the review is step 10, and off until you tick it", not p.grade.get()
      and "10.  Review" in p.marks["review"].master.winfo_children()[0]["text"])
p.uid.var.set("42")
p.ping()
settle(w)
check("the bot's own ID is noticed", "step 8" in p.pinged["text"])
p.uid.var.set("123456789")
w.forward()
check("the setup can't go on with that setting off", on(w, sw.Discord)
      and "step 4" in w.problem["text"])
discord["intent"] = True
settle(w, 4.6)
check("once it is on, the page notices by itself", p.marks["intent"]["text"] == "✓ on")
w.forward()
check("...nor without a server", on(w, sw.Discord) and "step 7" in w.problem["text"])
p.ping()
settle(w)
check("a message that didn't arrive says why", "step 7" in p.pinged["text"])
discord.update(servers=["Jobs"], hello="")
p.add_bot()
settle(w, 4.6)
check("the invite opens, and the page sees the bot arrive",
      opened == ["https://discord.example/invite"] and "Jobs" in p.marks["invite"]["text"])
p.ping()
settle(w)
check("the test message is sent", p.pinged["text"].startswith("✓")
      and p.marks["intent"]["text"] == "✓ on")
w.views[w.at].canvas.yview_moveto(1)
shot(w, "8-discord-end")



# ---- closed half way
def closing(w, press):
    """Close the window and press yes, no, or close the question itself."""
    shown = []

    def act():
        box = w.asking
        shown.append((box.title(), box.yes["text"], box.no["text"]))
        shot(w, "9-close")
        {"yes": box.yes.invoke, "no": box.no.invoke, "x": box.destroy}[press]()
    w.root.after(400, act)
    w.close()
    return shown


typed_token = p.token.get()
check("closing asks to save", closing(w, "x") == [("Close setup?", "Yes", "No")])
settle(w)
check("closing the question goes back to the setup", on(w, sw.Discord)
      and p.token.get() == typed_token and w.asking is None)
closing(w, "yes")
draft = json.loads((APP / "config" / "setup_draft.json").read_text())
check("closing keeps the answers, without the bot token",
      draft["answers"]["terms"][0] == "Mechanic" and "good" not in json.dumps(draft))
check("nothing is saved for real yet", not (APP / "config" / "profile.yaml").exists())
w = start()
check("it opens on the page it was closed on", on(w, sw.Discord))
draft_file = APP / "config" / "setup_draft.json"
was = draft_file.read_bytes()
w.jump(w.PAGES.index(sw.Search))
settle(w)
q = w.pages[w.at]
q.terms.var.set("Welder")
q.radius.var.set("55")
q.salary.var.set("lots")
closing(w, "no")
check("No keeps nothing from this time", draft_file.read_bytes() == was)
w = start()
w.close()
check("closing right after opening asks nothing", draft_file.read_bytes() == was)
w = start()
w.jump(w.PAGES.index(sw.Rubric))
settle(w)
q = w.pages[w.at]
q.table.add()
q.table.rows[-1]["name"].set("Half done")
closing(w, "yes")
kept = json.loads(draft_file.read_text())
check("Yes keeps a half done page too", kept["page"] == w.PAGES.index(sw.Rubric)
      and kept["answers"]["metrics"][-1]["name"] == "half_done"
      and kept["answers"]["terms"][0] == "Mechanic")
w = start()
settle(w)
q = w.pages[w.at]
check("...and shows it again", on(w, sw.Rubric)
      and q.table.rows[-1]["name"].get() == "half done")
w.forward()
check("...and still has to be finished", on(w, sw.Rubric)
      and "half done" in w.problem["text"])
w.end()
kept["answers"].update(threshold=0.6, metrics=kept["answers"]["metrics"][:-1])
draft_file.write_text(json.dumps(kept))
w = start()
w.forward()
check("a lowest score set by hand is left alone", w.a["threshold"] == 0.6
      and not on(w, sw.Rubric))
w.end()
draft_file.write_bytes(was)
w = start()
settle(w)
p = w.pages[w.at]
p.token.var.set("good")
p.uid.var.set("123456789")
w.forward()
settle(w)
check("the last page", on(w, sw.Finish))
settle(w)
w.forward()
check("saving waits for the spell check", w.code == sw.CANCELLED
      and "Still checking" in w.problem["text"])
hold.set()
settle(w)
p = w.pages[w.at]
check("typos are found without asking", p.fixes() == {
    "Diesel Technicain": "Diesel Technician", "amazn": "Amazon"}
    and w.code == sw.CANCELLED and "Look at the corrections" in w.problem["text"])
# nothing to correct: one click on Save is enough
known, hold2 = dict(FIXED), threading.Event()
FIXED.clear()
setup._fix_one, one = (lambda *a: hold2.wait(20) and fix_one(*a)), setup._fix_one
real, saved = w.finish, []
w.finish = lambda run: saved.append(run) if hold2.is_set() else real(run)
p.asked = None
p.check()
w.forward()
settle(w, 0.2)
early = list(saved)
hold2.set()
settle(w)
check("one click on Save is enough: it saves once the check is done", early == []
      and saved == [True] and not w.problem["text"])
w.finish, setup._fix_one = real, one
FIXED.update(known)
p.asked = None
p.check()
settle(w)
p.ticks["amazn", "Amazon"].set(False)
def texts(x):
    if "text" in x.keys():
        yield str(x["text"])
    for y in x.winfo_children():
        yield from texts(y)
hints = [t for v in w.views.values() for t in texts(v) if "Example: " in t]
lists = [t for t in hints if "omma separated" in t or "eparated by ;" in t]
check(f"how to separate words always comes before the example ({len(lists)} boxes)",
      len(lists) >= 8 and all("eparated" in t[:t.index("Example: ")] and "eparated" not in
                              t[t.index("Example: "):] and "commas" not in t for t in hints
                              if t in lists))
shot(w, "9-finish")
opened.clear()
last = w.pages[w.at].box.master.winfo_children()
next(x for x in last if x.winfo_class() == "TLabel" and "ko-fi" in x["text"]
     ).event_generate("<Button-1>")
check("the last page ends with the support link", opened == [setup.DONATE]
      and "good luck" in last[-1]["text"])
w.views[w.at].canvas.yview_moveto(1)
shot(w, "9-finish-end")
w.forward()
check("saved; the bot starts next", w.code == sw.BOT)
text = (APP / "config" / "profile.yaml").read_text()
d = profile.parse(text)
check("the search is what was typed", d["search_terms"] == ["Mechanic", "Diesel Technician"]
      and d["salary_min"] == "25/hr" and d["entry_only"] is True
      and d["include_internships"] is True
      and d["salary_only"] is False and d["country"] == "USA" and d["name"] == "John")
check("what moves a job up is saved", d["studied"] == "Mechanical Engineering"
      and d["prefer_my_field"] is True and d["prefer_startups"] is True
      and d["avoid_degrees"] == ["Civil Engineering"]
      and d["avoid"] == {"avoid_1": "Will I be working nights?"}
      and d["boost_words"] == ["welding", "claude code"])
check("an unticked fix is left as typed", d["exclude"] == ["amazn"])
hands = d["vectors"]["dirty_hands"]
check("awkward characters survive", hands["anchors"][0.0] == "desk all day: # paperwork"
      and hands["anchors"][1.0] == 'in the shop "all" day' and hands["weight"] == 2)
check("both bridge lists are there", list(d["lanes"]) == ["kitchen", "lab_tech"])
check("each list shows as many jobs as asked", (
    d["top_n"], d["lanes"]["kitchen"]["top_n"], d["lanes"]["lab_tech"]["top_n"])
    == (15, 10, 3))
check("custom resumes only where asked", "builder" not in d["lanes"]["kitchen"]
      and d["lanes"]["lab_tech"]["builder"] is True)
check("the one skill is saved", d["lanes"]["kitchen"]["tag"] == "Food Safety"
      and "tag" not in d["lanes"]["lab_tech"])
check("a bridge list's own distance is saved", d["lanes"]["kitchen"]["max_miles"] == 12
      and "max_miles" not in d["lanes"]["lab_tech"])
check("workplace, job type and words that lower a score are saved",
      d["workplaces"] == ["local", "hybrid"] and d["job_types"] == ["full time", "contract"]
      and d["lower_words"] == ["night shift"] and d["skip_senior"] is True)
check("the title words follow the job titles", d["lanes"]["kitchen"]["tag_words"] == "auto")
check("resume comparison is per list", d["lanes"]["kitchen"]["cosine_weight"] == 0
      and d["lanes"]["lab_tech"]["cosine_weight"] == 1)
check("the draft is gone", not (APP / "config" / "setup_draft.json").exists())
check("the bot's login is in .env", "DISCORD_BOT_TOKEN=good" in (APP / ".env").read_text())
check("the bot is what starts next time", setup.bot_wanted())
check("the login site stayed off", not setup.source_on("waas"))
check("grading stays off unless ticked", not setup.source_on("review"))

# ---- around with the side menu, on a setup where nothing is filled in
profile_file = APP / "config" / "profile.yaml"
kept_file = profile_file.read_bytes()
profile_file.unlink()
w = start()


def menu(w, words):
    """Click a page's name in the side menu."""
    step = next(x for x in w.steps.winfo_children() if x["text"] == words)
    step.event_generate("<Button-1>")
    settle(w)


menu(w, "Finish")
check("the side menu goes forward too", on(w, sw.Finish))
shot(w, "9-skipped")
said = " ".join(x["text"] for x in w.pages[w.at].box.winfo_children())
check("the last page lists what is not filled in",
      "Job Search: Add at least one job title" in said)
check("a skipped Setup page still picks an AI model and a job limit",
      w.judge in said and w.judge and "800 a run" in said)
w.forward()
check("saving goes to the first unfinished page", on(w, sw.Search)
      and "job title" in w.problem["text"] and not profile_file.exists())
w.pages[w.at].terms.var.set("Welder")
menu(w, "Bridge Lists")
menu(w, "Job Search")
check("a half done page is kept when you jump away",
      w.pages[w.at].terms.get() == "Welder" and w.a["terms"] == ["Welder"])
closing(w, "no")
profile_file.write_bytes(kept_file)

# ---- opened again: nothing changes unless you change it
before = text
w = start()
for _ in range(len(w.pages)):
    if on(w, sw.Finish):
        break
    w.forward()
    settle(w, 0.15)
check("saved answers pass every page", on(w, sw.Finish))
w.finish(False)
check("Save and close doesn't start a run", w.code == sw.LATER)
after = (APP / "config" / "profile.yaml").read_text()
check("saving without changes leaves the file as it was", after == before)

icon = desktop_icon.places()[0]
check("the first setup puts an icon on the desktop", icon.exists() and desktop_icon.there()
      and len(desktop_icon.places()) == 1 and os.access(icon, os.X_OK))
w = start()
w.jump(w.PAGES.index(sw.Finish))
settle(w)
check("opened again, the tick says you have it", w.pages[w.at].icon.get())
w.pages[w.at].icon.set(False)
w.pages[w.at].keep()
w.write()
w.end()
check("unticked, it is taken away", not icon.exists())
w = start()
w.write()
check("saving without the Finish page leaves the icon alone", not icon.exists())
w.end()
cli = setup.cli_path()
check("the automatch command starts this copy", str(APP) in cli.read_text()
      and setup.other_install() == "")
cli.write_text('#!/bin/sh\ncd "/home/someone/other/copy" || exit 1\n')
check("another copy's command is noticed", setup.other_install()
      == "/home/someone/other/copy")
sw.messagebox.askyesno = lambda *a, **k: False
w = start()
w.advanced, w.discord = True, {"DISCORD_BOT_TOKEN": "good", "DISCORD_USER_ID": "1"}
w.write()
w.end()
check("...and kept when you say no", "other/copy" in cli.read_text())

# ---- !edit in Discord: the same window, beside a bot that is on
sw.ASKED.write_text("search")
w = start(True)
settle(w, 0.6)
check("!search opens the setup on that page", on(w, sw.Search) and not sw.ASKED.exists())
sw.ASKED.write_text("discord")
settle(w, 0.6)
check("...and an open one goes to the page you ask for", on(w, sw.Discord))
menu(w, "Finish")
check("it only offers to save", w.next["text"] == "Save" and not w.later_btn.winfo_ismapped())
told = []
sw.messagebox.showinfo = lambda *a, **k: told.append(a[1])
w.forward()
check("saving doesn't start a second bot", w.code == sw.LATER and told == [])
w = start(True)
w.discord = {"DISCORD_BOT_TOKEN": "good", "DISCORD_USER_ID": "2"}
w.finish(True)
check("a new Discord login asks for a restart", len(told) == 1 and "start it again" in told[0])

# ---- changing a setup you have
bank, more = sw.paths.APPROVED, sw.paths.CONFIG_DIR / "approvedskills_kitchen.txt"
bank.write_text("Docker\nSQL\nExcel\n")
more.write_text("Food Safety\n")
before = setup.CONFIG.read_text()
w = start(True)
w.advanced = True
w.go(w.at)
menu(w, "Discord Bot")
p = w.pages[w.at]
steps = lambda: [k for k, x in p.parts.items() if x[0].winfo_manager()]    # noqa: E731
check("a bot you have shows only what can be changed", on(w, sw.Discord)
      and steps() == ["token", "id", "test", "review"]
      and "in order" not in w.views[w.at].intro["text"])
shot(w, "8-discord-edit")
check("its token and ID are locked", p.token.box.instate(["disabled"])
      and p.uid.box.instate(["disabled"]) and p.token.get() == "good")


def buttons(x):
    for y in x.winfo_children():
        if y.winfo_class() == "TButton":
            yield y
        yield from buttons(y)


change = next(b for b in buttons(p.parts["token"][0]) if b["text"] == "Change the token")
change.invoke()
check("a button opens one, empty, and says how", p.token.box.instate(["!disabled"])
      and p.token.get() == "" and p.uid.box.instate(["disabled"])
      and p.how["token"].winfo_manager() == "pack" and "Keep the old one" in p.leave())
shot(w, "8-discord-change")
change.invoke()
settle(w)
check("...and gives the old one back", p.token.get() == "good"
      and p.token.box.instate(["disabled"]) and "JobBot" in p.said["text"])
p.more.invoke()
check("every step is still there", "in order" in w.views[w.at].intro["text"]
      and len(steps()) == 10 and not p.more.winfo_manager())
discord["intent"] = False
p.arrange(False)
p.check()
settle(w)
check("a step that isn't done brings them back", len(steps()) == 10)
discord["intent"] = True
p.check()
settle(w)
# ---- Next never just does nothing: what is wrong is said in red, all of it visible
small = w.root.geometry()
w.root.geometry("960x560")
menu(w, "Job Search")
p = w.pages[w.at]
keep_leave, trace, sys.stderr = p.leave, sys.stderr, open(os.devnull, "w")


def red(words):
    settle(w)
    x = w.problem
    return (words in x["text"] and x["style"] == "FootBad.TLabel" and x.winfo_ismapped()
            and x.winfo_width() >= x.winfo_reqwidth()
            and x.winfo_rootx() >= w.root.winfo_rootx()
            and x.winfo_rooty() + x.winfo_height() <= w.next.winfo_rooty())


p.leave = lambda: "Something is missing here. " * 9
w.next.invoke()
check("a long reason fits a small window, above the buttons",
      red("is missing") and on(w, sw.Search))
shot(w, "9-red")
p.leave = lambda: open("/no/such/file")
w.next.invoke()
check("an error nobody expected is shown in red too", red("No such file")
      and on(w, sw.Search))
p.leave = keep_leave
log = sw.paths.LOGS / "setup.log"
check("...with the details in the log", "Traceback" in log.read_text())
at = w.PAGES.index(sw.Config)
build, w.pages[at].build = w.pages[at].build, lambda f: open("/no/such/page")
menu(w, "Config")
check("a page that can't be drawn says so, and you stay", red("/no/such/page")
      and on(w, sw.Search) and w.views[w.at].winfo_ismapped())
w.pages[at].build = build
w.work(lambda: 1, lambda r, err: open("/no/such/answer"))
check("...also when it happens later", red("/no/such/answer"))
w.work(lambda: 1, lambda r, err: w.stop("still alive"))
check("...and the window goes on", red("still alive"))
sys.stderr = trace
log.unlink()
w.root.geometry(small)
menu(w, "Questions")
check("the message is gone on the next page", not w.problem["text"]
      and not w.problem.winfo_ismapped())
menu(w, "Job Search")
search = w.pages[w.at]
search.startups.set(False)
search.show_site()
hidden = not search.site_area.winfo_manager()
search.startups.set(True)
search.show_site()
check("Work at a Startup is only there with Prefer startups", hidden
      and search.site_area.winfo_manager() == "pack")
p = search.site
real, answer, asked = get_cookies.refresh, [], []


def site(name, mode, tick=None, cancelled=None):
    asked.append(mode)
    return answer[0]


get_cookies.refresh = site
p.on.set(True)
p.show()
check("no saved login, no check", not asked and not p.test.winfo_manager())
check("...and you can't go on without signing in", "Sign in to Work at a Startup"
      in search.leave())
answer[:] = [(True, "signed in, login saved")]
sw.session_store.put("waas", "a=1")
p.on.set(True)
p.checked = True
p.sign_in()
settle(w)
check("after signing in there is a button to check it", p.test.winfo_manager() == "pack"
      and w.waas and "Signed in" in p.said["text"] and asked == ["setup"])
answer[:] = [(False, "you stopped waiting")]
p.sign_in()
settle(w)
check("Stop waiting keeps the login saved before", w.waas and p.leave() == ""
      and "you stopped waiting" in p.said["text"])
for said, words in (((True, "the saved login works"), "login works"),
                    ((True, "got a new login by itself"), "got a new one by itself"),
                    ((False, "the site wants you to sign in again. Run: x"), "Click Sign in"),
                    ((False, "it could not be reached"), "could not be reached")):
    answer[:] = [said]
    p.test.invoke()
    settle(w)
    check(f"the check says: {words}", words in p.said["text"] and asked[-1] == "no-open"
          and p.go.instate(["!disabled"]))
log = get_cookies.LOG.read_text()
check("each result is in the log, never the login", "you stopped waiting" in log
      and "a=1" not in log)
p.on.set(False)
p.show()
check("unticked, it is off", not w.waas and p.leave() == "")
answer[:] = [(True, "the saved login works")]
p.on.set(True)
p.show()
settle(w)
check("ticking the site again uses the login you have", w.waas and p.leave() == "")
w.root.update()
w.views[w.at].canvas.yview_moveto(0.55) if hasattr(w.views[w.at], "canvas") else None
shot(w, "7-startup-site")
search.startups.set(False)
search.show_site()
check("no startups, no Work at a Startup", not w.waas)
search.startups.set(True)
p.on.set(False)
search.show_site()
get_cookies.refresh = real
sw.session_store.path().unlink()
menu(w, "Config")
p = w.pages[w.at]
check("the Config page is there", on(w, sw.Config) and w.later_btn.winfo_ismapped()
      and w.later_btn["text"] == "Save and close")
shot(w, "9-config")
seen = [x["text"] for x in p.bank.winfo_children()]
check("it lists the stored skills, each list its own", all(x in seen for x in (
    "Main List", "Docker", "SQL", "Excel", "Kitchen", "Food Safety"))
    and seen.count("Remove") == 4)
p.remove(bank, "SQL")
check("one can be removed", bank.read_text() == "Docker\nExcel\n"
      and "SQL (removed)" in [x["text"] for x in p.bank.winfo_children()])
p.put_back(bank, "SQL")
check("...and put back", bank.read_text() == "Docker\nExcel\nSQL\n" and not p.gone)
p.new.set("x" * 60)
p.add_skill()
check("one that is too long isn't added", "Too long" in p.said["text"])
p.new.set("welding")
p.add_skill()
check("one can be added", "Welding" in bank.read_text() and p.new.get() == "")
row = p.bank.winfo_children()
at = next(i for i, x in enumerate(row) if x["text"] == "Welding")
check("...and has its Remove button right away", row[at + 1]["text"] == "Remove")
row[at + 1].invoke()
check("...which takes it off again", "Welding" not in bank.read_text())
check("nothing changed is nothing to save", p.leave() == ""
      and setup.read_config() == w.config)
for v in p.on.values():
    v.set(False)
check("one job site has to stay on", "at least one" in p.leave())
p.on["linkedin"].set(True)
p.days.var.set("lots")
check("only numbers are taken", "whole number" in p.leave())
p.days.var.set("7")
p.wait.var.set("30")
p.match.var.set("0.5")
check("a skill can be 25 characters at first", p.limit.get() == "25")
bank.write_text("Docker\nProduction Line Maintenance\n")
p.list_skills()
check("a stored skill over the limit says so", "Production Line Maintenance (too long, not "
      "used)" in [x["text"] for x in p.bank.winfo_children()])
p.limit.var.set("40")
p.new.set("Quality Control Documentation")
p.add_skill()
check("the limit in the box counts before it is saved", not p.said["text"]
      and "Quality Control Documentation" in bank.read_text())
p.limit.var.set("4")
check("a limit has to make sense", "from 5 to 80" in p.leave())
p.limit.var.set("40")
p.postdocs.set(True)
put(p.text, "")
check("a note needs words", "Write your application note" in p.leave())
put(p.text, "Hi there")
check("...and a place for what the company does", "<WHAT THEY DO>" in p.leave())
p.about.set(False)
check("...unless that is off", p.leave() == "")
p.note.set(False)
p.show_note()
put(p.text, "")
check("no notes, nothing to write", p.leave() == "" and not p.note_area.winfo_manager()
      and "Hi there" in w.config["note_text"])
p.note.set(True)
p.about.set(True)
p.show_note()
put(p.text, "Hi <COMPANY>, you <WHAT THEY DO>.")
w.views[w.at].canvas.yview_moveto(1)
shot(w, "9-config-end")
check("every boost value is there, as it comes", {k: v.get() for k, v in p.boosts.items()} == {
    k: profile.score_change(v) for k, v in profile.BOOSTS.items()})
p.boosts["boost_word"].set("lots")
check("a boost that is no number is named", "Boost Words: \"lots\"" in p.leave())
p.boosts["boost_word"].set("2")
check("...or one over 1", "from -1 to 1" in p.leave())
p.boosts["boost_word"].set("0.2")
check("a boost's words follow its number", "Two of them get +0.30 in total, three +0.35, and "
      "never more than +0.40" in p.lines["boost_word"]["text"])
p.boosts["each_level_away"].set("-0.02")
check("...and what a level away comes to", "one level away gets +0.08 in total, two levels away "
      "+0.06" in p.lines["each_level_away"]["text"])
p.boosts["each_level_away"].set("-0.05")
rows = {g: (on, dict(r)) for g, _, _, on, r in setup.boost_rows({
    **w.a, "radius": 20, "distance_boost": True, "distance_steps": [25, 50, 100],
    "studied": "", "avoid_degrees": [], "boost_words": list("abcde")}, profile.BOOSTS)}
miles = rows["Distance Boost"][1]
check("the labels say your own miles", "is 0 to 5 miles from" in miles["distance_closest"]
      and "is 10 to 20 miles from" in miles["distance_third"]
      and miles["distance_farthest"].startswith("Not used"))
check("...your words, and what you left off", rows["Boost Words"][0]
      and "words: a, b, c, d and more. Two" in rows["Boost Words"][1]["boost_word"]
      and not rows["Your Degree"][0])
p.boosts["your_degree"].set(",3")
menu(w, "Job Search")
texts = []


def words_of(x):
    for y in x.winfo_children():
        if y.winfo_class() == "TLabel":
            texts.append(y["text"])
        words_of(y)


words_of(w.views[w.at].inner)
check("Job Search says the new numbers right away", any(
    "+0.20 for one word, +0.30 for two, +0.35 for three" in t for t in texts)
    and any("it gets +0.30 to its score" in t for t in texts))
menu(w, "Config")
p.reset()
check("one button gives the start values back", p.boosts["boost_word"].get() == "+0.10")
p.boosts["target_level"].set("0.15")
w.later_btn.invoke()
check("Save works from any page", w.code == sw.LATER and setup.read_config() == {
    "sites": ["linkedin"], "match": "0.5", "days": 7, "wait": 30, "skills": 3,
    "limit": 40, "postdocs": True, "note": True, "note_company": True,
    "note_text": "Hi <COMPANY>, you <WHAT THEY DO>.",
    "boosts": {**profile.BOOSTS, "target_level": 0.15}})
check("the bot's login is only yours to read", setup.ENV.stat().st_mode & 0o77 == 0)
check("the note is saved as typed", sw.paths.NOTE_TEMPLATE.read_text()
      == "Hi <COMPANY>, you <WHAT THEY DO>.\n")
setup.CONFIG.write_text(before)
more.unlink()
bank.write_text("")

errors = sw.paths.LOGS / "setup.log"
errors = errors.read_text() if errors.exists() else ""
check(f"nothing broke along the way {errors[-600:]}", "Traceback" not in errors)
setup.set_source("waas", True)
check("a site can be switched on and off again", setup.source_on("waas"))
setup.set_source("waas", False)
setup.set_source("review", True)
check("so can grading", setup.source_on("review") and not setup.source_on("waas"))
setup.set_source("review", False)
check("...and only that line changes", (APP / "config" / "config.yaml").read_text()
      == (sample.APP / "config" / "config.yaml").read_text()
      or 'judge: "' in (APP / "config" / "config.yaml").read_text())
check(f"no errors behind the scenes {errors[:2] or ''}", not errors)
shutil.rmtree(APP.parent, ignore_errors=True)
sample.done()
