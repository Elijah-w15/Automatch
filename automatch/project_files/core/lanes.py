"""lanes.py: extra top lists, kept apart from the main one.

The MAIN list is your goal: the jobs you actually want. A LANE is a second
list ranked on its own, with its own search terms, its own questions and its
own pay floor. The common use is a BRIDGE list: a job to pay the bills while
the real search runs (kitchen work, retail, lab tech, anything). You can have
as many as you like, each under its own name.

A job is sorted into a lane by its TITLE (its search_terms and tag_words: whole
words, and one or many is the same), so a lane's jobs never compete with the main
list and the main list never buries them.

Config lives in profile.yaml under `lanes:`. The setup wizard and edit.py
write it for you. Everything a lane does not set (questions, level
preference, excludes, listing-age window, threshold, judge model) is
inherited from the main profile.

What a lane may set:
  search_terms   scraped in addition to the main ones
  tag_words      more title words that put a job in this list, besides its
                 search_terms. auto or blank = the main word of each of those
                 (profile.title_words)
  vectors        its own questions (a bridge list starts with hire speed and
                 pay); blank = the main list's questions
  salary_min     its own pay floor, a year (30000) or an hour (18/hr)
  salary_only    true = hide jobs paid by the hour or by commission only. The
                 main list's own choice never carries over: these are often
                 hourly jobs
  top_n          how many jobs it shows (a number, or all)
  labels         facts shown beside each job, never scored: healthcare
                 (yes / no / not listed, read from the posting's words)
  avoid          work you want NO part of: a yes/no question the AI answers
                 from the posting's duties in a short call of its own
                 (score.avoid_hits); a yes drops the job from this list
  cosine_weight  0 drops the resume-similarity part of the score, for jobs
                 that have nothing to do with your resume
  level          as in the main profile, or `any` = level makes no difference
  hide_far_levels, level_adjust, threshold, startup_boost   as in the main profile
  boards         jobspy = search only Indeed and LinkedIn for its terms,
                 keeping them off the tech boards
  allow          let one excluded employer back in for this list only
  tag            ADVANCED: the skill put in your resume's <tag> slot for
                 every job in this list
  resume         ADVANCED: apply with another lane's one resume
  builder        true = a resume for each job, with skill questions, like the
                 main list. Needs the Discord bot
  companies      ADVANCED: claim EVERY job from an employer, whatever the
                 title, read straight from its Lever board (sources/lever.py);
                 `prefer_teams` stars and lists first the teams you name

What a lane changes, step by step:
  scrape   its search_terms are appended to the main ones (main.apply_profile),
           so every source scrapes them like any other term
  score    a job whose title carries a tag word is judged with the LANE's
           questions and resume, and its score row carries the lane's rubric
           hash, so a lane job is never ranked on a main-list judgment (moving
           a title between lanes re-judges it)
  rank     each lane gets its own list, output/matches_<lane>.json plus its
           own table in matches.html; the main list skips lane titles;
           cross-day dedupe (shown.json) is tracked per lane; the lane's one
           resume is written to output/resumes/x<Lane>/
  bot      posts each lane's top list after the main one, with that resume
           attached. !build (per-job tailoring) stays main-only.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field

from . import paths, settings, tailor
from .scrape import word_match
from .text import title_match

MAIN = "main"          # the profile itself; reserved as a lane name

# profile.yaml keys a lane may set. Everything else is inherited from main.
LANE_FIELDS = {"search_terms", "tag_words", "tag", "top_n", "salary_min",
               "salary_only", "threshold", "vectors", "companies", "prefer_teams",
               "builder", "boards", "allow", "cosine_weight", "startup_boost",
               "level", "hide_far_levels", "level_adjust", "labels", "resume", "avoid",
               "max_miles"}
# facts a lane can show beside each job (rank.py reads them from the posting)
LABELS = ("healthcare",)


@dataclass
class Lane:
    name: str
    cfg: dict                   # main cfg with this lane's overrides applied
    vectors: dict
    tag: str = ""               # the skill in the <tag> slot of its resume
    tag_words: list = field(default_factory=list)
    companies: list = field(default_factory=list)      # employer words
    prefer_teams: list = field(default_factory=list)   # starred + sorted first
    builder: bool = False       # per-job resumes + skill questions, like main
    labels: list = field(default_factory=list)         # see LABELS
    resume: str = ""            # apply with ANOTHER lane's one resume
    # filled per run by score.run / rank.run (one derivation, never stored)
    rub: str | None = None
    resume_text: str = ""
    resume_emb: list = field(default_factory=list)

    @property
    def is_main(self) -> bool:
        return self.name == MAIN

    @property
    def trimmed(self) -> bool:
        """A list with no resume builder and no startup bonus never uses the
        judge's startup and keyword answers, so it needn't ask for them."""
        return (not self.is_main and not self.builder
                and not float(self.cfg["score"].get("startup_boost") or 0)
                and settings.get_bool("score", "trim_side_list_questions", False))

    @property
    def prefix(self) -> str:
        """Log-line prefix: '' for main, '[kitchen] ' for a lane."""
        return "" if self.is_main else f"[{self.name}] "


def load(cfg: dict, vectors: dict) -> list[Lane]:
    """Main first, then each profile lane in file order."""
    out = [Lane(MAIN, cfg, vectors, builder=True)]
    main_excl = cfg["score"].get("exclude", cfg["scrape"].get("exclude")) or []
    for name, spec in (cfg.get("lanes") or {}).items():
        lcfg = copy.deepcopy(cfg)
        lcfg.pop("lanes", None)
        sc = lcfg["score"]
        sc.update(sc.pop("main_only", None) or {})
        for key in ("salary_min", "top_n", "threshold", "cosine_weight",
                    "startup_boost", "level_filter", "level_adjust", "avoid", "skip_postdocs",
                    "max_miles", "distance_adjust"):
            if spec.get(key) is not None:
                sc[key] = spec[key]
        # an `allow`ed employer is scraped (main.apply_profile) and ranks
        # HERE only; every other lane still excludes it
        allow = {str(a).lower() for a in spec.get("allow") or []}
        sc["exclude"] = [x for x in main_excl if str(x).lower() not in allow]
        # both are about the main list only
        sc["salary_only"] = bool(spec.get("salary_only"))
        sc["entry_only"] = False
        # no wild card in a lane: the main wildcard text is written for the
        # main list and would just add a stray W row here
        sc["wildcard"] = ""
        # a lane that claims whole employers IS one or two companies: the
        # per-company cap (2) would cut one employer's 50 jobs down to 2
        if spec.get("companies"):
            sc["max_per_company"] = 0
        out.append(Lane(name, lcfg, spec.get("vectors") or vectors,
                        str(spec.get("tag") or "").strip(),
                        [str(w).lower() for w in spec.get("tag_words") or []],
                        [str(c).lower() for c in spec.get("companies") or []],
                        [str(t).lower() for t in spec.get("prefer_teams") or []],
                        bool(spec.get("builder")),
                        list(spec.get("labels") or []),
                        str(spec.get("resume") or "").strip().lower()))
    return out


def resume_text(ln: Lane) -> str:
    """The resume a lane's jobs are judged against: YOUR tagged resume template
    with the lane's `tag` skill in the <tag> slot (tailor.render), which is
    exactly the file rank.py writes for you to apply with. Main, a lane with
    no tag, or no template: config/resume.txt as-is. Raises RuntimeError (from
    tailor.template) when a tag is set but the template has no <tag> marker."""
    if ln.tag and paths.RESUME_TEMPLATE.exists():
        return tailor.render(tailor.format_tag(ln.tag))
    return paths.RESUME.read_text()


def slot(name: str) -> str:
    """The output/resumes/ folder holding a lane's one resume: `xKitchen` for
    the kitchen lane. The x prefix keeps it after the per-job J01..J10 and W1
    folders in a listing."""
    return "x" + name[:1].upper() + name[1:]


def job_slot(name: str, i: int, wildcard: bool = False) -> str:
    """The folder of one job's own resume: J01 on the main list (W1 for its wild
    card), Kitchen01 on a list called kitchen. The whole name, because two lists
    can start with the same letter, or with the main list's J."""
    if wildcard:
        return "W1"
    return f"{'J' if name == MAIN else name[:1].upper() + name[1:]}{i:02d}"


