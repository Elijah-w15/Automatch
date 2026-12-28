"""What moves a job because you asked for it: your field of study, small companies,
words in the posting (all of it only re-ranks), and disqualifying conditions."""
import json
import shutil

import sample
from sample import check

root = sample.setup()

from core import company, degree, geo, lanes, main, paths, profile, rank, score  # noqa: E402

# ---- what someone studied
SPEC = degree.for_study("BS in Mechanical Engineering")


def nudge(text, spec=None):
    spec = SPEC if spec is None else spec
    return degree.adjust(degree.majors(text, spec), spec)


ANY = "Bachelor's degree in {} required."
check("your field moves a job up, also beside others", nudge(ANY.format("Mechanical")) == 0.1
      and nudge(ANY.format("Marketing, Finance or Mechanical Engineering")) == 0.1)
check("a close field changes nothing", nudge(ANY.format("Civil Engineering")) == 0
      and nudge(ANY.format("Business Administration")) == 0)
check("...and neither does a far away one", nudge(ANY.format("Marketing")) == 0
      and nudge(ANY.format("Marketing or Physics")) == 0)
check("no field named, no change", nudge("Bachelor's degree required.") == 0
      and nudge("Strong mechanical skills.") == 0)
check("a degree by its letters counts", nudge("BSN required.", degree.for_study("nursing")) == 0.1
      and nudge("MBA preferred.", degree.for_study("Business Administration")) == 0.1)
check("two fields both count", all(nudge(ANY.format(x), degree.for_study(
    "Computer Science, Math")) == 0.1 for x in ("Computer Science", "Mathematics")))
check("a longer name wins over a word inside it",
      degree.looks_for("Industrial Design")[:2] == ["industrial design", "graphic design"]
      and "industrial" not in degree.looks_for("Industrial Design"))
# degrees that sound like yours, to stay away from
AWAY = degree.for_study("Mechanical Engineering", ["Civil Engineer"])
check("a degree to avoid moves a job down, also beside the word engineering", [
    nudge(ANY.format(x), AWAY) for x in (
        "Civil Engineering", "Civil Engineering or a related engineering field",
        "Civil Engineering or Marketing")] == [-0.1] * 3)
check("...not when yours, or one close to it, will do too", [nudge(ANY.format(x), AWAY) for x in (
    "Civil or Mechanical Engineering", "Civil or Electrical Engineering", "Engineering")]
    == [0.1, 0, 0])
check("...and also when you don't prefer your own field", [nudge(ANY.format(x), degree.for_study(
    "Mechanical Engineering", "Civil Engineering", False)) for x in (
    "Civil Engineering", "Mechanical or Civil Engineering", "Marketing")] == [-0.1, 0, 0])
shop = degree.for_study("Business", ["Construction Management", "Civil Engineering"])
check("the setup's example does what it says", [nudge(ANY.format(x), shop) for x in (
    "Construction Management or Civil Engineering", "Business or Construction Management",
    "Computer Science")] == [-0.1, 0.1, 0])
info = degree.for_study("Computer Science", ["Information Technology"])
check("one that counts as your own field is told apart", [nudge(ANY.format(x), info) for x in (
    "Information Technology", "Computer Science or Information Technology", "Software Engineering")]
    == [-0.1, 0.1, 0.1])
shape = degree.for_study("Industrial Engineering", ["Industrial Design"])
check("...and one that starts with the same word", [nudge(ANY.format(x), shape) for x in (
    "Industrial Design", "Industrial Engineering or Industrial Design")] == [-0.1, 0.1])
oil = degree.for_study("Mechanical Engineering", ["Petroleum Engineering"])
check("...and one nobody listed", [nudge(ANY.format(x), oil) for x in (
    "Petroleum Engineering", "Engineering", "Civil Engineering")] == [-0.1, 0, 0])
check("your own degree can't be one to avoid", [bool(degree.clash(x, "Mechanical Engineering"))
      for x in ("Civil Engineering, mechanical", "Engineering", "Civil Engineering", "")]
      == [True, True, False, False])
dance = degree.for_study("Puppetry")
check("an unusual field is looked for as typed, and nothing moves down",
      nudge(ANY.format("Puppetry"), dance) == 0.1 and nudge(ANY.format("Marketing"), dance) == 0)
check("your exact words come first, with two close ones or more", [
    degree.looks_for(x)[:3] for x in ("Chemical Engineering", "Dance", "BS in Finance")] == [
    ["chemical engineering", "chemical", "biochemical"], ["dance", "theater", "theatre"],
    ["finance", "banking", "financial management"]]
    and all(len(degree._named(f[0], [f])) > 2 for f in degree.FIELDS))
