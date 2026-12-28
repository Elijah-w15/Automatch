#!/usr/bin/env python3
"""edit.py - change your automatch config after setup, no full rerun:

    python3 edit.py

  1) scoring metrics    (add / remove / edit / replace, incl. weights)
  2) scoring settings   (how many jobs, threshold, wildcard, judge model)
  3) job search         (titles, location, radius, filters)
  4) Discord login      (token / user id)
  5) resume             (tagged resume + matching/embedding resume)
  6) bridge lists       (add / change / remove an extra list)
  7) config             (job sites, how long jobs stay hidden ...)

Prefer a window? python3 start.py --setup opens the setup with your answers in it.

Edits config/profile.yaml, config/resume*.txt and .env IN PLACE, keeping
everything you don't touch. The bot hot-reloads profile.yaml each !scrape, so
metric/search edits need NO restart; a Discord-login change DOES need a restart.
"""
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from core.text import clean_text, strip_contact  # noqa: E402
from core import profile  # noqa: E402
import setup            # noqa: E402  shared wizard + helpers (stdlib only)
import edit_metrics     # noqa: E402  the metrics editor

CONFIG_DIR = setup.HERE / "config"
RESUME_EMBED = CONFIG_DIR / "resume_embed.txt"   # matches core/paths.py
TAG = setup.MARKER                               # "<tag>"


# ============================================================ input helpers ==
def _prompt_path(label: str):
    """Ask for a file path (drag-drop pastes one). Returns Path, or None to
    cancel. Loops on a bad path so a typo never silently proceeds."""
    while True:
        p = input(f"  {label}\n  (drag the file here or type its path; "
                  "blank to cancel): ").strip().strip("'\"")
        if not p:
            return None
        src = Path(p).expanduser()
        if src.exists():
            return src
        print(f"  can't find {src}; try again, or blank to cancel")


def yn_more(question: str, more_text: str, default=None) -> bool:
    """y/n prompt that also takes !more (prints more_text, re-asks).
    default (True/False) is used on a blank answer; None = must answer."""
    while True:
        v = input(f"  {question} (y/n or !more): ").strip().lower()
        if v in ("!more", "more"):
            print(more_text)
            continue
        if v in ("y", "yes"):
            return True
        if v in ("n", "no"):
            return False
        if v == "" and default is not None:
            return default
        print("  please answer y, n, or !more")


# ====================================================== 2) JOB SEARCH ========
_METRICS_MARKER = "# ====== YOUR SCORING METRICS"


def _set_scalar(lines: list, key: str, value) -> None:
    """Replace `key: ...` in place, preserving any trailing inline # comment.
    If the key is absent (e.g. a profile written without a threshold line),
    insert it just before the metrics block, else append it."""
    for i, l in enumerate(lines):
        if re.match(rf"^{re.escape(key)}\s*:", l):
            m = re.search(r"(\s+#.*)$", l)
            lines[i] = f"{key}: {value}{m.group(1) if m else ''}"
            return
    for i, l in enumerate(lines):              # not found: insert before metrics
        if l.strip().startswith(_METRICS_MARKER):
            lines.insert(i, f"{key}: {value}")
            lines.insert(i + 1, "")
            return
    lines.append(f"{key}: {value}")


def _set_avoid(lines: list, text: str) -> None:
    """Replace the main list's disqualifying questions."""
    for i, l in enumerate(lines):
        if re.match(r"^avoid\s*:", l):
            j = i + 1
            while j < len(lines) and re.match(r"^\s+\S", lines[j]):
                j += 1
            del lines[i:j]
            break
    new = profile.avoid_lines(text, "", "your main list")
    at = next((i for i, l in enumerate(lines)
               if l.strip().startswith(_METRICS_MARKER)), len(lines))
    lines[at:at] = new + [""] * bool(new)


