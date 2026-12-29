"""rank.py: sort scored jobs, write matches.json + a clickable matches.html.

One ranked list per LANE (lanes.py): the main list, then each lane the
profile defines, split by job title. Every filter below runs per lane with
that lane's settings; the main list is written to matches.json, a lane's to
matches_<lane>.json, and matches.html shows them all on one page.
"""
from __future__ import annotations

import html
import json
import math
import re
from collections import Counter
from datetime import datetime

from . import company, degree, geo, history, lanes, paths, profile, review, settings, shown, stats
from .paths import read_jsonl
from .scrape import (_pays, dedupe_key, desc_fingerprint, not_salaried, salary_bounds, too_old,
                     word_match)
from .score import current_rub, job_level, required_years, unwanted
from .tailor import save_generic
from .text import plain_401k, unescape

def _country(cfg: dict) -> str:
    return profile.country(cfg.get("scrape", {}).get("country_indeed") or "") or "USA"


def _job_index(country: str = "USA") -> tuple[dict, dict]:
    """url -> (yearly pay bounds or None, 'title company industry' text,
    full-description fingerprint or None) from the raw scrape; rank-time
    filters and dedupe always see fresh raw-posting data. Also returns each
    raw posting by url, for the labels and the posting-word nudges."""
    idx, raw = {}, {}
    for j in read_jsonl(paths.JOBS):
        # exclude text is title+company+industry only (NOT description), to match
        # scrape-time exclusion: an exclude word must not hit a job just because
        # its description mentions the term as a skill
        text = " ".join(str(j.get(k) or "") for k in
                        ("title", "company", "company_industry")).lower()
        url = j.get("job_url") or ""
        idx[url] = (salary_bounds(j, country), text,
                    desc_fingerprint(j.get("description")))
        raw[url] = j                # labels + posting-word nudges read these
    return idx, raw


def _count_scraped(raw: dict, idx: dict, hours_old: int) -> int:
    """Distinct postings scraped inside the listing-age window, collapsed the
    same way the ranked lists are: one posting on two boards counts once."""
    keys, fps, total = set(), set(), 0
    for url, j in raw.items():
        if hours_old and too_old(j, hours_old):
            continue
        key, fp = dedupe_key(j), idx[url][2]
        if key not in keys and (fp is None or fp not in fps):
            total += 1
        keys.add(key)
        if fp is not None:
            fps.add(fp)
    return total


def _distance_adjust(miles, bands: list) -> float:
    """The adjustment for this many miles from config's distance_adjust table
    (rows of [under_miles, adjust], nearest first; the last row catches the
    rest). 0 when the distance is unknown or the job is remote."""
    if miles is None or not bands:
        return 0.0
    for under, adjust in bands:
        if miles < float(under):
            return float(adjust)
    return float(bands[-1][1])


def _size_boost(row: dict, table: list, guess: float) -> float:
    """The boost for a small company: by its stated size where there is one
    (`table`: up to this many people, boost), else `guess` when the AI called it a
    startup."""
    people = company.smallest(row.get("employees"))
    if table and people:
        return next((float(b) for most, b in table if people <= float(most)), 0.0)
    return guess if row.get("startup") else 0.0


def _word_adjust(table, text: str, each_next: float = 0.0) -> float:
    """What a config `word: nudge` table (score.title_adjust, score.posting_adjust)
    gives this text: the biggest boost plus the biggest penalty among the words
    found (whole words, same matcher as exclude). `each_next` is what every further
    word counts for, against the one before it: 0 = only the biggest one counts, a
    half = 0.1, 0.15, 0.175 and never over 0.2, so a list of 80 words can't drown the
    questions. A value that is not a number is skipped: a typo in config must not
    stop a ranking."""
    found = {}
    text = plain_401k(text)
    for word, value in (table or {}).items():
        try:
            value = float(value)
        except (TypeError, ValueError):
            continue
        word = plain_401k(str(word)).lower()        # 401k and 401(k) are one word
        if word_match(word, text):
            found[word] = value
    ups = sorted((v for v in found.values() if v > 0), reverse=True)
    downs = sorted(v for v in found.values() if v < 0)
    return round(sum(v * each_next ** i for side in (ups, downs)
                     for i, v in enumerate(side)), 4)