check("a slip of the fingers is understood, a word of its own is left alone",
      degree.looks_for("chemcial enginnering") == degree.looks_for("Chemical Engineering")
      and [degree._spell(x) for x in ("Mechanic", "Telecommunications", "Ecology")]
      == ["Mechanic", "Telecommunications", "Ecology"])
mining = degree.for_study("Mining Engineering")
check("a kind of engineering nobody listed is not all of engineering", [
    nudge(ANY.format(x), mining) for x in ("Mining Engineering", "Mining or Geology",
                                           "Engineering", "Civil Engineering")] == [0.1, 0.1, 0, 0])
check("a paragraph counts for the degrees it names, or for none", degree.looks_for(
    "I studied chemical engineering in Ohio, and minored in math because I liked it")
    == ["chemical", "biochemical", "petrochemical", "mathematics", "math", "statistics"]
    and degree.looks_for("I went to school, it was great fun") == [])
check("a word that is in every posting needs its degree beside it",
      nudge("Education: Bachelor's degree required.", degree.for_study("Education")) == 0
      and nudge("Degree in Education required.", degree.for_study("Education")) == 0.1)
check("a degree without a field is none", not any(map(degree.for_study, (
    "BA", "Bachelor of Science", "", None))))

# ---- how big a company is
PAGE = """<div data-test-id="about-us__size"><dt class="a1"> Company size </dt>
<dd class="b2"> {} employees </dd></div><p>9 employees liked this</p>"""
check("the size is read from the company's page", [company._size(PAGE.format(x)) for x in (
    "11-50", "501-1,000", "10,001+")] == ["11-50", "501-1,000", "10,001+"]
      and company._size("<p>9 employees</p>") == "")
check("a size counts from the least people it can be", [company.smallest(x) for x in (
    "51 to 200", "201-500", "10,000+", "", "nan", None)] == [51, 201, 10000, 0, 0, 0])
check("the setup shows each size with its boost", [b for _, b in profile.size_rows()][:3]
      == ["+0.10", "+0.05", "0"] and profile.size_rows()[1][0] == "51 to 200 employees")
look = company.Lookup()
company._linkedin = lambda url: ("", "We make engines. " * 30, "11-50")
job = {"company": "Tiny Motors", "company_url": "https://www.linkedin.com/company/tiny"}
look.delay = 0
check("the AI is told how many people work there", "Employees: 11-50." in look.about(job)
      and look.size(job) == "11-50")
check("a size on the posting itself wins",
      look.size({**job, "company_num_employees": "201 to 500"}) == "201 to 500")


# ---- from the profile to the list
def settings_for(extra: str) -> dict:
    paths.PROFILE.write_text(sample.PROFILE.replace("wildcard:\n", "wildcard:\n" + extra + "\n"))
    return main.apply_profile(main.load_yaml(paths.CONFIG))


off, on = settings_for(""), settings_for(
    "studied: Mechanical Engineering\nprefer_my_field: true\nprefer_startups: true\n"
    "boost_words: [claude code]")
check("nothing moves unless you ask", off["score"]["startup_boost"] == 0
      and off["score"]["size_boost"] == [] and not off["score"].get("avoid")
      and off["score"]["major_adjust"] == {} and off["score"]["posting_adjust"] == {})
check("asking for it does", on["score"]["startup_boost"] == 0.05
      and on["score"]["size_boost"] == [[50, 0.1], [200, 0.05]]
      and on["score"]["major_adjust"]["mechanical"]["mine"]
      and on["score"]["posting_adjust"] == {"claude code": 0.1})
check("a field you didn't ask to prefer does nothing",
      settings_for("studied: Nursing")["score"]["major_adjust"] == {})
check("bridge lists don't care what you studied, or about startups", all(
    ln.cfg["score"]["major_adjust"] == {} and ln.cfg["score"]["startup_boost"] == 0
    and ln.cfg["score"]["size_boost"] == [] for ln in lanes.load(on, on["vectors"])[1:]))
shipped = paths.CONFIG.read_text()
paths.CONFIG.write_text(shipped.replace("startup_boost: auto", "startup_boost: 0.2").replace(
    "major_adjust: auto", "major_adjust: {}").replace(
    "posting_adjust: {}", "posting_adjust: {claude code: 0.3}"))
own = settings_for("studied: Nursing\nprefer_my_field: true\nprefer_startups: true\n"
                   "boost_words: [claude code, welding]")["score"]
check("your own numbers in config.yaml win", own["startup_boost"] == 0.2
      and own["major_adjust"] == {} and own["posting_adjust"] == {"claude code": 0.3,
                                                                  "welding": 0.1})
paths.CONFIG.write_text(shipped)

