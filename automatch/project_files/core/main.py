"""automatch CLI.

  python -m core run            scrape -> score -> rank
  python -m core run -r 5       quick test (5 results per search term;
                                -r only affects the scrape step)
  python -m core score-only     score unscored jobs, then rank
  python -m core bot            the Discord resume-builder (advanced)
  python -m core rank-only      re-rank what's already scored (instant;
                                use after changing level prefs/threshold)
"""
from __future__ import annotations

import argparse
import re

import yaml

from . import (degree, lanes, paths, pipeline, profile, rank, score, tailor, timing,
               workplace)

def load_yaml(p):
    return yaml.safe_load(p.read_text())


PROFILE_FIELDS = {"search_terms", "location", "radius_miles", "max_jobs",
                  "max_per_company",
                  "max_listing_age_hours", "level", "hide_far_levels",
                  "entry_only", "include_internships", "salary_only", "salary_min", "exclude",
                  "threshold", "wildcard", "vectors", "lanes", "home", "distance_boost",
                  "distance_steps",
                  "name", "country", "top_n", "studied", "prefer_my_field",
                  "avoid_degrees", "prefer_startups", "boost_words", "avoid",
                  "workplaces", "job_types", "skip_senior", "lower_words"}


def _die(msg: str):
    raise SystemExit(f"config/profile.yaml problem: {msg}")


def _money(v, key):
    """Any way of writing pay (60000, '60,000', '$60k', '27/hr') as a yearly
    float."""
    if v in (None, ""):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(profile.yearly(v) or 0)
    except ValueError:
        _die(f"{key}: '{v}'; use a year's pay like 60000 or 60k, or an hour's "
             "like 27/hr")


def _avoid(raw, where: str) -> dict:
    """The disqualifying questions of a list, checked: {name: question}."""
    if not isinstance(raw, dict):
        _die(f"{where}: should be 'name: question' lines "
             "(nights: Will I be working nights?)")
    out = {}
    for k, q in raw.items():
        k, q = str(k).strip().lower(), str(q or "").strip()
        if not re.fullmatch(r"[a-z][a-z0-9_]*", k) or not q:
            _die(f"{where}: '{k}' needs a name of lowercase letters, "
                 "digits or _ and a question")
        out[k] = q
    return out


def _level(body: dict, where: str = "") -> tuple[str, bool]:
    """(level, hide the far ones?) from a profile or a bridge list."""
    level = body.get("level")
    if isinstance(level, list):
        if len(level) != 1:
            _die(f"{where}level: pick ONE, the level closest to yours")
        level = level[0]
    try:
        return profile.read_level(level, body.get("hide_far_levels"))
    except ValueError as e:
        _die(f"{where}level: {e}; use one of "
             + ", ".join(key for key, *_ in profile.LEVELS))