def _remember_ranks(remember: dict, rows: list, lane: str, total: int,
                    hours_old: int, today: str) -> None:
    """Note every ranked job for history.py, one entry per posting (the dedupe
    key, so another board's copy is the same entry)."""
    for r in rows:
        remember["|".join(dedupe_key(r))] = {
            "title": r.get("title"), "company": r.get("company"),
            "url": r.get("url"), "lane": lane, "date": today,
            "rank": r["rank"], "ranked_in_list": len(rows),
            "total_scraped": total, "window_hours": hours_old,
            "score": r.get("score"), "sort_score": r.get("sort_score"),
            "level": r.get("level"),
            "years_required": r.get("years_required"), "miles": r.get("miles"),
            "pay": r.get("pay"),
            "cosine": r.get("cosine"), "vectors": r.get("vectors"),
            "startup": r.get("startup"), "day_to_day": r.get("day_to_day")}


# --- labels (lanes.labels): facts shown beside a job, never scored ------------
_HC_YES = re.compile(
    r"(?i)\b(health|medical|dental|vision)\s+(insurance|benefits?|coverage|"
    r"plans?)\b|\bhealth\s*care\s+(benefits?|coverage|insurance|plan)|"
    r"\bmedical,\s*dental\b|\bbenefits\s+(package\s+)?includ\w*\s+(health|"
    r"medical)")
_HC_NO = re.compile(r"(?i)\b1099\b|independent contractor|\bfreelanc\w*|"
                    r"\bbenefits?([- ]eligible)?\s*[:?]\s*(none|n/a|no)\b(?=\s*([.,;|)\n]|$))|"
                    r"\b(not |non-?)benefit(s|ed)?\b(?=[- ](eligible|position|role|job))")
# also counts when a posting says it does NOT offer it, never as a yes
_HC_ANY = re.compile(r"(?i)(?<!relocation )(?<!commuter )(?<!travel )(?<!housing )"
                     r"(?<!retirement )\bbenefits\b|\bhealth\s?care\b"
                     r"(?=\s*([.,;:!?)/\n]|$|(or|and|nor|at|for|to|is|are)\b))")
# where one statement ends and the next begins
_CLAUSE = re.compile(r"(?i)[;!?\n]|\.(?=\s|$)|\b(but|however|although|though|"
                     r"except|besides|other than)\b")
# a word that shows the "not" belongs to something else: "we do not offer visa
# sponsorship and provide health insurance", "relocation benefits are not offered"
_OTHER = (r"(?!\b(we|get|offers?|provides?|provided|includes?|receives?|visas?|"
          r"sponsorship|relocation|housing|travel|remote|telework|commuter|"
          r"certain|some|all|full[- ]?time)\b)")
_SOON = r"((currently|yet|presently|generally|typically|at this time|be|being)\s+){0,3}"
_NOT_BEFORE = re.compile(
    r"(?i)(\b(not|cannot|never|no longer|unable to)|n['’]t)\s+" + _SOON +
    r"(offer|provid|sponsor|receiv|eligible|entitled|qualif|have\b(?!\s+to\b)|"
    r"come with|(?P<incl>inclu))\w*(" + _OTHER + r".){0,90}$")
_NO_BEFORE = re.compile(
    r"(?i)\b(no|without|nor|neither)\s+((company|employer|group|paid|sponsored|"
    r"provided|pto|time|off|sick|leave|days?|vacation|holidays?|401k|retirement|"
    r"health|medical|dental|vision|life|insurance|benefits?|coverage|any|other|"
    r"such as|like|including|or|and)\b[\s,/&-]*)*$")
_NOT_AFTER = re.compile(
    r"(?i)^((" + _OTHER + r".){0,80}?(\b(not|never|no longer)|n['’]t)\s+" + _SOON +
    r"(offer|provid|includ|availab)|(" + _OTHER + r".){0,40}?\bunavailable\b|"
    r"\s*[:=?|–-]+\s*(none\b|n/a\b|no\s*([,|)]|$)))")