def pick(lanes: list[Lane], title: str, company: str = "") -> Lane:
    """The lane a job belongs to: the first lane naming its COMPANY, else the
    lane with the MOST SPECIFIC matching title word (most words, then
    longest), else main. So 'Pastry Cook' goes to a bakery lane ('pastry
    cook') although a kitchen lane claims 'cook'; a tie goes to the earlier
    lane. Decided at score AND rank time, never stored, so an edit to
    tag_words or companies moves jobs between lanes with no re-scrape."""
    for ln in lanes:
        if any(word_match(c, company or "") for c in ln.companies):
            return ln
    best, best_key = lanes[0], None
    for i, ln in enumerate(lanes):
        if ln.is_main:
            continue
        for w in ln.tag_words:
            if title_match(w, title or ""):
                key = (len(w.split()), len(w), -i)
                if best_key is None or key > best_key:
                    best, best_key = ln, key
    return best


def approved_path(name: str):
    """A lane's own approved-skills list: main keeps approvedskills.txt; a
    builder lane gets approvedskills_<lane>.txt, so 'Back of House' never
    lands on an engineering resume."""
    return paths.APPROVED if name == MAIN else \
        paths.CONFIG_DIR / f"approvedskills_{name}.txt"


def preferred(ln: Lane, team: str) -> bool:
    """A posting from one of the lane's prefer_teams (matched on Lever's team
    name, so 'controls' hits 'Controls Engineering')."""
    return any(word_match(t, team or "") for t in ln.prefer_teams)