def apply_profile(cfg: dict) -> dict:
    """Overlay config/profile.yaml (the one file users edit) onto cfg.
    Blank/missing fields keep config.yaml defaults; human-typed values are
    normalized; anything unusable dies HERE with a plain message instead of
    crashing (or silently misfiltering) deep in the pipeline."""
    # numbers written in config.yaml win; `auto` follows the level you picked
    auto_levels = not isinstance(cfg["score"].get("level_adjust"), dict)
    if auto_levels:
        cfg["score"]["level_adjust"] = profile.level_boosts("")
    # the same for startups and your field of study: `auto` follows your profile
    sc, b = cfg["score"], profile.boosts()
    sc["skip_postdocs"] = not profile.is_yes(sc.get("include_postdocs"))
    auto_startups = str(sc.get("startup_boost")).strip().lower() in ("auto", "none", "")
    if auto_startups:
        sc["startup_boost"] = 0.0
    auto_sizes = not isinstance(sc.get("size_boost"), list)
    if auto_sizes:
        sc["size_boost"] = []
    mine = sc["main_only"] = {}             # what bridge lists don't take over
    auto_distance = not isinstance(sc.get("distance_adjust"), list)
    if auto_distance:
        sc["distance_adjust"] = []
    auto_field = not isinstance(sc.get("major_adjust"), dict)
    if auto_field:
        sc["major_adjust"] = {}
    if not paths.PROFILE.exists():
        return cfg
    try:
        prof = load_yaml(paths.PROFILE)
    except yaml.YAMLError as e:
        _die(f"not valid YAML. {e}")
    if prof is None:
        return cfg
    if not isinstance(prof, dict):
        _die("expected 'field: value' lines, not a list or bare text")
    for k in prof:
        if k not in PROFILE_FIELDS:
            print(f"  ! ignoring unknown profile.yaml field '{k}'", flush=True)

    terms = prof.get("search_terms")
    if isinstance(terms, str):              # forgot the list dash -> one term
        terms = [terms]
    if terms:
        cfg["scrape"]["search_terms"] = [str(t) for t in terms]
        if any(map(profile.is_postdoc, terms)):     # you search for them yourself
            sc["skip_postdocs"] = False
    if prof.get("location") not in (None, ""):
        cfg["scrape"]["location"] = str(prof["location"])
    if prof.get("home") not in (None, "") and \
            profile.country(prof.get("country") or "USA") == "USA":
        cfg["score"]["home"] = str(prof["home"])
    # your first name: the AI uses it when it reasons about your day in a job
    if prof.get("name") not in (None, ""):
        cfg["score"]["name"] = str(prof["name"]).strip()
    # the country Indeed searches (JobSpy's names: USA, Canada, UK, ...). Built
    # In only lists US jobs and skips itself anywhere else (sources/builtin.py)
    if prof.get("country") not in (None, ""):
        cfg["scrape"]["country_indeed"] = str(prof["country"]).strip()
    for pk, ck in (("radius_miles", "radius_miles"), ("max_jobs", "max_jobs"),
                   ("max_listing_age_hours", "hours_old")):
        if prof.get(pk) not in (None, ""):
            try:
                cfg["scrape"][ck] = int(prof[pk])
            except (TypeError, ValueError):
                _die(f"{pk}: '{prof[pk]}'; use a plain number")

    # farther than you would go is discarded, unless you wrote your own table
    sc["max_miles"] = cfg["scrape"]["radius_miles"] if auto_distance else None
    if auto_distance and profile.is_yes(prof.get("distance_boost")):
        try:
            steps = profile.distance_steps(prof.get("distance_steps"))
        except ValueError as e:
            _die(f"distance_steps: {e}")
        sc["near_steps"] = steps
        sc["distance_adjust"] = profile.distance_bands(cfg["scrape"]["radius_miles"], steps)

    # blank or 0 = no limit, also when config.yaml still names a number
    if "max_jobs" in prof and prof["max_jobs"] in (None, ""):
        cfg["scrape"]["max_jobs"] = None
    cfg["scrape"]["max_jobs"] = cfg["scrape"].get("max_jobs") or None

    if "max_per_company" in prof:           # blank or 0 = no limit here too
        try:
            sc["max_per_company"] = int(prof["max_per_company"] or 0)
        except (TypeError, ValueError):
            _die(f"max_per_company: '{prof['max_per_company']}'; use a plain number")

    level, hide = _level(prof)
    interns = cfg["score"]["internships"] = profile.wants_interns(prof)
    if auto_levels:
        cfg["score"]["level_adjust"] = profile.level_boosts(level, interns)
    if hide:
        cfg["score"]["level_filter"] = profile.near_levels(level, interns)
    cfg["score"]["entry_only"] = profile.is_yes(prof.get("entry_only"))
    if cfg["score"]["entry_only"] and level not in ("", "entry"):
        _die(f"entry_only only goes with `level: entry`, and yours is '{level}'")
    # on unless it says no, and only for someone looking below a senior job
    sc["skip_senior"] = level in profile.JUNIOR and profile.is_yes(
        prof.get("skip_senior", True))
    sc["own_title_words"] = [] if level in ("", "level 4", "senior") else \
        score.own_title_words(terms)
    # a bridge list is another kind of job: these three are about the main one
    mine["skip_senior"] = False
    for key, all_ in (("workplaces", workplace.PLACES), ("job_types", profile.JOB_TYPES)):
        sc[key], mine[key] = profile.some_of(prof.get(key), all_), []
    cfg["score"]["salary_only"] = profile.is_yes(prof.get("salary_only"))

    if profile.is_yes(prof.get("prefer_startups")):
        if auto_startups:
            sc["startup_boost"], mine["startup_boost"] = \
                b["size_unknown_startup"], 0.0
        if auto_sizes:
            sc["size_boost"] = profile.size_boost(b)
            mine["size_boost"] = []
    prefers, away = profile.is_yes(prof.get("prefer_my_field")), prof.get("avoid_degrees")
    if auto_field and (prefers or away):
        sc["major_adjust"] = degree.for_study(prof.get("studied"), away, prefers,
                                               b["your_degree"], b["avoided_degree"])
        mine["major_adjust"] = {}           # a bridge list is another line of work
    if prof.get("avoid") is not None:
        sc["avoid"], mine["avoid"] = _avoid(prof["avoid"], "avoid"), {}
    boost = prof.get("boost_words") or []
    # beside config.yaml's posting_adjust, whose own numbers win
    sc["posting_adjust"] = {
        **{w.strip(): b["boost_word"] for w in map(str, boost.split(",") if isinstance(
            boost, str) else boost) if w.strip()}, **(sc.get("posting_adjust") or {})}

    # words that move a job down when they are in its title. The same table as
    # config.yaml's title_adjust, whose own numbers win
    sc["title_adjust"] = {**{w: b["lower_word"] for w in profile.as_list(
        prof.get("lower_words"))}, **(sc.get("title_adjust") or {})}

    val = _money(prof.get("salary_min"), "salary_min")
    if val is not None:
        cfg["score"]["salary_min"] = val

    wc = prof.get("wildcard")
    if wc not in (None, ""):
        cfg["score"]["wildcard"] = str(wc).strip()

    th = _threshold(prof.get("threshold"), "threshold")
    if th is not None:
        cfg["score"]["threshold"] = th

    if prof.get("top_n") not in (None, ""):     # settings.build_top_n reads it too
        cfg["score"]["top_n"] = profile.how_many(prof["top_n"])
        if not cfg["score"]["top_n"]:
            _die(f"top_n: '{prof['top_n']}'; use a plain number, like 15")

    excl = prof.get("exclude")
    if isinstance(excl, str):               # 'construction, gambling'
        excl = excl.split(",")
    if excl:
        excl = [re.sub(r"^and\s+", "", str(x).strip(), flags=re.I)
                .strip("'\"").strip().lower() for x in excl]
        cfg["scrape"]["exclude"] = [x for x in excl if x]

    vecs = prof.get("vectors")
    if vecs is not None:
        _check_vectors(vecs, "vectors")
        cfg["vectors"] = vecs

    # LANES (lanes.py): extra top lists, each with its own title words, resume
    # and metrics. Parsed last because a lane's search terms are appended to
    # the main ones set above, and its vectors default to the main ones.
    spec = prof.get("lanes")
    if spec not in (None, "", {}, []):
        if not isinstance(spec, dict):
            _die("lanes: should be named blocks, e.g.\n"
                 "  lanes:\n    kitchen:\n      search_terms: [Prep Cook]"
                 "\n      tag_words: auto")
        main_terms = {t.lower() for t in cfg["scrape"]["search_terms"]}
        cfg["lanes"] = {}
        for lname, body in spec.items():
            cfg["lanes"][str(lname).strip().lower()] = \
                _lane(str(lname).strip().lower(), body, cfg, main_terms)
        # a `boards: jobspy` lane's terms stay off Built In and Work at a
        # Startup (scrape.terms_for), unless the main list searches the same term
        cfg["scrape"]["jobspy_only"] = sorted(
            {t.lower() for ln in cfg["lanes"].values()
             if ln.get("boards") == "jobspy" for t in ln["search_terms"]}
            - main_terms)
    # excludes, two lists: score.exclude is what RANKS (main's full list;
    # each lane's copy minus its own `allow`), scrape.exclude is what is
    # never even scraped, so an employer one lane allows must pass it
    full = list(cfg["scrape"].get("exclude") or [])
    cfg["score"]["exclude"] = full
    allowed = {a for ln in (cfg.get("lanes") or {}).values()
               for a in ln.get("allow") or []}
    cfg["scrape"]["exclude"] = [x for x in full if x.lower() not in allowed]
    return cfg


