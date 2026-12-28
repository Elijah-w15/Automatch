"""The record of old scores (core/history.py): only changes are written, a job
keeps its first day, and a job_history.json from before moves in by itself."""
import contextlib
import io
import json
import shutil
import sqlite3

import sample
from sample import check

root = sample.setup()

from core import history, paths, settings  # noqa: E402

assert str(paths.JOB_HISTORY).startswith(str(root))
DAY, NEXT = "2026-03-01", "2026-03-02"


def job(score, day=DAY, **more):
    return {"title": "Mechanic", "company": "Acme", "date": day, "score": score,
            "rank": 1, "miles": None, "vectors": {"pay": 0.7}, "startup": False, **more}


def save(ranked, urls=None, today=DAY):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        history.save(ranked, urls or {}, today)
    return out.getvalue()


def rows():
    with contextlib.closing(sqlite3.connect(paths.JOB_HISTORY)) as db:
        db.row_factory = sqlite3.Row
        return {r["key"]: history._get(db, r["key"])
                for r in db.execute("SELECT key FROM jobs").fetchall()}


written, real_put = [], history._put
history._put = lambda db, key, new: (written.append(key), real_put(db, key, new))


def wrote(*a, **k):
    written.clear()
    save(*a, **k)
    return sorted(written)


# ---- what is written
two = {"a": job(0.8), "b": job(0.5)}
check("new jobs are saved", wrote(two, {"a": {"u1"}, "z": {"u9"}}) == ["a", "b"])
check("a posting that was never ranked is not", set(rows()) == {"a", "b"})
check("nothing is lost on the way in and out", {k: v for k, v in rows()["a"].items()
      if v is not None} == {k: v for k, v in {**two["a"], "urls": ["u1"]}.items()
                            if v is not None})
before = paths.JOB_HISTORY.read_bytes(), paths.JOB_HISTORY.stat().st_mtime_ns
check("ranking again without a change writes nothing", wrote(two, {"a": {"u1"}}) == []
      and before == (paths.JOB_HISTORY.read_bytes(), paths.JOB_HISTORY.stat().st_mtime_ns))
check("a changed score writes that job only", wrote({"a": job(0.9), "b": job(0.5)}) == ["a"]
      and rows()["a"]["score"] == 0.9 and rows()["a"]["urls"] == ["u1"])
check("a later day doesn't change a job's first score", wrote(
    {"a": job(0.1, NEXT), "c": job(0.6, NEXT)}, today=NEXT) == ["c"]
      and rows()["a"]["score"] == 0.9 and rows()["a"]["date"] == DAY)
check("a repost's new address is added to it", wrote({}, {"a": {"u2"}}, NEXT) == ["a"]
      and rows()["a"]["urls"] == ["u1", "u2"])

# ---- history_days
check("the shipped setting keeps everything", settings.get_int(
    "score", "history_days", 7, minimum=0) == 0)
save({}, today="2036-03-01")
check("...also ten years later", set(rows()) == {"a", "b", "c"})
real_int = settings.get_int
settings.get_int = lambda s, k, *a, **kw: 1 if k == "history_days" else real_int(s, k, *a, **kw)
save({}, today=NEXT)
check("1 day keeps yesterday", set(rows()) == {"a", "b", "c"})
save({}, today="2026-03-03")
check("...and drops what is older", set(rows()) == {"c"})
settings.get_int = real_int

# ---- a file from an earlier version
paths.JOB_HISTORY.unlink()
old = {"a": {**job(0.4, "2025-12-01"), "urls": ["u1"], "migrated": "yes"},
       "d": {"title": "Bäcker", "company": "Ünal", "date": "2025-12-02", "score": 1},
       "odd": {"date": "2025-12-03", "level": ["a list"]}, "broken": "no job"}
text = json.dumps(old, indent=1, ensure_ascii=False)
paths.JOB_HISTORY_OLD.write_text(text, encoding="utf-8")
said = save({"a": job(0.9), "b": job(0.5)})
backup = paths.JOB_HISTORY_OLD.with_name("job_history.json.bak")
now = rows()
check("the old file moves in, and today's jobs join it", set(now) == {"a", "b", "d", "odd"}
      and "3 jobs" in said)
check("...with every field, also ones without a column", all(
    now[k][f] == v for k in ("a", "d") for f, v in old[k].items()))
check("...and the first score still wins", now["a"]["score"] == 0.4)
check("the old file is kept, unchanged, as a backup",
      backup.read_text(encoding="utf-8") == text and not paths.JOB_HISTORY_OLD.exists())
check("it moves once", save({}) == "")
paths.JOB_HISTORY_OLD.write_text(json.dumps(
    {"a": job(0.2, "2025-11-01"), "b": job(0.1, "2030-01-01")}))
save({})
check("a second old file only adds earlier days, and gets its own backup",
      rows()["a"]["score"] == 0.2 and rows()["b"]["score"] == 0.5
      and backup.read_text(encoding="utf-8") == text
      and backup.with_name("job_history.json.bak2").exists())
paths.JOB_HISTORY_OLD.write_text('{"a": {"title"')
said = save({"e": job(0.3)})
check("an unreadable old file is kept too, and said", "couldn't be read" in said
      and backup.with_name("job_history.json.bak3").exists() and "e" in rows())

# ---- trouble
paths.JOB_HISTORY.write_bytes(b"this is not a database, but it may be someone's file" * 40)
bad = paths.JOB_HISTORY.read_bytes()
paths.JOB_HISTORY_OLD.write_text(text, encoding="utf-8")
said = save({"a": job(0.9)})
check("a damaged file doesn't stop a ranking, and isn't overwritten",
      "Your list is not affected" in said and paths.JOB_HISTORY.read_bytes() == bad)
check("...and an old file waits until it can really move", paths.JOB_HISTORY_OLD.exists())
paths.JOB_HISTORY.unlink()
history._put = lambda db, key, new: real_put(db, key, new) if key != "d" else 1 / 0
try:
    save({})
except ZeroDivisionError:
    pass
check("a move cut off halfway leaves nothing half done", rows() == {}
      and paths.JOB_HISTORY_OLD.exists())
history._put = real_put
save({})
check("...and the next ranking finishes it", len(rows()) == 3)
shutil.rmtree(root, ignore_errors=True)
sample.done()
