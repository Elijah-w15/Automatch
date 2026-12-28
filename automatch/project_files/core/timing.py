"""Scrape troubleshooting: where the run's time went, and why.

Read-only instrumentation. Nothing here changes WHAT gets scraped; every
source just reports into one shared tally, and main.py/bot.py print a summary
when the scrape finishes. Every line starts with "[time]" so a long log can be
cut down to just this with:  grep '\\[time\\]'

A source's time splits three ways, and they have different fixes:
  waiting on the site  the requests themselves (slow site, deep paging)
  delay sleeps         request_delay_seconds between requests: OUR choice,
                       so it scales with how many requests we make
  backoff sleeps       retries after throttling / network errors: the site
                       pushing back
"""
from __future__ import annotations

import contextlib
import json
import re
import sys
import threading
import time
import traceback

_slept = {"delay": 0.0, "backoff": 0.0}
_counts: dict[str, int] = {}
_rows: list[dict] = []
_cur: dict | None = None
_run_t0: float | None = None


def fmt(sec: float) -> str:
    sec = max(0.0, float(sec))
    if sec < 60:
        return f"{sec:.1f}s"
    m, s = divmod(int(round(sec)), 60)
    return f"{m}m{s:02d}s"


def sleep(seconds, why: str = "delay") -> None:
    """time.sleep that remembers how long, and why (delay | backoff)."""
    if seconds and seconds > 0:
        time.sleep(seconds)
        _slept[why] = _slept.get(why, 0.0) + seconds


def count(key: str, n: int = 1) -> None:
    """Tally an event (requests, retries, ...) against the current source."""
    _counts[key] = _counts.get(key, 0) + n


def note(msg: str) -> None:
    print(f"[time] {msg}", flush=True)


def phase(label: str, t0: float, extra: str = "") -> float:
    """Print how long a step took since t0; returns now for chaining."""
    now = time.monotonic()
    note(f"{label}: {fmt(now - t0)}" + (f"  ({extra})" if extra else ""))
    return now


def reset() -> None:
    global _cur, _run_t0
    _slept.update(delay=0.0, backoff=0.0)
    _counts.clear()
    _rows.clear()
    _cur = None
    _run_t0 = time.monotonic()


def start(name: str) -> None:
    global _cur
    if _run_t0 is None:
        reset()
    _cur = {"name": name, "t0": time.monotonic(),
            "slept": dict(_slept), "counts": dict(_counts)}
    note(f"--- {name} starting ---")


def stop(new: int) -> None:
    """Close the current source and print its one-line breakdown."""
    global _cur
    if not _cur:
        return
    secs = time.monotonic() - _cur["t0"]
    delay = _slept["delay"] - _cur["slept"].get("delay", 0.0)
    backoff = _slept["backoff"] - _cur["slept"].get("backoff", 0.0)
    counts = {k: v - _cur["counts"].get(k, 0) for k, v in _counts.items()
              if v - _cur["counts"].get(k, 0)}
    row = {"name": _cur["name"], "secs": secs, "delay": delay,
           "backoff": backoff, "new": int(new or 0), "counts": counts}
    _rows.append(row)
    _cur = None
    note(f"--- {row['name']} done in {fmt(secs)}: {_split(row)} ---")


def _split(r: dict) -> str:
    wait = max(0.0, r["secs"] - r["delay"] - r["backoff"])
    bits = [f"{fmt(wait)} waiting on the site",
            f"{fmt(r['delay'])} delay sleeps"]
    if r["backoff"]:
        bits.append(f"{fmt(r['backoff'])} BACKOFF (throttled/retrying)")
    bits.append(f"{r['new']} new")
    for k, v in sorted(r["counts"].items()):
        bits.append(f"{v} {k}")
    return ", ".join(bits)