_PAY_WORDS = re.compile(r"(?i)\$|\b(salar\w*|range|pay|wages?|rates?|compensation)\b")
_JOB_WORDS = re.compile(r"(?i)\b(we|position|role|job|contract|assignment|internship)\b")
# "interns are not eligible" leaves out some people, maybe not you
_SOME_PEOPLE = re.compile(
    r"(?i)\b(interns|students|contractors|temps|(part[- ]time|fixed[- ]term|"
    r"temporary|seasonal|union|contract)\s+(employees|candidates|staff|workers|"
    r"associates|hires|team members|positions|roles))\b")
# "no health insurance premiums" and "not until day 90" are both good news
_STILL_YES = re.compile(r"(?i)^\s*(premiums?|costs?|deductibles?|waiting)\b|"
                        r"\b(until|till|before|first \w+ (days|months))\b")


def _coverage(text: str, m: re.Match) -> str:
    """What the words around one mention of coverage say about it: 'yes', 'no',
    or '' when it is only denied to some people."""
    before = text[max(0, m.start() - 200):m.start()]
    before = before[max((c.end() for c in _CLAUSE.finditer(before)), default=0):]
    after = _CLAUSE.split(text[m.end():m.end() + 200], maxsplit=1)[0]
    if _STILL_YES.search(after):
        return "yes"
    if not (_NO_BEFORE.search(before) or _NOT_AFTER.search(after)):
        no = _NOT_BEFORE.search(before)
        if not no or re.search(r"(?i)\bif\b", before[:no.start()]):
            return "yes"
        # "the pay range does not include benefits" says nothing about coverage
        if no["incl"] and (_PAY_WORDS.search(before) or not _JOB_WORDS.search(before)):
            return "yes"
    return "" if _SOME_PEOPLE.search(before + m.group() + after) else "no"


def healthcare(job: dict) -> str:
    """'yes', 'no' or 'not listed', from the posting text by keyword (not
    the AI: a keyword cannot invent coverage the posting never mentions).
    A mention only counts as a yes when the words around it don't deny it."""
    text = plain_401k(re.sub(r"[*_]+", "", unescape(
        f"{job.get('title') or ''}\n{job.get('description') or ''}")))
    said = {_coverage(text, m) for m in _HC_YES.finditer(text)}
    if "yes" in said:
        return "yes"
    if "no" in said or _HC_NO.search(text) or any(
            _coverage(text, m) == "no" for m in _HC_ANY.finditer(text)):
        return "no"
    return "not listed"


def _labels(ln, job: dict) -> dict:
    out = {}
    if "healthcare" in ln.labels:
        out["healthcare"] = healthcare(job)
    return out


def pay_text(job: dict, country: str = "USA") -> str:
    """Listed pay in the posting's own unit: '$17–$20/hr', '$52,000/yr'. From the
    job site's pay field, or else from the words of the posting, like the page."""
    vals = []
    for v in (job.get("min_amount"), job.get("max_amount")):
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if not math.isnan(f) and f > 0:
            vals.append(f)
    unit = {"hourly": "/hr", "yearly": "/yr", "monthly": "/mo", "weekly": "/wk",
            "daily": "/day"}.get(str(job.get("interval") or "").lower(), "")
    code = str(job.get("currency") or "USD")
    if not vals:
        found = max(_pays(job.get("description"), country), key=lambda p: p[0] + p[1],
                    default=None)
        if not found:
            return "not listed"
        lo, hi, hourly = found
        vals = [lo / 2080, hi / 2080] if hourly else [lo, hi]
        unit, code = "/hr" if hourly else "/yr", profile.currency(country)

    def fmt(x):
        return profile.money(round(x, 2) if unit == "/hr" and x % 1 else round(x), code)
    lo, hi = min(vals), max(vals)
    return (fmt(lo) if lo == hi else f"{fmt(lo)}–{fmt(hi)}") + unit


def _fmt_pay(b, code: str = "USD") -> str:
    """(110700.0, 218300.0) -> '$110,700–$218,300' for the html table."""
    if not b:
        return "-"
    lo, hi = (int(round(x)) for x in b)
    lo, hi = profile.money(lo, code), profile.money(hi, code)
    return lo if lo == hi else f"{lo}–{hi}"


