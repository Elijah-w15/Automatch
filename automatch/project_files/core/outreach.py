"""outreach.py: the targeted application note (ADVANCED).

When the resume builder posts a Work at a Startup job's tailored resume, it
also fills in a short first-person "why I want to work here" note from
config/note_template.txt, substituting the company and role title and adding a
clearance line when the posting asks for one. The note lands in Discord as a
copyable code block and as note.txt in the job's output/resumes/<slot>/ folder,
ready to paste into the application form. WaaS-only by default because that
form actually asks the question (config.yaml note.sites widens it).

output/notes.json is still READ, keyed by posting url: slot folders (J01, J02,
...) are reassigned by rank order every day, so the url is the only stable
identity a note can be filed under. It is no longer written, because a rendered
template is reproducible and caching it would just let stale wording outlive an
edit to the template. Rendering is best-effort: an empty result returns None
and the walkthrough carries on, the same contract as the resume.pdf converter.
Toggle lives in config.yaml `note:`, wording in
config/note_template.txt (both mounted, so edits apply with no rebuild and no
bot restart).

The note is a TEMPLATE, not model output, and deliberately so: this file used
to prompt the judge model per posting, which invented resume claims that were
not there ("edge computing hardware" from a posting's wish list). Everything
the note says about YOU is the fixed wording. The one thing Ollama writes is
<WHAT THEY DO>, half a sentence about the COMPANY, only from what it says about
itself (core/company.py); `note.what_they_do: false` turns that off. Whenever it
is empty, the whole sentence around it is left out.
A hand-written note for a specific posting still wins: put it in
output/notes.json under that posting's url and it is used verbatim.
"""
from __future__ import annotations

import json
import re

from . import paths, settings

NOTE_MAX_CHARS = 1500           # fits Discord's message cap with framing
# Only boards whose application form actually asks the question get a note:
# Work at a Startup asks for "a few sentences on why you're interested";
# Indeed/LinkedIn flows have nowhere to paste one. config.yaml note.sites
# widens this without a rebuild.
DEFAULT_SITES = ["workatastartup"]


def enabled() -> bool:
    return settings.get_bool("note", "enabled", True)


def wants_note(job: dict) -> bool:
    return (job.get("site") or "") in settings.get_list("note", "sites",
                                                        DEFAULT_SITES)


# The posting mentions a clearance. Deliberately NOT triggered by ITAR alone:
# ITAR only requires US-person status (citizen or green card), which is not a
# blocker, while a clearance line is only worth adding when one is actually asked
# for. Matches "active TS/SCI required", "ability to obtain a Secret clearance",
# and the misspellings real postings ship with.
CLEARANCE_RE = re.compile(
    r"\b(security\s+clearance|clearance\s*[:(]|ts\s*/\s*sci|top\s+secret"
    r"|secret\s+clearance)\b", re.I)


def clearance_line() -> str:
    """The sentence added when a posting asks for a clearance (config.yaml
    note.clearance_line). Blank by default: it is a statement about YOU, so
    nothing is ever said on your behalf until you write it."""
    line = str(settings.get_typed("note", "clearance_line", "") or "").strip()
    return f" {line}" if line else ""


# Fallback wording when config/note_template.txt is missing, so a fresh checkout
# still produces a note. The config file is the one meant to be edited.
DEFAULT_TEMPLATE = (
    "Hi team at <COMPANY>, I'd like to apply my skills to your "
    "<ROLE TITLE> role. I'm interested because you <WHAT THEY DO>.<CLEARANCE>"
    "\n\nI look forward to your response, "
    "thanks\n-<NAME>\n")


def my_name() -> str:
    """Your name for the note's sign-off: the first line of your resume when
    it looks like a name (five words or fewer), else nothing. (Your full name
    as you write it on applications, which the resume has; the profile's
    `name:` is a first name for the AI.)"""
    try:
        lines = [x.strip() for x in paths.RESUME.read_text().splitlines()]
    except OSError:
        return ""
    first = next((x for x in lines if x), "")
    return first if 0 < len(first.split()) <= 5 else ""


def needs_clearance(job: dict) -> bool:
    """True when this posting asks for a clearance at all, whether it wants one
    already active or only the ability to obtain: either way the applicant is
    asking to be sponsored, so the line belongs in the note."""
    return bool(CLEARANCE_RE.search(job.get("description") or ""))