def _threshold(v, key: str):
    """0.6, '60%' and 60 all mean 0.6; None when blank. Dies on nonsense."""
    if v in (None, ""):
        return None
    try:
        th = float(str(v).rstrip("%"))
        if th > 1:          # someone wrote 60 meaning 60%
            th = th / 100
        assert 0 <= th <= 1
    except (TypeError, ValueError, AssertionError):
        _die(f"{key}: '{v}': a number between 0 and 1, like 0.6")
    return th


def _check_vectors(vecs, where: str) -> None:
    """Validate a vectors mapping (the main one or a lane's) or die plainly."""
    if not isinstance(vecs, dict) or not vecs:
        _die(f"{where}: should be named blocks, each with weight, "
             "question and anchors")
    for name, v in vecs.items():
        name = str(name)
        if not re.fullmatch(r"[a-z0-9_]+", name) \
                or name in profile.RESERVED_NAMES:
            _die(f"{where}.{name}: names are lowercase letters, numbers "
                 "and _ only, and can't be a reserved word the scorer "
                 f"already uses ({', '.join(sorted(profile.RESERVED_NAMES))})")
        if not isinstance(v, dict) or "question" not in v:
            _die(f"{where}.{name}: needs a question")
        kind = v.get("kind")
        if kind not in (None, "guided", "parts", "requirements"):
            _die(f"{where}.{name}: kind is guided, parts or requirements "
                 f"(got '{kind}')")
        needs = {"parts": "parts", "requirements": "fields"}.get(kind)
        if needs and not (isinstance(v.get(needs), dict) and v[needs]):
            _die(f"{where}.{name}: kind {kind} needs {needs}")
        if kind == "requirements" and not v.get("translate"):
            _die(f"{where}.{name}: kind requirements needs translate")
        if kind is None and not (isinstance(v.get("anchors"), dict)
                                 and v.get("anchors")):
            _die(f"{where}.{name}: needs a question and anchors lines")
        for k in v.get("anchors") or {}:
            try:
                float(k)
            except (TypeError, ValueError):
                _die(f"{where}.{name}: anchor levels must be numbers "
                     f"like 0.0–1.0, got '{k}'")
        try:
            w_ok = float(v.get("weight", 1.0)) > 0
        except (TypeError, ValueError):
            w_ok = False
        if not w_ok:
            _die(f"{where}.{name}: weight must be a number above 0 "
                 f"(got '{v.get('weight')}')")