def _set_list(lines: list, key: str, items: list) -> None:
    """Replace `key:` + its `- ` children in place (or `key: []` when empty).
    If the key is absent, insert it before the metrics block, else append, so a
    hand-edited profile missing the key never silently no-ops."""
    children = [f"  - {setup.yv(x)}" for x in items]
    header = f"{key}:" if items else f"{key}: []"
    for i, l in enumerate(lines):
        if re.match(rf"^{re.escape(key)}\s*:", l):
            j = i + 1
            while j < len(lines) and re.match(r"^\s+-\s", lines[j]):
                j += 1
            lines[i:j] = [header] + children
            return
    for i, l in enumerate(lines):              # not found: insert before metrics
        if l.strip().startswith(_METRICS_MARKER):
            lines[i:i] = [header] + children + [""]
            return
    lines.extend([header] + children)


def edit_search() -> None:
    s = setup.step_search()        # reuse the wizard (prints its own header)
    setup.step_startup_site(s["prefer_startups"])
    lines = setup.PROFILE.read_text(encoding="utf-8").split("\n")
    _set_scalar(lines, "name", setup.yv(s["name"]) if s["name"] else "")
    _set_scalar(lines, "studied", setup.yv(s["studied"]) if s["studied"] else "")
    for key in ("prefer_my_field", "prefer_startups"):
        _set_scalar(lines, key, str(s[key]).lower())
    _set_list(lines, "avoid_degrees", s["avoid_degrees"])
    _set_list(lines, "boost_words", s["boost_words"])
    _set_list(lines, "lower_words", s["lower_words"])
    for key, answer, all_ in (("workplaces", "places", profile.PLACES),
                              ("job_types", "job_types", profile.JOB_TYPES)):
        _set_scalar(lines, key, f"[{', '.join(s[answer] or all_)}]")
    _set_scalar(lines, "skip_senior", str(s["skip_senior"]).lower())
    _set_list(lines, "search_terms", s["terms"])
    _set_scalar(lines, "country", setup.yv(s["country"]))
    _set_scalar(lines, "home", setup.yv(s["home"]) if s["home"] else "")
    _set_scalar(lines, "location", setup.yv(s["loc"]))
    _set_scalar(lines, "radius_miles", s["radius"])
    _set_scalar(lines, "distance_boost", str(s["distance_boost"]).lower())
    _set_scalar(lines, "distance_steps", s["distance_steps"])
    _set_scalar(lines, "max_listing_age_hours", s["age"])
    _set_scalar(lines, "max_jobs", s["cap"])
    _set_scalar(lines, "max_per_company", s["per_company"])
    _set_scalar(lines, "level", s["level"])
    _set_scalar(lines, "hide_far_levels", str(s["near"]).lower())
    _set_scalar(lines, "entry_only", str(s["entry_only"]).lower())
    _set_scalar(lines, "include_internships", str(s["interns"]).lower())
    _set_scalar(lines, "salary_only", str(s["salary_only"]).lower())
    _set_scalar(lines, "salary_min", s["salary"])
    _set_list(lines, "exclude", s["excludes"])
    setup.PROFILE.write_text("\n".join(lines), encoding="utf-8")
    print("\n  job search updated. applies on your next !scrape (no restart).")


# ============================================ 2b) THRESHOLD & WILDCARD =======
def edit_scoring() -> None:
    lines = setup.PROFILE.read_text(encoding="utf-8").split("\n")
    data = profile.answers("\n".join(lines))
    print("\n  ==== list size, threshold, wildcard & more " + "=" * 22)
    print(f"  current threshold: {data.get('threshold', 0)}   (min average score "
          "0-1 a job needs; 0 = show all)")
    print(f"  current wildcard:  {data.get('wildcard') or '(off)'}")
    print(f"  jobs shown a run:  {data.get('top_n') or profile.SHOW}")
    n = input("\n  how many jobs to show each run (blank = keep): ").strip()
    if n and profile.how_many(n):
        _set_scalar(lines, "top_n", profile.how_many(n))
        print(f"  now {profile.how_many(n)}.")
    elif n:
        print("  not a whole number; unchanged.")
    th = input("\n  new threshold 0-1 (blank = keep): ").strip()
    if th:
        try:
            if 0 <= float(th) <= 1:
                _set_scalar(lines, "threshold", th)
                print(f"  threshold set to {th}.")
            else:
                print("  must be between 0 and 1; threshold unchanged.")
        except ValueError:
            print("  not a number; threshold unchanged.")
    print("\n  disqualifying conditions: a question where yes = the job is not")
    print("  considered. separated by ; if you have more than one (example: Will I be")
    print("  working nights?)")
    print(f"  current: {data['avoid'] or '(none)'}")
    av = input("  new ones (blank = keep, 'off' = none): ").strip()
    if av:
        _set_avoid(lines, "" if av.lower() == "off" else av)
        print("  saved.")
    print("\n  the wildcard is one extra pick per run: the job that best matches")
    print("  a description you define, even if it scores below your top matches.")
    wc = input("  new wildcard description (blank = keep, 'off' = disable): ").strip()
    if wc.lower() == "off":
        _set_scalar(lines, "wildcard", "")
        print("  wildcard disabled.")
    elif wc:
        _set_scalar(lines, "wildcard", setup.yv(wc))
        print("  wildcard updated.")
    setup.PROFILE.write_text("\n".join(lines), encoding="utf-8")
    print("\n  saved. applies on your next !scrape (threshold re-ranks instantly;")
    print("  a wildcard or disqualifying change re-scores).")


