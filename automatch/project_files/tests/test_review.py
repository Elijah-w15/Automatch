"""Grading your jobs (Great / OK / Bad): which jobs are offered after a ranking, and
how the grades are kept. Through the real scoring and ranking, on made-up jobs."""
import datetime
import json

import sample
from sample import check

root = sample.grading()

from core import main, paths, rank, review, score  # noqa: E402

score._post = sample.RankedAI()
score.gpu_status = lambda *a: ""
score.company_info.Lookup.about = lambda self, job: ""

cfg = main.apply_profile(main.load_yaml(paths.CONFIG))
vectors = cfg.pop("vectors")
check("grading is off until someone turns it on",
      main.load_yaml(sample.APP / "config" / "config.yaml")["review"]["enabled"] is False)
score.run(cfg, vectors)
rank.run(cfg, vectors)
day = review.dates()[0]


def role(name):
    return [e for e in review.offered(day) if e["role"] == name]


# ---- what is offered -------------------------------------------------------
jobs = review.offered(day)
ranked = json.loads(paths.MATCHES_JSON.read_text())["matches"]
check("the apply list is offered in its own order",
      [e["company"] for e in role("top")] == [r["company"] for r in ranked[:4]]
      == [f"{name} Garage" for name in sample.GARAGES[:4]])
check("...then the ranks right under it", [e["rank"] for e in role("lower")] == [5, 6, 7])
check("...then the bridge list you also grade",
      [(e["lane"], e["title"]) for e in jobs[7:]] == [("kitchen", "Prep Cook")])
check("every job keeps its posting's text, its scores and its rubric", all(
    len(e["description"]) > 200 and e["row"]["vectors"] and e["row"]["rub"] for e in jobs))
rank.run(cfg, vectors)
check("ranking again the same day offers the same jobs",
      [e["jid"] for e in review.offered(day)] == [e["jid"] for e in jobs])

# ---- grades and reasons ----------------------------------------------------
check("nothing is graded yet", len(review.pending()) == len(jobs) == 8)
a, b, c, d = role("top")
low = role("lower")
review.grade(a["jid"], "great")
review.grade(b["jid"], "bad")
review.reason(b["jid"], ["mission", "field"])
review.grade(low[0]["jid"], "ok")
review.reason(low[0]["jid"], [])
st = review.state()
check("a grade is kept", st[a["jid"]]["grade"] == "great")
check("not asked why yet, and 'no reason', are two different things",
      st[a["jid"]]["reasons"] is None and st[low[0]["jid"]]["reasons"] == [])
check("two reasons on one job are kept in the buttons' order",
      st[b["jid"]]["reasons"] == ["field", "mission"]
      and review.reason_text(st[b["jid"]]["reasons"]) == "wrong field, weak mission")
review.reason(b["jid"], ["pay"])
check("new reasons replace the ones before", review.state()[b["jid"]]["reasons"] == ["pay"])
review.grade(b["jid"], "ok")
check("a changed grade replaces the old one and asks why again",
      review.state()[b["jid"]]["grade"] == "ok"
      and review.state()[b["jid"]]["reasons"] is None)
try:
    review.grade(c["jid"], "meh")
    refused = False
except ValueError:
    refused = True
check("anything else is refused", refused and c["jid"] not in review.state())
check("graded jobs aren't asked about again", len(review.pending()) == 5)
check("one put off for later is left out this time only",
      len(review.pending({c["jid"]})) == 4 and len(review.pending()) == 5)

# ---- names and numbers -----------------------------------------------------
nos = review.numbers(day)
check("a job goes by its rank, a bridge job by its list", [nos[e["jid"]] for e in jobs]
      == ["1", "2", "3", "4", "5", "6", "7", "kitchen 1"])
check("the number is on its card and in the best-of list",
      "#5 " in review.card(low[0]) and review.named(c, nos[c["jid"]]).startswith("3. "))
real, review.lower_pick = review.lower_pick, lambda: "spread"
check("picked from the whole ranking, the card doesn't give the rank away",
      [review.numbers(day)[e["jid"]] for e in role("lower")] == ["5", "6", "7"]
      and "just under" not in review.card(low[0]))
review.lower_pick = real

# ---- the best of the list --------------------------------------------------
check("not asked for the best ones yet", review.best_for(day) is None)
check("they are picked from the jobs graded great or ok", {e["jid"] for e in
      review.best_candidates(day)} == {a["jid"], b["jid"], low[0]["jid"]})
review.best(day, [a["jid"]])
check("the best ones are kept", review.best_for(day) == [a["jid"]])

# ---- skipped: the posting was taken down, so there is nothing to grade --------
review.grade(d["jid"], review.SKIP)
check("a skipped job is not a grade, and not asked about again",
      review.real_grade(review.state()[d["jid"]]) is None
      and d["jid"] not in [e["jid"] for e in review.pending()])
text = review.summary(day)
check("the summary counts it apart", "skipped 1" in text
      and text.endswith("grades on file, all days: 3"))
check("...and has a line for the bridge list", "kitchen list: not rated 1" in text)
review.grade(d["jid"], "great")
check("it can still be graded later", review.real_grade(review.state()[d["jid"]]) == "great")

# ---- a second ranking the same day never loses a job you may have applied to --
rows = [dict(e["row"], description=e["description"], site="x") for e in role("top")]
review.posted(rows, day)
check("the bot marks the jobs it handed out", all(e["posted"] for e in role("top")))
raw = {j["job_url"]: j for j in paths.read_jsonl(paths.JOBS)}
main_rows = [e["row"] for e in jobs[:7]]
fewer = [r for r in main_rows if r["url"] != c["url"]]
review.offer(fewer, fewer, raw, day)
check("a job you got a resume for can still be graded after the list changes",
      c["jid"] in [e["jid"] for e in review.pending(day=day)])
never = dict(main_rows[-1], url="https://jobs.example.com/never", rank=3)
review.offer([never] + fewer, [never] + fewer, raw, day)
there = review.find(review.jid(never["url"])) is not None
review.offer(fewer, fewer, raw, day)
check("...one that was only ranked is dropped",
      there and review.find(review.jid(never["url"])) is None)
check("a graded lower job stays, and there are still 3 of them",
      low[0]["jid"] in [e["jid"] for e in role("lower")] and len(role("lower")) == 3)

# ---- older lists -------------------------------------------------------------
before = (datetime.date.fromisoformat(day) - datetime.timedelta(days=2)).isoformat()
old = dict(c, jid="old000000001", url=c["url"] + "?old", date=before)
(paths.REVIEW_OFFERS / f"{before}.json").write_text(
    json.dumps({"date": before, "jobs": {old["jid"]: old}}))
check("a normal review covers the newest list only",
      len(review.pending()) == len(review.pending(day=day)) + 1)
check("an older job's card says which list it is from",
      f"from the {before} list" in review.card(old, 1, day))

paths.JOBS.write_text("")               # the daily clean-up of old postings
check("a graded job's text outlives the posting",
      len(review.find(a["jid"])["description"]) > 200)
sample.done()