def _lane(name: str, body, cfg: dict, main_terms: set) -> dict:
    """Normalize one `lanes.<name>` block the same forgiving way the main
    profile fields are, and append its search terms to the scrape. Returns
    the cleaned spec lanes.load() builds a Lane from."""
    where = f"lanes.{name}"
    if not re.fullmatch(r"[a-z0-9_]+", name) or name == lanes.MAIN:
        _die(f"{where}: lane names are lowercase letters, numbers and _ "
             f"only, and '{lanes.MAIN}' is the main list itself")
    if not isinstance(body, dict):
        _die(f"{where}: should be 'field: value' lines (tag_words, tag, "
             "search_terms, top_n, salary_min)")
    for k in body:
        if k not in lanes.LANE_FIELDS:
            print(f"  ! ignoring unknown profile.yaml field '{where}.{k}'",
                  flush=True)
    out: dict = {}

    for key in ("companies", "prefer_teams"):
        vals = body.get(key)
        if isinstance(vals, str):           # 'acme, initech'
            vals = vals.split(",")
        vals = [str(v).strip().strip("'\"").strip().lower() for v in (vals or [])]
        out[key] = [v for v in vals if v]
    if any(" " in c or "/" in c for c in out["companies"]):
        _die(f"{where}.companies: each one is the company's Lever board name, "
             "the last part of jobs.lever.co/<name> (e.g. acme)")
    terms = body.get("search_terms")
    if isinstance(terms, str):
        terms = [terms]
    out["search_terms"] = [str(t).strip() for t in (terms or []) if str(t).strip()]
    if any(map(profile.is_postdoc, out["search_terms"])):
        out["skip_postdocs"] = False
    # a list of whole employers takes titles only when it names tag_words
    words = profile.own_words(body.get("tag_words"))
    out["tag_words"] = [] if words is None and out["companies"] else \
        profile.title_words(out["search_terms"], main_terms, words)
    if not out["tag_words"] and not out["companies"]:
        _die(f"{where}: search_terms (job titles), tag_words (title words) or companies "
             "(employers) is what puts a job in this lane; list at least one")
    have = {t.lower() for t in cfg["scrape"]["search_terms"]}
    for t in out["search_terms"]:           # scraped like any other term
        if t.lower() not in have:
            cfg["scrape"]["search_terms"].append(t)
            have.add(t.lower())

    tag = str(body.get("tag") or "").strip()
    if tag and not tailor.fits_tag(tag):
        _die(f"{where}.tag: '{tag}' is longer than the skills-line slot "
             f"allows ({tailor.max_tag_chars()} chars, config.yaml "
             "score.max_tag_chars); it would push the resume to a 2nd page")
    out["tag"] = tag
    val = _money(body.get("salary_min"), f"{where}.salary_min")
    if val is not None:
        out["salary_min"] = val
    out["salary_only"] = profile.is_yes(body.get("salary_only"))
    if body.get("max_miles") not in (None, ""):     # this list's own maximum distance
        try:
            out["max_miles"] = max(1, int(body["max_miles"]))
        except (TypeError, ValueError):
            _die(f"{where}.max_miles: '{body['max_miles']}'; use a plain number")
        if cfg["score"].get("near_steps"):  # ...and its own parts of the distance boost
            out["distance_adjust"] = profile.distance_bands(
                out["max_miles"], cfg["score"]["near_steps"])
    if str(body.get("top_n")).strip().lower() == "all":
        out["top_n"] = 10 ** 6              # every job that passes the filters
    elif body.get("top_n") not in (None, ""):
        try:
            out["top_n"] = max(1, int(body["top_n"]))
        except (TypeError, ValueError):
            _die(f"{where}.top_n: '{body['top_n']}'; use a plain number or all")
    th = _threshold(body.get("threshold"), f"{where}.threshold")
    if th is not None:
        out["threshold"] = th
    for key in ("cosine_weight", "startup_boost"):
        if body.get(key) not in (None, ""):
            try:
                out[key] = max(0.0, float(body[key]))
            except (TypeError, ValueError):
                _die(f"{where}.{key}: '{body[key]}'; use a plain number")
    out["builder"] = bool(body.get("builder"))
    boards = str(body.get("boards") or "all").strip().lower()
    if boards not in ("all", "jobspy"):
        _die(f"{where}.boards: '{body['boards']}'; one of all, jobspy")
    out["boards"] = boards
    if str(body.get("level") or "").strip().lower() == "any":
        # no level filter AND no level score nudge: for jobs where
        # seniority isn't what the list is about (most bridge lists)
        out["level_filter"], out["level_adjust"] = [], {}
    elif body.get("level") not in (None, ""):       # blank = main's
        level, hide = _level(body, f"{where}.")
        out["level_adjust"] = profile.level_boosts(level)
        out["level_filter"] = profile.near_levels(level) if hide else []
    ladj = body.get("level_adjust")
    if ladj is not None:
        # the lane's own soft level nudges (say entry first, level 3-4
        # pushed down). Overrides `level`; levels left out get no nudge
        if not isinstance(ladj, dict):
            _die(f"{where}.level_adjust: should be 'level: number' lines "
                 "(entry: 0.25)")
        known = set(score.LEVELS) | {"unstated"}
        out["level_adjust"] = {}
        for k, v in ladj.items():
            k = str(k).strip().lower()
            if k not in known:
                _die(f"{where}.level_adjust: '{k}' is not a level; use "
                     f"{', '.join(sorted(known))}")
            try:
                out["level_adjust"][k] = float(v)
            except (TypeError, ValueError):
                _die(f"{where}.level_adjust.{k}: '{v}'; use a plain number")
        out["level_filter"] = []
    for key in ("allow", "labels"):
        vals = body.get(key)
        if isinstance(vals, str):
            vals = vals.split(",")
        out[key] = [str(v).strip().lower() for v in (vals or []) if str(v).strip()]
    bad = set(out["labels"]) - set(lanes.LABELS)
    if bad:
        _die(f"{where}.labels: {', '.join(sorted(bad))}; the labels on offer: "
             f"{', '.join(lanes.LABELS)}")
    if body.get("avoid") is not None:
        out["avoid"] = _avoid(body["avoid"], f"{where}.avoid")
    out["resume"] = str(body.get("resume") or "").strip().lower()
    if out["resume"] and out["builder"]:
        _die(f"{where}: resume: borrows another lane's one resume, builder "
             "makes one per job; pick one")
    vecs = body.get("vectors")
    if vecs is not None:
        _check_vectors(vecs, f"{where}.vectors")
        out["vectors"] = vecs
    return out