# ============================================ 2c) SCORING MODEL ==============
def edit_model() -> None:
    have = setup._ollama_models()
    if have is None:
        print("\n  ollama isn't reachable from here, so I can't download/switch the")
        print("  model. start ollama first, or switch from Discord with `!model 1-4`")
        print("  (it downloads + switches in one step, inside the bot).")
        return
    setup.step_model(have)              # picker + writes the judge to config.yaml
    judge = setup.judge_model()
    if not setup._model_present(judge, have):
        setup._pull_model(judge)        # download the chosen judge now
    print("  saved. the bot picks it up on your next !scrape (no restart).")


# ============================================ 2) SCORING SETTINGS (group) ====
def edit_scoring_settings() -> None:
    while True:
        print("\n  scoring settings:")
        print("   1) list size, threshold, disqualifying conditions & wildcard")
        print("   2) judge model (which Ollama model scores jobs)")
        print("   3) back")
        c = input("  pick 1-3: ").strip().lower()
        if c in ("1", "threshold", "wildcard"):
            edit_scoring()
        elif c in ("2", "model"):
            edit_model()
        elif c in ("3", "back", "b", "q", ""):
            return
        else:
            print("  pick 1-3.")


# ====================================================== 3) DISCORD LOGIN =====
def _read_env() -> dict:
    out = {}
    if setup.ENV.exists():
        for line in setup.ENV.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, _, v = line.partition("=")
                out[k.strip()] = v.strip()
    return out


def edit_discord() -> None:
    cur = _read_env()

    def keep(label, key, secret=False):
        have = "set" if cur.get(key) else "not set"
        prompt = f"  {label} (currently {have}; blank = keep)"
        v = (setup.ask_secret(prompt) if secret else input(prompt + ": ").strip())
        return v or cur.get(key, "")

    print("\n  ==== Discord login (.env) " + "=" * 39)
    print("  blank keeps the current value. the token is in the Discord developer")
    print("  portal -> your app -> Bot.")
    token = keep("bot TOKEN (private)", "DISCORD_BOT_TOKEN", secret=True)
    uid = keep("your USER ID", "DISCORD_USER_ID")
    cid = keep("channel ID (blank if you DM the bot directly)",
               "DISCORD_CHANNEL_ID")
    setup._write_env({"DISCORD_BOT_TOKEN": token,
                      "DISCORD_USER_ID": uid, "DISCORD_CHANNEL_ID": cid})
    print("\n  saved to .env. RESTART the bot (run `automatch` again) so it logs")
    print("  in with the new credentials -- this one does NOT hot-reload.")


# ====================================================== 4) RESUME ============
TAG_MORE = (
    f"\n  the {TAG} is a placeholder you put on your resume's skills line. for\n"
    f"  every job, the bot swaps {TAG} for that job's keywords so your resume\n"
    "  clears ATS keyword filters. example skills line:\n"
    f"      skills: microsoft office, {TAG}, python, sql\n"
    "  a working example ships at docs/resume_tag.example.docx\n")