def summary() -> None:
    """The end-of-scrape table plus a plain-English read of it."""
    if not _rows:
        return
    total = sum(r["secs"] for r in _rows) or 1e-9
    note("=" * 64)
    note(f"SCRAPE TIME BREAKDOWN (total {fmt(total)})")
    for r in sorted(_rows, key=lambda r: -r["secs"]):
        per = (f"{fmt(r['secs'] / r['new'])}/new job" if r["new"]
               else "no new jobs")
        note(f"  {r['name']:<10} {fmt(r['secs']):>7} "
             f"{100 * r['secs'] / total:4.0f}%  {per}")
        note(f"  {'':<10} {_split(r)}")

    # why: point at the single most likely cause for the slowest source
    worst = max(_rows, key=lambda r: r["secs"])
    note("WHY:")
    note(f"  slowest source: {worst['name']} "
         f"({100 * worst['secs'] / total:.0f}% of the scrape)")
    if worst["backoff"] > 0.1 * worst["secs"]:
        note("  -> it spent real time in BACKOFF: the site is throttling. "
             "Raise that source's request_delay_seconds.")
    elif worst["delay"] > 0.4 * worst["secs"]:
        reqs = worst["counts"].get("requests", 0)
        between = f"between {reqs} requests" if reqs else "between requests"
        note(f"  -> mostly our own delay sleeps {between}. "
             "Time grows with the number of search terms x pages (and new "
             "jobs to hydrate), not with the site being slow.")
    else:
        note("  -> mostly waiting on the site itself (big/deep result pages "
             "or a slow board). See its per-term [time] lines above.")
    for r in _rows:
        if r["new"] == 0 and r["secs"] > 60:
            note(f"  -> {r['name']} took {fmt(r['secs'])} and found nothing "
                 "new: all cost, no yield this run.")
    note("=" * 64)


# ---------------------------------------------------------------------------
# Scoring troubleshooting: where each judgment's time went.
#
# Ollama reports, per call, how long it spent LOADING the model, READING the
# prompt and WRITING the answer. A healthy run loads the judge once. A run
# that reloads it for every job looks identical from the outside (jobs just
# take longer), which is how 43 minutes of reloading hid inside the 11-13 run.
# ---------------------------------------------------------------------------
LOAD_IS_RELOAD = 1.0   # seconds; a warm call reports a few milliseconds

_llm = {"calls": 0, "wall": 0.0, "load": 0.0, "read": 0.0, "write": 0.0,
        "loads": 0, "tok_in": 0, "tok_out": 0, "embeds": 0, "embed_wall": 0.0,
        "resets": 0, "reset_wall": 0.0, "reset_load": 0.0, "unloads": 0}
_last_run: dict = {}


def llm(path: str, wall: float, data: dict, kind: str = "judge") -> None:
    """Record one Ollama call (score.py's _post reports every one here).
    kind "reset" is score.py's clean-slate call before a judgment: it is not a
    judgment, but it is where a model load lands when there is one."""
    if "embed" in path:
        _llm["embeds"] += 1
        _llm["embed_wall"] += wall
        return
    if kind == "unload":                # score.py's FRESH_TOKENS: a load on purpose
        _llm["unloads"] += 1
        return
    load = (data.get("load_duration") or 0) / 1e9
    if kind == "reset":
        _llm["resets"] += 1
        _llm["reset_wall"] += max(0.0, wall - load)
        _llm["reset_load"] += load      # also in "load", shown on that line
        _llm["load"] += load
        _llm["loads"] += load >= LOAD_IS_RELOAD
        return
    _llm["calls"] += 1
    _llm["wall"] += wall
    _llm["load"] += load
    _llm["read"] += (data.get("prompt_eval_duration") or 0) / 1e9
    _llm["write"] += (data.get("eval_duration") or 0) / 1e9
    _llm["tok_in"] += int(data.get("prompt_eval_count") or 0)
    _llm["tok_out"] += int(data.get("eval_count") or 0)
    if load >= LOAD_IS_RELOAD:
        _llm["loads"] += 1


def llm_mark() -> dict:
    return dict(_llm)


def llm_since(mark: dict) -> dict:
    return {k: v - mark.get(k, 0) for k, v in _llm.items()}