def run(cfg: dict, vectors: dict) -> int:
    """Rank every lane; returns the size of the MAIN list."""
    rows_all = list(read_jsonl(paths.SCORES))
    lns = lanes.load(cfg, vectors)
    # honor max_listing_age_hours in the OUTPUT too, not just at scrape time;
    # otherwise stale postings scraped under an older/wider setting linger
    hours_old = int(cfg.get("scrape", {}).get("hours_old", 0) or 0)
    where = _country(cfg)
    idx, raw = _job_index(where)
    # level comes from the raw posting's title + stated years, worked out here, in
    # this one place, so a change to the rules applies without a re-judge
    for r in rows_all:
        post = raw.get(r.get("url") or "", {})
        r["years_required"] = required_years(post.get("description"))
        r["level"] = job_level(r.get("title"), r["years_required"],
                               cfg["score"].get("own_title_words") or ())
        # which search found it (scrape.py), for the search report (stats.py)
        r["search_term"] = post.get("search_term")
        r["pay"] = pay_text(post, where)
    loc = geo.Locator(cfg["score"].get("home"))
    for r in rows_all:
        r["miles"] = loc.city_miles(raw.get(r.get("url") or "", {}))
    loc.close()
    today = datetime.now().strftime("%Y-%m-%d")
    now = datetime.now()
    total = _count_scraped(raw, idx, hours_old)
    remember = {}                # what history.py keeps of this ranking
    sections = []
    for order, ln in enumerate(lns):
        ln.rub = current_rub(ln.cfg, ln.vectors,
                             None if ln.is_main else lanes.resume_text(ln), ln.trimmed)
        # THE lane split. A row belongs to the lane its TITLE names today, so
        # a tag_words edit moves a job between lists at once, no re-scrape...
        rows = [r for r in rows_all
                if lanes.pick(lns, r.get("title") or "",
                              r.get("company") or "").name == ln.name]
        # ...but it only ranks once judged under THIS lane's rubric + resume.
        # Rows from an older rubric, or from the lane it used to be in, are
        # invisible here and re-judged by score.py, so a ranking can never
        # silently mix incomparable scores
        if ln.rub is not None:
            before = len(rows)
            rows = [r for r in rows if r.get("rub") == ln.rub]
            if len(rows) < before:
                print(f"  {ln.prefix}rubric filter: {before - len(rows)} rows "
                      "from an older rubric/resume excluded (they re-score "
                      "on the next run)", flush=True)
        top, ranked = _rank_lane(ln, rows, idx, raw, hours_old, today, remember,
                                 total)
        for r in top:
            r.update(_labels(ln, raw.get(r["url"], r)))
        _write_lane(ln, order, top, now)
        if ln.is_main:
            # the apply list plus a few lower-ranked jobs, saved with their full
            # posting text so you can grade them and the grades outlive the
            # 24h cleanup (core/review.py). Never allowed to stop a ranking.
            try:
                kept = review.offer(top, ranked, raw, today)
                if kept:
                    print(f"  review: {kept} jobs saved for grading "
                          "(your apply list + a lower-ranked sample)", flush=True)
            except (OSError, ValueError) as e:
                print(f"  ! couldn't save the review list: {e}", flush=True)
            # the whole ranking with every score's parts and the settings in
            # force, kept for good: what `!stats` reads, and what lets a
            # changed number be tried on a day you already graded (stats.py)
            try:
                stats.snapshot(ranked, raw, ln.cfg["score"],
                               {n: float((v or {}).get("weight", 1.0))
                                for n, v in ln.vectors.items()}, today)
            except (OSError, ValueError, TypeError) as e:
                print(f"  ! couldn't save the day's ranking: {e}", flush=True)
        elif ln.name in review.graded_lists():
            # a list you also grade (config.yaml review.lists): its jobs join
            # the day's review after the apply list. Main is ranked first, so
            # the day's file is already there
            try:
                kept = review.offer_list(ln.name, top, raw, today)
                if kept:
                    print(f"  {ln.prefix}review: {kept} jobs join today's grading",
                          flush=True)
            except (OSError, ValueError) as e:
                print(f"  {ln.prefix}! couldn't save the list for grading: {e}",
                      flush=True)
        if top and not ln.builder and not ln.resume and (
                ln.tag or paths.RESUME_TEMPLATE.exists()):
            # the ONE resume for this whole lane: your template with the lane's
            # tag in the skills slot, or a clean copy when the lane has no tag.
            # Rewritten each rank so a template edit flows through; the bot
            # attaches it under the lane's list
            try:
                save_generic(ln.tag, lanes.slot(ln.name))
            except (OSError, RuntimeError) as e:
                print(f"  {ln.prefix}couldn't write the lane resume: {e}",
                      flush=True)
        sections.append((ln, top))
    # every url a job has appeared under: other boards' copies, and reposts
    urls = {}
    for j in raw.values():
        if j.get("job_url"):
            urls.setdefault("|".join(dedupe_key(j)), set()).add(j["job_url"])
    history.save(remember, urls, today)
    _write_html(sections, idx, now)
    for ln, top in sections:
        where = "output/matches.html" if ln.is_main else \
            f"output/{paths.lane_matches(ln.name).name} + matches.html"
        print(f"DONE: {ln.prefix}{len(top)} matches -> {where}", flush=True)
    return len(sections[0][1])