TAG_FORMAT_MORE = (
    f"\n  put the literal text {TAG} (angle brackets included) in your skills\n"
    "  line, then save as .txt or .docx. example:\n"
    f"      skills: excel, {TAG}, sql, tableau\n"
    "  see docs/resume_tag.example.docx for a full one.\n")

TAGLESS_MORE = (
    "\n  without a <tag>, scraping, scoring and matching all still work -- you\n"
    "  just don't get the per-job tailored resume the bot DMs you (it has no\n"
    "  place to inject each job's keywords). you can add a tagged resume later\n"
    "  by running this editor again.\n")

EMBED_MORE = (
    "\n  for MATCHING, the bot turns your resume into an embedding and compares\n"
    "  it to each posting. names, contact info and headers are noise.\n"
    "   - auto-strip (default): the bot removes your name + contact lines and\n"
    "     embeds the rest. nothing for you to do.\n"
    "   - custom: you upload a hand-trimmed resume (skills/experience only, no\n"
    "     name/contact/fluff). sometimes matches better. it is used ONLY for\n"
    "     matching; your real/tailored resume is untouched.\n")


def _upload_tagged() -> bool:
    while True:
        src = _prompt_path("path to your tagged resume (.txt or .docx)")
        if src is None:
            return False
        if src.suffix.lower() not in (".txt", ".md", ".docx", ""):
            print(f"  {src.suffix} won't work; use .txt or .docx")
            continue
        try:
            text = setup._read_resume(src)
        except Exception:
            print("  couldn't read that file. is it a normal .docx or .txt?")
            continue
        if TAG not in text:
            print(f"  no {TAG} recognized in that file.")
            if not yn_more("  try a different file?", TAG_FORMAT_MORE,
                           default=True):
                return False
            continue
        bad = setup.save_resume(src, True)
        if bad:
            print(f"  {bad}")
            continue
        print(f"  {TAG} recognized. saved.")
        return True


def _upload_plain(dest: Path, kind: str) -> bool:
    while True:
        src = _prompt_path(f"path to your {kind} resume (.txt or .docx)")
        if src is None:
            return False
        if src.suffix.lower() not in (".txt", ".md", ".docx", ""):
            print(f"  {src.suffix} won't work; use .txt or .docx")
            continue
        try:
            dest.write_text(setup._read_resume(src), encoding="utf-8")
        except Exception:
            print("  couldn't read that file. is it a normal .docx or .txt?")
            continue
        return True


def _embed_preview() -> str:
    if not setup.RESUME.exists():
        return ""
    stripped = clean_text(strip_contact(setup.RESUME.read_text(encoding="utf-8")))
    shown = stripped[:600] + (" ..." if len(stripped) > 600 else "")
    return ("\n  --- your resume AUTO-STRIPPED (what gets embedded today) ---\n  "
            + shown + "\n  "
            + "-" * 58 + "\n")


def edit_resume() -> None:
    print("\n  ==== resume " + "=" * 53)
    # ---- Q1: tagged or tagless ----
    saved = False
    while not saved:
        v = input("\n  use a <tag> resume? (y / n / !more): ").strip().lower()
        if v in ("!more", "more"):
            print(TAG_MORE)
        elif v in ("y", "yes"):
            if _upload_tagged():
                saved = True
            else:
                print("  cancelled; resume unchanged.")
                return
        elif v in ("n", "no"):
            if yn_more("run tagless? you lose the bot's per-job resume builder "
                       "(matching + scoring still work)", TAGLESS_MORE,
                       default=False):
                if _upload_plain(setup.RESUME, "tagless"):
                    print("  saved (tagless).")
                    saved = True
                else:
                    print("  cancelled; resume unchanged.")
                    return
            # else: loop back to the tag question
        else:
            print("  please answer y, n, or !more")
    # ---- Q2: embedding/matching resume ----
    while True:
        v = input("\n  matching resume: (a)uto-strip [default], (c)ustom "
                  "upload, or !more: ").strip().lower()
        if v in ("!more", "more"):
            print(EMBED_MORE + _embed_preview())
        elif v in ("a", "auto", "autostrip", "", "default"):
            if RESUME_EMBED.exists():
                RESUME_EMBED.unlink()
            print("  using auto-strip for matching. done.")
            return
        elif v in ("c", "custom", "s", "stripped"):
            if _upload_plain(RESUME_EMBED, "custom matching"):
                print("  saved. matching uses it; re-scores on next !scrape.")
            return
        else:
            print("  please answer a, c, or !more")