def job_split(secs: float, d: dict) -> str:
    """'14.2s: load 4.1 read 1.2 write 7.5 other 1.4' for one job's calls."""
    other = max(0.0, secs - d["load"] - d["read"] - d["write"])
    return (f"{secs:.1f}s: load {d['load']:.1f} read {d['read']:.1f} "
            f"write {d['write']:.1f} other {other:.1f}")


def scoring_summary(secs: float, judged: int, queued: int, mark: dict,
                    company_secs: float = 0.0, gpu: str = "") -> None:
    """The end-of-scoring table plus a plain-English read of it."""
    d = llm_since(mark)
    _last_run["scoring"] = {
        "secs": round(secs, 1), "judged": judged, "queued": queued,
        "company_secs": round(company_secs, 1), "gpu": gpu,
        **{k: (round(v, 1) if isinstance(v, float) else v)
           for k, v in d.items()}}
    if not judged and not d["calls"]:
        return
    total = secs or 1e-9

    def pct(x: float) -> str:
        return f"{100 * x / total:3.0f}%"
    note("=" * 64)
    note(f"SCORING TIME BREAKDOWN (total {fmt(secs)}, {judged} judged of "
         f"{queued} queued"
         + (f", {fmt(secs / judged)} per judged job)" if judged else ")"))
    if company_secs:
        note(f"  company background   {fmt(company_secs):>8} {pct(company_secs)}")
    judge_all = d["wall"] + d["reset_wall"] + d["reset_load"]
    note(f"  AI judge calls       {fmt(judge_all):>8} {pct(judge_all)}  "
         f"{d['calls']} calls")
    note(f"     loading the model {fmt(d['load']):>8} {pct(d['load'])}  "
         f"{d['loads']} loads (a healthy run has 1 or 2"
         + (f", plus {d['unloads']} to free memory)" if d["unloads"] else ")"))
    if d["calls"]:
        note(f"     reading postings  {fmt(d['read']):>8} {pct(d['read'])}  "
             f"{d['tok_in'] // d['calls']} tokens per call")
        speed = (f", {d['tok_out'] / d['write']:.0f} tokens/s"
                 if d["write"] else "")
        note(f"     writing answers   {fmt(d['write']):>8} {pct(d['write'])}  "
             f"{d['tok_out'] // d['calls']} tokens per call{speed}")
    if d["resets"]:
        note(f"     clean-slate calls {fmt(d['reset_wall']):>8} "
             f"{pct(d['reset_wall'])}  {d['resets']} calls (they keep a "
             "score from depending on the job before it)")
    if d["embeds"]:
        note(f"  resume-match calls   {fmt(d['embed_wall']):>8} "
             f"{pct(d['embed_wall'])}  {d['embeds']} calls, "
             f"{d['embed_wall'] / d['embeds']:.2f}s each (warm is about 0.1s)")
    if gpu:
        note(f"  {gpu}")
    note("WHY:")
    if d["loads"] - d["unloads"] > max(3, 0.05 * d["calls"]):
        note(f"  -> the judge model was LOADED {d['loads']} times for "
             f"{d['calls']} calls. It should load once and stay loaded; the "
             f"reloading cost {fmt(d['load'])} ({pct(d['load']).strip()} of "
             "scoring).")
    elif "% on the GPU" in gpu and "100% on the GPU" not in gpu:
        note("  -> the judge does not fit on the graphics card, so part of it "
             "runs on the CPU, which is several times slower.")
    elif d["write"] >= max(d["read"], d["load"]):
        note("  -> mostly the model writing its answers. Time grows with the "
             "number of jobs judged, not with anything being broken.")
    else:
        note("  -> mostly the model reading prompts. Time grows with the "
             "number of jobs judged x how long each posting is.")
    if d["embeds"] and d["embed_wall"] / d["embeds"] > 0.3:
        note("  -> the resume-match model is being reloaded too "
             f"({d['embed_wall'] / d['embeds']:.2f}s per call).")
    note("=" * 64)