def main() -> None:
    ap = argparse.ArgumentParser(prog="automatch")
    ap.add_argument("command", choices=["run", "score-only", "rank-only", "bot"])
    ap.add_argument("-r", "--results", type=int, default=None,
                    help="override results_wanted per search term (quick tests)")
    args = ap.parse_args()

    cfg = apply_profile(load_yaml(paths.CONFIG))
    vectors = cfg.pop("vectors", None)
    if vectors is None and paths.VECTORS.exists():      # legacy fallback
        vectors = (load_yaml(paths.VECTORS) or {}).get("vectors")
    if not vectors:
        raise SystemExit(
            "No scoring vectors. Add a 'vectors:' section to config/profile.yaml")

    if args.command == "bot":
        from . import bot       # discord.py lives only in the advanced image
        bot.run(cfg, vectors)
        return

    if args.command in ("run", "score-only", "rank-only") and \
            not paths.RESUME.exists():
        # rank-only needs the resume too: without it current_rub() is None and
        # rank would skip the rubric filter, ranking stale/mixed-rubric rows
        raise SystemExit(
            "No resume found. Put your resume as plain text in config/resume.txt")
    if args.command in ("run", "score-only", "rank-only"):
        for ln in lanes.load(cfg, vectors):     # a lane's tagged resume must
            try:                                # render before any work starts
                lanes.resume_text(ln)
            except RuntimeError as e:
                raise SystemExit(f"lane '{ln.name}' (tag: {ln.tag}): {e}")

    lock = paths.PipelineLock()
    try:
        lock.acquire()
        # every line gets the time, and the whole run is kept in output/logs
        with timing.run_log(paths.LOGS, args.command):
            if args.command == "run":
                pipeline.scrape_all(cfg, args.results)
            if args.command in ("run", "score-only"):
                score.run(cfg, vectors)
            rank.run(cfg, vectors)
    finally:
        lock.release()