# ====================================================== 6) BRIDGE LISTS ======
def edit_bridges() -> None:
    while True:
        text = setup.PROFILE.read_text(encoding="utf-8")
        a = profile.answers(text)
        lists, where = a["bridges"], profile.country(a["country"]) or "USA"

        def save():
            profile.save(setup.PROFILE, profile.replace_lanes(text, lists))
            print("  (saved to config/profile.yaml; applies on your next run)")
        print("\n  ==== bridge lists " + "=" * 47)
        for i, b in enumerate(lists, 1):
            print(f"   {i}) {b['name']}: {', '.join(b['terms'])}")
        if not lists:
            print("   (none yet)")
        c = input("\n  a = add a list, a number = change that one, "
                  "enter = back: ").strip().lower()
        if c in ("", "q", "back", "b"):
            return
        if c in ("a", "add"):
            lists.append(setup.collect_bridge({b["name"] for b in lists}, where,
                                              a["metrics"], a["terms"],
                                              setup.RESUME_TEMPLATE.exists(),
                                              a["radius"] if a["home"] else 0))
            save()
            continue
        if not c.isdigit() or not 1 <= int(c) <= len(lists):
            print("  type a, a number from the list, or press enter.")
            continue
        b = lists[int(c) - 1]
        print(f"\n  '{b['name']}':  1) its questions   2) job titles   "
              "3) pay floor   4) remove it\n   5) how many jobs it shows (now "
              f"{b['top_n']})   6) a custom resume for each job "
              f"(now {'on' if b['builder'] else 'off'}; needs the Discord bot)\n"
              f"   7) the one skill on this list's resume (now {b['tag'] or 'none'})")
        what = input("  pick 1-7 (enter = back): ").strip()
        b["changed"] = True
        if what == "1":
            def keep(metrics):
                b["metrics"] = metrics
                save()
            edit_metrics.edit_loop(b["metrics"], keep)
        elif what == "2":
            terms = setup._listify(input(
                f"  job titles (now: {', '.join(b['terms'])}; blank = keep): "))
            b["terms"] = terms or b["terms"]
            save()
        elif what == "3":
            try:
                pay = profile.read_pay(input(
                    f"  lowest pay in {profile.currency(where)} (now: "
                    f"{b['salary'] or 'no minimum'}; blank = no minimum): "), None, where)
            except profile.PayProblem as e:
                print(f"  {e} nothing changed.")
                continue
            b["salary"] = profile.pay_setting(pay)
            save()
        elif what == "5":
            n = profile.how_many(input("  how many (a number, or all): "), every=True)
            if not n:
                print("  not a whole number; nothing changed.")
                continue
            b["top_n"] = n
            save()
        elif what == "6":
            b["builder"] = not b["builder"]
            print(f"  now {'on' if b['builder'] else 'off'}.")
            save()
        elif what == "7":
            b["tag"] = setup.ask_tag()
            save()
        elif what == "4" and setup.ask_yn(f"  remove '{b['name']}'?", "n"):
            lists.remove(b)
            save()