def template() -> str:
    """The note wording. config/note_template.txt when present (mounted, so it
    is editable without a rebuild), else DEFAULT_TEMPLATE."""
    try:
        text = paths.NOTE_TEMPLATE.read_text(encoding="utf-8")
    except OSError:
        return DEFAULT_TEMPLATE
    return text if text.strip() else DEFAULT_TEMPLATE


WHAT = "<WHAT THEY DO>"
_WHAT_SENTENCE = re.compile(rf"[^.!?\n]*{WHAT}[^.!?\n]*[.!?]?")
_ASK = """Here is what a company says about itself. Finish this sentence, written to that company by someone applying for a job there:
"I'm interested because you ..."

Rules:
- Say what the company makes or does, and for whom, in plain everyday words.
- Use only what the text says. No praise, no numbers, no guesses.
- Start with a verb in the present tense, like make, build, run, sell or help. 6 to 18 words.
- If the text does not say what the company does, use an empty string.

Company: {name}
Text: {text}

Answer as JSON: {{"you": "..."}}"""


def checked(said, source: str) -> str:
    """Ollama's half sentence, or '' when it doesn't fit the note or says things the
    company's text doesn't."""
    said = re.sub(r"\s+", " ", str(said or "")).strip(" \"'.!,")
    said = re.sub(r"(?i)^you\s+", "", said)
    low = source.lower()
    words = re.findall(r"[a-z]{5,}", said.lower())
    known = sum(w[:5] in low for w in words)
    if not 3 <= len(said.split()) <= 25 or re.search(r"(?i)[<>`{}]|\b(i|my|me)\b", said) \
            or any(n not in low for n in re.findall(r"\d+", said)) \
            or known * 2 < len(words):
        return ""
    return said[:1].lower() + said[1:]


def what_they_do(job: dict) -> str:
    """'build software that helps clinics plan visits', from what the company says
    about itself. '' when that is switched off, nothing is known about the company,
    it only recruits for others, or Ollama can't be reached: a note never waits on it."""
    if WHAT not in template() or not settings.get_bool("note", "what_they_do", True):
        return ""
    from . import company, score            # both need libraries setup.py doesn't have
    try:
        look, cfg = company.Lookup(), settings.config()
        text = look.about(job)
        if not text or look.is_recruiter(job):
            return ""
        said = score.generate_json(score.ollama_host(cfg), cfg["models"]["judge"],
                                   _ASK.format(name=job.get("company"), text=text))
        return checked((said or {}).get("you"), text)
    except Exception as e:
        print(f"  ! the note leaves out what {job.get('company')} does: "
              f"{type(e).__name__}: {e}", flush=True)
        return ""


def render(job: dict, does: str = "") -> str | None:
    """Fill the template for one posting; `does` = what_they_do(). None when the
    result is empty, which keeps the same 'no note, carry on' contract the model
    path had."""
    text = template()
    if not does:
        text = _WHAT_SENTENCE.sub("", text)
    text = (text.replace(WHAT, does)
            .replace("<COMPANY>", str(job.get("company") or "").strip())
            .replace("<ROLE TITLE>", str(job.get("title") or "").strip())
            .replace("<NAME>", my_name())
            .replace("<CLEARANCE>",
                     clearance_line() if needs_clearance(job) else ""))
    # collapse only runs of spaces/tabs: paragraph breaks are part of the
    # wording, and an empty <CLEARANCE> would otherwise leave a double space
    text = re.sub(r"[ \t]{2,}", " ", text).strip()
    return (text[:NOTE_MAX_CHARS] + "\n") if text else None


def _cache_load() -> dict:
    try:
        d = json.loads(paths.NOTES.read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def for_job(job: dict, slot: str) -> str | None:
    """The note for this job: cached from a prior build if we have one, else
    freshly generated, then written to the slot folder as note.txt beside the
    resume. None means disabled or generation failed; the caller posts
    nothing and the build carries on."""
    if not enabled() or not wants_note(job):
        return None
    url = job.get("url") or ""
    notes = _cache_load()
    text = notes.get(url) if url else None
    if not text:
        # notes.json is read but no longer written: a rendered template is
        # reproducible, so caching it would only let stale wording outlive an
        # edit to note_template.txt. Hand-written entries already in the file
        # still win, which is how a one-off note for a specific posting is set.
        text = render(job, what_they_do(job))
        if not text:
            return None
    folder = paths.RESUMES / slot
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "note.txt").write_text(text + "\n")
    return text