JOBS = [("Plain", ""), ("Field", ANY.format("Mechanical Engineering")),
        ("Far", ANY.format("Marketing")), ("Words", "We use Claude-Code and claude code daily."),
        ("Small", ""), ("Middle", ""), ("Huge", ""), ("Guess", ""), ("Unknown", "")]
SIZES = {"Middle": "51 to 200", "Huge": "201 to 500", "Guess": None, "Unknown": None}
paths.JOBS.write_text("".join(json.dumps({
    **sample.jobs()[0], "job_url": f"https://jobs.example.com/{n}", "title": f"{n} Mechanic",
    "company": n, "description": f"{n} job. {text}{sample.LONG}{n}",
    "company_num_employees": SIZES.get(n, "11 to 50" if n == "Small" else "1,001 to 5,000")
    }) + "\n"
    for n, text in JOBS))
ai = sample.FakeAI()
ai.startups = ("Huge", "Guess")         # wrong about Huge, and silent about Small
score._post, score.gpu_status = ai, lambda *a: ""
score.company_info.Lookup.about = lambda self, job: ""


def scores(cfg) -> dict:
    cfg = {**cfg}
    vectors = cfg.pop("vectors")
    score.run(cfg, vectors)
    rank.run(cfg, vectors)
    return {m["company"]: round(m["sort_score"], 4) for m in
            json.loads(paths.MATCHES_JSON.read_text())["matches"]}


base = scores(settings_for(""))
check("without a wish they all score the same", len(base) == 9 and len(set(base.values())) == 1)
asked = len(ai.prompts)
got = scores(on)
check("each wish moves its own jobs", {k: round(v - base[k], 4) for k, v in got.items()} == {
    "Plain": 0, "Field": 0.1, "Far": 0, "Words": 0.1, "Small": 0.1, "Middle": 0.05,
    "Huge": 0, "Guess": 0.05, "Unknown": 0})
check("...without asking the AI again", len(ai.prompts) == asked)
far = settings_for("studied: Mechanical Engineering\navoid_degrees: [Marketing]")
check("a degree to avoid moves its jobs down on the main list only",
      {k: round(v - base[k], 4) for k, v in scores(far).items() if v != base[k]} == {"Far": -0.1}
      and not any(ln.cfg["score"]["major_adjust"] for ln in lanes.load(far, far["vectors"])[1:]))
near = settings_for("hide_far_levels: true\nprefer_startups: true").copy()
near["score"]["level_filter"] = ["level 4"]
check("hiding far levels hides startups too", scores(near) == {})
many = {f"word{i}": 0.1 for i in range(80)}
check("each further boost word counts half as much, and 80 stay under 0.2", [
    rank._word_adjust(many, " ".join(list(many)[:n]), 0.5) for n in (0, 1, 2, 3, 80)]
    == [0.0, 0.1, 0.15, 0.175, 0.2])
check("...the same word written twice is one", rank._word_adjust(
    {"401k": 0.1, "401(k)": 0.1, "Python": 0.1, "python": 0.1}, "401(k), Python", 0.5) == 0.15)
check("...and in a title only the biggest counts, up and down", rank._word_adjust(
    {"postdoc": -0.3, "professor": -0.2, "robotics": 0.1}, "Postdoc, Professor, Robotics") == -0.2)
check("401k is found however it is written", [rank._word_adjust({w: 0.1}, x) for w in (
    "401k", "401(K)") for x in ("401k match", "a 401(k) plan", "401 (k)", "401 employees")]
    == [0.1, 0.1, 0.1, 0.0] * 2)
# ---- how far away it is
check("the limit per company comes from your answers, blank = none", [
    settings_for(x)["score"]["max_per_company"] for x in (
        "", "max_per_company: 4", "max_per_company:", "max_per_company: 0")] == [2, 4, 0, 0])
everything = """level: level 2
home: Philadelphia, PA 19103
radius_miles: 40
distance_boost: true
studied: Mechanical Engineering
prefer_my_field: true
avoid_degrees: [Civil Engineering]
prefer_startups: true
boost_words: [welding]
"""
was = settings_for(everything)["score"]
kept = main.profile.settings.config
main.profile.settings.config = lambda: {"boosts": dict(zip(main.profile.BOOSTS, (
    .11, -.02, .03, -.04, .15, .06, .07, -.08, .19, -.12, .13, .14, .16, .17)))}