def _write_lane(ln, order: int, top: list, now) -> None:
    """One lane's list file. order/builder tell the bot how to post."""
    out = paths.MATCHES_JSON if ln.is_main else paths.lane_matches(ln.name)
    out.write_text(json.dumps(
        {"generated": now.isoformat(timespec="seconds"), "lane": ln.name,
         "tag": ln.tag, "order": order, "builder": ln.builder,
         "resume": ln.resume,
         "matches": top}, indent=2, ensure_ascii=False))


def _rank_lane(ln, rows: list, idx: dict, raw: dict, hours_old: int,
               today: str, remember: dict, total: int) -> list:
    """Every filter, in order, on one lane's rows, with that lane's settings.
    Returns (the top list, every ranked row), both rank-stamped, and records
    the top list in shown.json. `raw` is each posting by url (its description
    is what the posting-word nudges read)."""
    scfg = ln.cfg["score"]
    vectors = ln.vectors
    tag = ln.prefix

    # weights are applied HERE, not at score time; editing a weight or
    # cosine_weight re-ranks instantly with zero model calls
    cw = float(scfg.get("cosine_weight", 1.0))
    weights = {n: float((v or {}).get("weight", 1.0)) for n, v in vectors.items()}
    total_w = cw + sum(weights.values())
    for r in rows:
        vs = r.get("vectors") or {}
        try:
            r["score"] = round((cw * float(r.get("cosine") or 0.0)
                                + sum(w * float(vs.get(n) or 0.0)
                                      for n, w in weights.items()))
                               / total_w, 4)
        except (TypeError, ValueError):
            pass            # keep the stored score if a row is malformed

    if hours_old:
        fresh = [r for r in rows if not too_old(r, hours_old)]
        if len(fresh) < len(rows):
            print(f"  {tag}freshness: dropped {len(rows) - len(fresh)} postings "
                  f"older than {hours_old}h", flush=True)
        rows = fresh

    # level preference, applied at RANK time (instant to change in config):
    # level_adjust nudges every job by its level (yours highest), and
    # level_filter, when set, keeps only the levels it names
    # SMALL COMPANIES (config.yaml score.size_boost, and startup_boost where nobody
    # says how big it is): the boost comes ON TOP of the normal level nudge, and
    # any job that gets one also survives the threshold below, whatever it scored.
    # Not the level filter: hiding far levels means all of them.
    sizes = scfg.get("size_boost") or []
    sboost = float(scfg.get("startup_boost") or 0.0)
    for r in rows:
        r["pass"] = _size_boost(r, sizes, sboost) > 0
    lfilter = [str(x).lower() for x in scfg.get("level_filter") or []]
    ladj = scfg.get("level_adjust") or {}
    dadj = scfg.get("distance_adjust") or []
    if lfilter:
        rows = [r for r in rows if r.get("level") in lfilter]
    # Every nudge is kept beside the score it moved (r["fit"] + the parts in
    # r["adj"] = the sort score), so "why did this rank here" has an answer and
    # a change to any of these numbers can be checked against your grades.
    # major_adjust: the majors the posting's degree lines name (degree.py, no
    # AI), nudged by how well YOUR degree competes for a job written for that one
    madj = scfg.get("major_adjust") or {}
    for r in rows:
        r["fit"] = r["score"]           # the weighted metrics, before any nudge
        r["majors"] = degree.majors(
            raw.get(r.get("url") or "", {}).get("description"), madj)
        r["adj"] = adj = {
            "startup": _size_boost(r, sizes, sboost),
            "level": float(ladj.get(r.get("level"), 0.0)),
            "distance": _distance_adjust(r.get("miles"), dadj),
            "major": degree.adjust(r["majors"], madj)}
        r["score"] = round(r["score"] + sum(adj.values()), 4)
    # title_adjust: a title word that nudges the score whatever the level or
    # startup flag (say "postdoc", if you have no PhD). Rank time, like
    # level_adjust, so changing it re-judges nothing
    tadj = scfg.get("title_adjust") or {}
    # posting_adjust: the same kind of table for a word ANYWHERE in the posting
    # (title or description): tools and ways of working you want to see
    padj = scfg.get("posting_adjust") or {}
    for r in rows:
        title = r.get("title") or ""
        r["adj"]["title"] = _word_adjust(tadj, title)
        r["adj"]["posting"] = _word_adjust(padj, title + "\n" + unescape(
            raw.get(r.get("url") or "", {}).get("description")), 0.5) if padj else 0.0
        words = r["adj"]["title"] + r["adj"]["posting"]
        if words:
            r["score"] = round(r["score"] + words, 4)
    # sort on the real total, display it capped to 0-1: 1.18 and 1.12 both show
    # as 1.0, but 1.18 stays first
    for r in rows:
        r["sort_score"] = r["score"]
        r["score"] = max(0.0, min(1.0, r["score"]))

    # avoid: the judge answered yes to one of this list's disqualifying questions
    gone = [r for r in rows if r.get("avoid")]
    if gone:
        rows = [r for r in rows if not r.get("avoid")]
        print(f"  {tag}disqualifying conditions: dropped {len(gone)} jobs", flush=True)
        for r in gone[:15]:         # with the duty the judge quoted, so each
            why = "; ".join(f"{k}: \"{str(v)[:90]}\""      # drop can be checked
                            for k, v in dict(r["avoid"]).items())
            print(f"    - {str(r.get('title') or '')[:50]} @ "
                  f"{str(r.get('company') or '')[:25]} ({why})", flush=True)

    # score.exclude: main's full list, a lane's minus its `allow` (lanes.load)
    excl = [str(x).lower() for x in scfg.get(
        "exclude", ln.cfg.get("scrape", {}).get("exclude")) or []]
    if excl:
        kept = [r for r in rows if not any(
            word_match(x, idx.get(r["url"], (None, "", None))[1]
                       or f"{r.get('title', '')} {r.get('company', '')}")
            for x in excl)]
        if len(kept) < len(rows):
            print(f"  {tag}exclude filter: dropped {len(rows) - len(kept)} jobs",
                  flush=True)
        rows = kept

    for on, drop, why in (
            ("salary_only", lambda r: not_salaried(raw.get(r.get("url") or "", {}),
                                                   _country(ln.cfg)),
             "jobs paid by the hour or by commission only"),
            ("max_miles", lambda r: geo.too_far(r.get("miles"), scfg["max_miles"]),
             "jobs farther than your maximum job distance")):
        if scfg.get(on):
            kept = [r for r in rows if not drop(r)]
            if len(kept) < len(rows):
                print(f"  {tag}{on}: dropped {len(rows) - len(kept)} {why}", flush=True)
            rows = kept

    why = {id(r): unwanted({**(raw.get(r.get("url") or "") or {}), "title": r.get("title")},
                           scfg) for r in rows}
    for reason, n in Counter(w for w in why.values() if w).items():
        print(f"  {tag}dropped {n} {reason}", flush=True)
    rows = [r for r in rows if not why[id(r)]]

    smin = scfg.get("salary_min")
    if smin is not None:
        # compare the MIDPOINT of a listed range to the floor, not the high end:
        # a $79k-$122k posting should not clear a $100k floor just because its
        # top bound does. Postings with no listed pay (b is None) are still kept.
        kept = [r for r in rows
                if (b := idx.get(r["url"], (None, "", None))[0]) is None
                or (b[0] + b[1]) / 2 >= float(smin)]
        if len(kept) < len(rows):
            print(f"  {tag}salary filter: dropped {len(rows) - len(kept)} "
                  "listed-pay jobs under "
                  + profile.money(int(float(smin)), profile.currency(_country(ln.cfg))),
                  flush=True)
        rows = kept

    threshold = float(scfg.get("threshold", 0.0))
    rows = [r for r in rows if r["score"] >= threshold or r["pass"]]
    # the lane's prefer_teams first (starred), each group best score first
    for r in rows:
        r["preferred"] = lanes.preferred(ln, r.get("team") or "")
    # an employer's own Lever posting beats an Indeed/LinkedIn copy of it in
    # the dedupe below (direct apply link), whatever the copies scored
    rows.sort(key=lambda r: (r.get("site") != "lever", -r["sort_score"]))

    # collapse cross-board duplicates: the same posting listed on several
    # boards has different URLs; match on title + company first word and
    # keep the best-scoring copy so top_n slots aren't wasted
    seen_keys, seen_fps, deduped = set(), set(), []
    for r in rows:
        key = dedupe_key(r)
        # the same posting re-listed under a different title shares no title
        # key but has an identical body; collapse on the full-description
        # fingerprint too (None for bodyless jobs, which never collapse)
        fp = idx.get(r["url"], (None, "", None))[2]
        if key in seen_keys or (fp is not None and fp in seen_fps):
            continue
        seen_keys.add(key)
        if fp is not None:
            seen_fps.add(fp)
        deduped.append(r)
    if len(deduped) < len(rows):
        print(f"  {tag}dedupe: collapsed {len(rows) - len(deduped)} duplicate "
              "postings (cross-board, or same body under a different title)",
              flush=True)
    rows = sorted(deduped, key=lambda r: (not r["preferred"], -r["sort_score"]))

    # cross-DAY dedupe: hide anything already shown on an EARLIER day (same url /
    # title+company / body identity as the in-run dedupe above), so neither a
    # lingering posting nor a repost under a new url comes back. Done before the
    # per-company cap and top_n slice so freed slots fill with fresh postings.
    hide_shown = bool(scfg.get("hide_shown", True))
    if hide_shown:
        s_urls, s_keys, s_fps = shown.before(today, ln.name)
        if s_urls or s_keys or s_fps:
            fresh = []
            for r in rows:
                fp = idx.get(r["url"], (None, "", None))[2]
                if ((r.get("url") or "") in s_urls
                        or dedupe_key(r) in s_keys
                        or (fp is not None and fp in s_fps)):
                    continue
                fresh.append(r)
            if len(fresh) < len(rows):
                print(f"  {tag}cross-day dedupe: hid {len(rows) - len(fresh)} "
                      "postings already shown on an earlier day "
                      "(score.hide_shown: false keeps them)", flush=True)
            rows = fresh

    # per-company cap: one employer posting several near-identical roles (e.g.
    # the same job at 4 seniority levels) shouldn't eat the whole list. rows are
    # already score-sorted, so keep each company's best N. Blank-company rows are
    # never capped (can't tell distinct postings from twins).
    maxpc = int(scfg.get("max_per_company", 0) or 0)
    if maxpc > 0:
        per_co, capped = {}, []
        for r in rows:
            co = (r.get("company") or "").strip().lower()
            if co:
                if per_co.get(co, 0) >= maxpc:
                    continue
                per_co[co] = per_co.get(co, 0) + 1
            capped.append(r)
        if len(capped) < len(rows):
            print(f"  {tag}per-company cap: dropped {len(rows) - len(capped)} "
                  f"postings beyond {maxpc} per company", flush=True)
        rows = capped

    # THE ranked order, now that every filter has run. Recorded for the whole
    # list, so the wild card (drawn from past top_n) carries its real rank rather
    # than the slot number it happens to land in.
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    _remember_ranks(remember, rows, ln.name, total, hours_old, today)

    topn = int(scfg.get("top_n", 25))
    top = rows[:topn]
    if str(scfg.get("wildcard") or "").strip():
        # never a title you push down (score.title_adjust: postdoc, professor):
        # a job that needs a PhD is not the opening this slot is for
        wild_pool = [r for r in rows[topn:] if r.get("wild") is not None
                     and r["adj"]["title"] >= 0]
        if wild_pool:
            w = max(wild_pool, key=lambda r: r["wild"])
            w["wildcard"] = True
            top = top + [w]
            print(f"  {tag}wild card: {w['title']} (wild {w['wild']})",
                  flush=True)

    # remember what reached your apply list so it doesn't come back. On the main
    # list that is the builder's jobs + the wild card, not every matches.html row:
    # a job below the cut was never applied to, so it can climb in on a later day.
    if hide_shown:
        n = settings.build_top_n()
        shown.record([r for r in top if not ln.is_main or r["rank"] <= n
                      or r.get("wildcard")], idx, today, ln.name)
    return top, rows