# ============================================================ menu ===========
def edit_config() -> None:
    """The settings the setup window has on its Config page."""
    c = setup.read_config()
    print("\n  ==== config " + "=" * 53)
    print("  blank keeps the current value.")
    names = [k for k, _ in setup.BOARDS]
    while True:
        v = input(f"  job sites to search, comma separated, from {', '.join(names)} "
                  f"(currently {', '.join(c['sites']) or 'none'}): ").strip().lower()
        picked = [x.strip() for x in v.split(",") if x.strip()]
        if all(x in names for x in picked):
            break
        print(f"  only these: {', '.join(names)}")
    if picked:
        c["sites"] = [k for k in names if k in picked]
    for key, what, least, most in (
            ("match", "weight of your resume's cosine similarity (how alike your resume and "
             "a job\n  description are), 1 = the same as a question with weight 1, 0 = not "
             "used", 0, 10),
            ("days", "days a job you were shown stays hidden, 0 = not hidden", 0, 999),
            ("wait", "minutes the bot waits for your answer", 1, 999),
            ("skills", "skills to suggest per job", 1, 10),
            ("limit", "skill length limit: the longest skill, spaces included, that fits "
             "your\n  resume's skills line without starting a new one", 5, 80)):
        while True:
            v = input(f"  {what} (currently {c[key]}): ").strip()
            if not v:
                break
            try:
                n = float(v)
            except ValueError:
                n = -1
            if least <= n <= most and (key == "match" or n == int(n)):
                c[key] = f"{n:g}" if key == "match" else int(n)
                break
            print(f"  a {'' if key == 'match' else 'whole '}number from {least} to {most}")
    for key, what in (
            ("postdocs", "include postdoctoral positions? they need a PhD"),
            ("note", "write a short note for each Work at a Startup job? (the wording is\n"
                     "  in config/note_template.txt)"),
            ("note_company", "...and let Ollama say in it what the company does?")):
        if key != "note_company" or c["note"]:
            c[key] = setup.ask_yn(f"\n  {what}", "y" if c[key] else "n")
    c["boosts"] = dict(c["boosts"])
    if setup.ask_yn("\n  change the boost values, how much each preference moves a job's "
                    "score?", "n"):
        print("  a job's score runs from 0 to 1. when a line is true for a job, its number\n"
              "  is added to that score.")
        mine = profile.answers(setup.PROFILE.read_text(encoding="utf-8"))
        for group, lists, about, on, rows in setup.boost_rows(mine, c["boosts"]):
            print(f"\n  {group} ({lists.lower()}): {about if on else setup.BOOST_OFF}")
            for key, says in rows:
                while True:
                    v = input(f"  {says} (currently "
                              f"{profile.score_change(c['boosts'][key])}): ").strip()
                    n = setup.read_boost(v) if v else c["boosts"][key]
                    if n is not None:
                        c["boosts"][key] = n
                        break
                    print("  a number from -1 to 1, like 0.1")
    setup.write_config(c)
    print("  saved. `!tag` in Discord shows and removes your stored skills.")


def main() -> None:
    if not setup.PROFILE.exists():
        print("  no config/profile.yaml yet. run setup first:  python3 setup.py")
        sys.exit(1)
    setup._yn_taught = True            # not a first-timer; plain (y/n) prompts
    print("=" * 66)
    print("  automatch editor: change your config without redoing setup")
    print("=" * 66)
    while True:
        print("\n  what do you want to change?")
        print("   1) scoring metrics    (add / remove / edit / replace, incl. weights)")
        print("   2) scoring settings   (how many jobs, threshold, wildcard, "
              "judge model)")
        print("   3) job search         (titles, location, radius, filters)")
        print("   4) Discord login      (token / user id)")
        print("   5) resume             (tagged resume + matching resume)")
        print("   6) bridge lists       (add / change / remove an extra list)")
        print("   7) config             (job sites, how long jobs stay hidden ...)")
        print("   8) quit")
        choice = input("\n  pick 1-8: ").strip().lower()
        if choice in ("1", "metrics"):
            edit_metrics.run_editor()
        elif choice in ("2", "scoring", "threshold", "wildcard", "model"):
            edit_scoring_settings()
        elif choice in ("3", "search"):
            edit_search()
        elif choice in ("4", "discord"):
            edit_discord()
        elif choice in ("5", "resume"):
            edit_resume()
        elif choice in ("6", "bridge", "lists"):
            edit_bridges()
        elif choice in ("7", "config"):
            edit_config()
        elif choice in ("8", "q", "quit", "exit", ""):
            break
        else:
            print("  pick a number 1-8.")
    print("\n  done.")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\n  cancelled; no further changes written.")
        sys.exit(1)