# ---------------------------------------------------------------------------
# Run log: every line of a run, with the time, kept on disk.
#
# `docker logs` is the only other record and it is deleted the moment the bot
# container is replaced (every `automatch` relaunch), so a slow or broken run
# could only be diagnosed if nobody had restarted anything since.
# ---------------------------------------------------------------------------
KEEP_LOG_DAYS = 14
_active = False


class _Stamped:
    """stdout for the length of one run. The terminal gets HH:MM:SS in front
    of every line; the log file gets the same lines with the date. A progress
    bar redrawn with \\r reaches the file once, in its final state."""

    def __init__(self, stream, fh):
        self.stream, self.fh = stream, fh
        self.fresh = True          # the next character starts a line
        self.pending = ""          # the current line, for the file
        self.when = ""
        self.lock = threading.Lock()

    def write(self, text):
        if not text:
            return 0
        with self.lock:
            out = []
            for part in re.split(r"(\n|\r)", text):
                if not part:
                    continue
                if part == "\r":
                    out.append(part)
                    self.fresh, self.pending = True, ""
                elif part == "\n":
                    out.append(part)
                    line = (f"{self.when} {self.pending}" if self.pending
                            else "")
                    self.fh.write(line + "\n")
                    self.fresh, self.pending = True, ""
                else:
                    if self.fresh:
                        self.when = time.strftime("%Y-%m-%d %H:%M:%S")
                        out.append(self.when[11:] + " ")
                        self.fresh = False
                    out.append(part)
                    self.pending += part
            self.stream.write("".join(out))
        return len(text)

    def flush(self):
        self.stream.flush()
        self.fh.flush()

    def __getattr__(self, name):          # isatty, encoding, fileno, ...
        return getattr(self.stream, name)


@contextlib.contextmanager
def run_log(folder, what: str = "run"):
    """Stamp and save everything printed inside the block.

    output/logs/<what>-YYYY-MM-DD-HHMM.log   the full output, a time per line
    output/logs/runs.jsonl                   one line per run: the numbers from
                                             both breakdowns, so runs can be
                                             compared without reading logs
    A run that dies leaves its traceback at the bottom of its log."""
    global _active
    if _active:                    # already inside one: nothing to add
        yield None
        return
    try:
        folder.mkdir(parents=True, exist_ok=True)
        cutoff = time.time() - KEEP_LOG_DAYS * 86400
        for old in folder.glob("*.log"):
            if old.stat().st_mtime < cutoff:
                old.unlink()
        path = folder / f"{what}-{time.strftime('%Y-%m-%d-%H%M')}.log"
        fh = path.open("a", buffering=1)
    except OSError as e:           # a read-only output/ must not stop a run
        print(f"[time] no run log this time ({e})", flush=True)
        yield None
        return
    _active = True
    _last_run.clear()
    started, t0 = time.strftime("%Y-%m-%d %H:%M:%S"), time.monotonic()
    real = sys.stdout
    sys.stdout = _Stamped(real, fh)
    ended = "ok"
    try:
        print(f"[time] run log: output/logs/{path.name}", flush=True)
        yield path
    except BaseException as e:
        ended = type(e).__name__
        fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} RUN ENDED EARLY: "
                 f"{ended}\n{traceback.format_exc()}\n")
        raise
    finally:
        sys.stdout.flush()
        sys.stdout = real
        _active = False
        secs = time.monotonic() - t0
        fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [time] whole run: "
                 f"{fmt(secs)} ({ended})\n")
        fh.close()
        try:
            with (folder / "runs.jsonl").open("a") as f:
                f.write(json.dumps({
                    "started": started, "what": what, "ended": ended,
                    "secs": round(secs, 1), "log": path.name,
                    "sources": [{k: (round(v, 1) if isinstance(v, float) else v)
                                 for k, v in r.items()} for r in _rows],
                    "scoring": _last_run.get("scoring")}) + "\n")
        except OSError:
            pass