def _write_html(sections: list, idx: dict, now: datetime) -> None:
    """matches.html: the main table first, then one table per lane, each with
    its own metric columns (lanes judge on their own vectors)."""
    blocks = []
    pays_in = profile.currency(_country(sections[0][0].cfg)) if sections else "USD"
    for ln, top in sections:
        vectors = ln.vectors
        vec_heads = "".join(f"<th>{html.escape(n)}</th>" for n in vectors)
        trs = []
        for i, r in enumerate(top, 1):
            vec_tds = "".join(f"<td>{r['vectors'].get(n, '-')}</td>" for n in vectors)
            label = "W" if r.get("wildcard") else str(i)
            if r.get("preferred"):
                label = "⭐" + label
            lab_tds = "".join(f"<td>{html.escape(_label_text(k, r.get(k)))}</td>"
                              for k in ln.labels)
            trs.append(
                f"<tr><td>{label}</td><td>{r['score']}</td>"
                f"<td><a href='{html.escape(r['url'])}' target='_blank' "
                f"title=\"{html.escape(r.get('day_to_day') or '')}\">"
                f"{html.escape(r['title'])}</a></td>"
                f"<td>{html.escape(r['company'])}</td><td>{html.escape(r['location'])}</td>"
                f"<td>{'🚀 ' if r.get('startup') else ''}{html.escape(r.get('level', '-'))}</td>"
                f"<td>{_fmt_pay(idx.get(r['url'], (None, '', None))[0], pays_in)}</td>"
                f"<td>{r['cosine']}</td>{vec_tds}{lab_tds}</tr>")
        if ln.is_main:
            heading = f"automatch: {len(top)} matches ({now:%Y-%m-%d %H:%M})"
        else:
            with_ = ("a resume of its own for each job, which the bot builds"
                     if ln.builder else f"your resume with <b>{html.escape(ln.tag)}</b> as the tagged "
                     f"skill: output/resumes/{html.escape(lanes.slot(ln.name))}"
                     "/resume.docx" if ln.tag else "config/resume.txt")
            heading = (f"{html.escape(ln.name)} list: {len(top)} matches "
                       f"<small>(judged with, and apply with, {with_})</small>")
        blocks.append(
            f'<h2 id="{html.escape(ln.name)}">{heading}</h2>'
            "<table><tr><th>#</th><th>score</th><th>job</th><th>company</th>"
            "<th>location</th><th>level</th><th>salary/yr</th><th>cosine</th>"
            f"{vec_heads}{_label_heads(ln)}</tr>{''.join(trs)}</table>")
    nav = ""
    if len(sections) > 1:
        nav = "<p>" + " | ".join(
            f'<a href="#{html.escape(ln.name)}">{html.escape(ln.name)} '
            f"({len(top)})</a>" for ln, top in sections) + "</p>"
    paths.MATCHES_HTML.write_text(f"""<!doctype html><meta charset="utf-8">
<title>automatch: {now:%Y-%m-%d}</title><style>
:root{{color-scheme:dark}}
body{{font:14px system-ui;margin:24px;background:#181a1f;color:#e4e7ec}}
a{{color:#7aa5ff}}a:visited{{color:#b79cf0}}
table{{border-collapse:collapse;width:100%;margin-bottom:32px}}
th,td{{border:1px solid #3a404b;padding:6px 10px;text-align:left}}
th{{background:#2c313a}}tr:nth-child(even){{background:#1f2228}}
h2 small{{font-weight:normal;color:#9ba4b1}}
</style>{nav}{''.join(blocks)}""")


_LABEL_HEADS = {"healthcare": "🏥 health coverage"}


def _label_heads(ln) -> str:
    return "".join(f"<th>{_LABEL_HEADS[k]}</th>" for k in ln.labels)


def _label_text(key: str, val) -> str:
    return str(val or "-")