now = settings_for(everything)["score"]
main.profile.settings.config = kept
check("every boost value reaches the ranking", (
    now["level_adjust"]["level 2"], now["level_adjust"]["level 4"], now["level_adjust"]["intern"],
    [x for _, x in now["distance_adjust"]], now["major_adjust"]["mechanical"]["adjust"],
    now["major_adjust"]["civil engineering"]["adjust"], now["size_boost"],
    now["startup_boost"], now["posting_adjust"]["welding"]) == (
    .11, .07, -.04, [.15, .06, .07, -.08], .19, -.12, [[50, .13], [200, .14]], .16, .17))
check("...and untouched ones are what they were", (
    was["level_adjust"]["level 2"], was["level_adjust"]["level 4"], was["level_adjust"]["intern"],
    [x for _, x in was["distance_adjust"]], was["major_adjust"]["mechanical"]["adjust"],
    was["major_adjust"]["civil engineering"]["adjust"], was["size_boost"],
    was["startup_boost"], was["posting_adjust"]["welding"]) == (
    .1, 0, -.15, [.1, .05, 0, -.05], .1, -.1, [[50, .1], [200, .05]], .05, .1))
near_me = "home: Philadelphia, PA 19103\ndistance_boost: true"
bands = settings_for(near_me)["score"]["distance_adjust"]
check("the distance boost follows your miles, on every list", bands == profile.distance_bands(25)
      and all(ln.cfg["score"]["distance_adjust"] == bands for ln in lanes.load(
          settings_for(near_me), {})))
check("...and the percentages you set", settings_for(near_me + "\ndistance_steps: [40, 60, 80]")[
      "score"]["distance_adjust"] == [[10, 0.1], [15, 0.05], [20, 0.0], [25, -0.05]])
check("...and does nothing until you ask for it",
      settings_for("home: Philadelphia, PA 19103")["score"]["distance_adjust"] == [])
check("closer jobs move up, farther ones down, and an unknown distance stays", [
    rank._distance_adjust(m, bands) for m in (0, 5.9, 6, 13, 19, 25, None)]
    == [0.1, 0.1, 0.05, 0.0, -0.05, -0.05, 0.0])
check("farther than you would go is too far, an unknown distance never is", [
    geo.too_far(m, 25) for m in (0, 25, 25.1, None)] == [False, False, True, False]
    and not geo.too_far(400, None))
own = paths.CONFIG.read_text()
paths.CONFIG.write_text(own.replace("distance_adjust: auto", "distance_adjust: [[999, -0.1]]"))
check("your own table in config.yaml discards nothing", settings_for(near_me)["score"][
    "max_miles"] is None)
paths.CONFIG.write_text(own)
# ---- disqualifying conditions on the main list
wary = settings_for("avoid:\n  nights: Will I be working nights?")
check("bridge lists don't take over the main list's disqualifying questions",
      wary["score"]["avoid"] == {"nights": "Will I be working nights?"}
      and not any(ln.cfg["score"].get("avoid") for ln in lanes.load(wary, wary["vectors"])[1:]))
ai.avoid = ("Plain Mechanic",)
got = scores(wary)
check("a yes takes the job off the main list, and nothing else",
      set(got) == {n for n, _ in JOBS} - {"Plain"})
check("without the question it is back", "Plain" in scores(settings_for("")))
# ---- too far away: never graded, never listed, boost or not
posts = [json.loads(x) for x in paths.JOBS.read_text().splitlines()]
places = dict(zip([n for n, _ in JOBS], ("Austin, TX", "Remote, US", "Philadelphia, PA")))
for x in posts:
    x["location"] = places.get(x["company"], "Philadelphia, PA")
before = paths.JOBS.read_text()
paths.JOBS.write_text("".join(json.dumps(x) + "\n" for x in posts))
(paths.OUTPUT_DIR / "geo.json").write_text(json.dumps({"city": {
    "Philadelphia, PA": [39.95, -75.16], "Austin, TX": [30.27, -97.74]}}))
away = next(n for n, where in places.items() if where == "Austin, TX")
home = settings_for("home: Philadelphia, PA 19103")
check("a job farther than the maximum is off the list, a remote one is not",
      set(scores(home)) == {n for n, _ in JOBS} - {away})
paths.SCORES.unlink()
check("...and is never graded", set(scores(home)) == {n for n, _ in JOBS} - {away}
      and away not in paths.SCORES.read_text())
paths.SCORES.unlink()
check("no ZIP code, nothing is discarded", set(scores(settings_for(""))) == {n for n, _ in JOBS})
paths.JOBS.write_text(before)
ai.clear = False
check("a quote that doesn't really say yes drops nothing", "Plain" in scores(settings_for(
    "avoid:\n  nights: Would I work at night?")))
check("the example profile loads", profile.answers(
    (sample.APP / "config" / "profile.example.yaml").read_text())["boost_words"] == [])
shutil.rmtree(root, ignore_errors=True)
sample.done()
