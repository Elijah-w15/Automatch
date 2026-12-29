"""tailor.py: per-job ATS resume building (ADVANCED feature).

config/resume_template.txt is the user's resume with the literal marker
<tag> in its skills line. The bot swaps the marker with ONE confirmed
keyword (the user said "yes, I have that"), title-cased to match the
rest of the skills line. On skip it removes the marker cleanly. When the original upload was a .docx (kept at
config/resume_template.docx) the output is a real .docx with the user's
formatting; otherwise plain .txt.

Per-run output layout: output/resumes/J01..J10 (and W1 for the wild
card), each holding a plainly-named resume.docx/.txt ready to upload
as-is, a matching resume.pdf (for sites that take PDF only), plus a
job.txt identifying the posting.

Confirmed skills persist in config/approvedskills.txt: once you say you
have a skill, you're never asked about it again and it auto-applies when
a future job wants it.
"""
from __future__ import annotations

import io
import math
import re
import shutil
import subprocess
import zipfile
from xml.sax.saxutils import escape

from . import paths, settings
from .text import singular, strip_marker

MARKER = "<tag>"
XML_MARKER = "&lt;tag&gt;"          # how <tag> appears inside docx XML

# How much skill text the one-line <tag> slot holds before the skills section
# wraps onto an extra line. It is a property of the resume in hand, so it lives
# in config/config.yaml (score.max_tag_chars) rather than in code: config/ is a
# mounted volume, so a new resume means editing one number and rerunning, with no
# docker rebuild. Re-measure after a template swap by growing the tag until the
# skills line wraps. This is THE definition of "fits", enforced by
# score.filter_candidates, approved_add and the !tag/approved-skill paths, so
# every route to the tag agrees.
DEFAULT_TAG_CHARS = 25


def max_tag_chars() -> int:
    """The cap in force right now (config.yaml score.max_tag_chars)."""
    return settings.get_int("score", "max_tag_chars", DEFAULT_TAG_CHARS)


def fits_tag(kw: str, most: int = 0) -> bool:
    """True if a skill is short enough for the one-line <tag> slot. `most`: a limit
    that isn't saved yet."""
    return len(kw.strip()) <= (most or max_tag_chars())


# The resume's skills line is Title Case ("Embedding Models, Cosine Similarity"),
# but skills arrive in whatever case they were written in: "inventory control" from
# a hand-edited approved list, or the posting's own casing for an LLM candidate.
# format_tag is THE definition of tag casing, and every route runs through it:
# approved_add stores it, score.filter_candidates offers it, and save re-applies it
# as a backstop, so the Discord button, the stored skill and the resume line always
# read the same. Case never changes the length, so fits_tag is unaffected.
_CASE_STOP = {"in", "of", "for", "and", "the", "with", "to", "a", "an",
              "on", "or", "at", "by", "via", "from", "into"}

# Spellings title case alone gets WRONG. Preserving what the writer typed covers
# an acronym that arrives capitalised ("SCADA systems"), but an LLM candidate
# copies the posting's prose, so "scada systems" would otherwise land as "Scada
# Systems" -- worse on an ATS line than the lowercase we started with. These are
# the authoritative spellings and they win over whatever case came in. ADD TO THIS
# LIST when a new acronym shows up. Entries must differ from their lowercase form
# by CASE ONLY, which _CANON's construction enforces, so length never changes and
# the fits_tag page-spill cap stays honest. Plain words (Docker, Linux, Ollama)
# don't belong here: capitalising already spells them right.
_CANON = {s.lower(): s for s in (
    "AI", "ML", "MLOps", "LLM", "RAG", "NLP", "OCR", "CV", "ETL", "ELT", "API",
    "SQL", "NoSQL", "AWS", "GCP", "GPU", "CPU", "HPC", "IoT", "IT", "CI", "CD",
    "QA", "QC", "UI", "UX", "ERP", "SAP", "MES", "LIMS", "SPC", "OEE", "TPM",
    "DOE", "RCA", "KPI", "ROI", "EHS", "GMP", "ISO", "OSHA", "PLC", "SCADA",
    "DCS", "HMI", "PID", "CNC", "CAD", "CAM", "CAE", "CFD", "FEA", "PCB", "HVAC",
    "PPE", "SDK", "CLI", "GUI", "FPGA", "RTOS", "PLM", "MRP", "HPLC", "NMR",
    "FTIR", "BOM", "JSON", "YAML", "HTML", "CSS", "REST", "VBA", "3D", "5S",
    "P&ID", "GD&T", "R&D", "PyMOL", "KiCAD", "MATLAB", "AutoCAD", "SolidWorks",
    "LabVIEW", "PyTorch", "TensorFlow", "NumPy", "SciPy", "GitHub", "GitLab",
    "PostgreSQL", "MySQL", "JavaScript", "TypeScript", "scikit-learn")}


def _cap(tok: str, first: bool) -> str:
    """One token title-cased. A known spelling wins outright; otherwise a token
    already carrying an interior capital is left exactly as written, so an
    unlisted acronym and OR (operations research) still survive; short
    connectors stay lowercase unless they lead."""
    if tok.lower() in _CANON:
        return _CANON[tok.lower()]
    if any(c.isupper() for c in tok[1:]):
        return tok
    if not first and tok.lower() in _CASE_STOP:
        return tok.lower()
    return tok[:1].upper() + tok[1:]


def format_tag(kw: str) -> str:
    """A skill title-cased to match the resume's skills line:
    "inventory control" -> "Inventory Control", "data-driven planning" ->
    "Data-Driven Planning", "AI/ML in marketing" -> "AI/ML in Marketing",
    "scada systems" -> "SCADA Systems"."""
    kw = kw.strip()
    if kw.lower() in _CANON:            # hyphenated names the splitter would
        return _CANON[kw.lower()]       # break apart, e.g. scikit-learn
    parts = re.split(r"([\s/\-]+)", kw)             # keeps the separators
    first = True
    for i in range(0, len(parts), 2):               # even slots are the words
        if parts[i]:
            parts[i] = _cap(parts[i], first)
            first = False
    return "".join(parts)


def template() -> str:
    if not paths.RESUME_TEMPLATE.exists():
        raise RuntimeError(
            "config/resume_template.txt is missing; rerun python3 setup.py "
            "and say yes to the advanced setup")
    t = paths.RESUME_TEMPLATE.read_text(encoding="utf-8")
    if MARKER not in t:
        raise RuntimeError(
            f"config/resume_template.txt has no {MARKER} marker; put {MARKER} "
            "inside the skills line where job keywords should go, e.g.\n"
            f"  SKILLS: Excel, {MARKER}, communication")
    return t


# ------------------------------------------------------ approved skills ----
def approved_raw(path=None) -> list[str]:
    """Approved skills as written (for display and matching). `path` picks a
    builder lane's own list (lanes.approved_path); default is the main one."""
    path = path or paths.APPROVED
    if path.exists():
        return [l.strip() for l in path.read_text(encoding="utf-8").splitlines()
                if l.strip()]
    return []


def approved_list(path=None) -> set[str]:
    """Lowercased skills the user already confirmed having."""
    return {s.lower() for s in approved_raw(path)}


def approved_add(kw: str, path=None, most: int = 0) -> bool:
    """Remember a confirmed skill; never ask about it again. Rejects (returns
    False) a skill too long for the one-page <tag> slot, so an over-long skill
    can never later auto-apply and spill the resume onto a second page."""
    path = path or paths.APPROVED
    kw = format_tag(kw)
    if not kw or not fits_tag(kw, most):
        return False
    if kw.lower() not in approved_list(path):
        lead = ""
        if path.exists():               # hand-edited file may lack the
            text = path.read_text(encoding="utf-8")     # trailing newline
            if text and not text.endswith("\n"):
                lead = "\n"
        with path.open("a", encoding="utf-8") as f:
            f.write(lead + kw + "\n")
    return True


def approved_remove(kw: str, path=None) -> bool:
    """Forget a skill; True if it was on the list."""
    path = path or paths.APPROVED
    keep = [l for l in approved_raw(path)
            if l.lower() != kw.strip().lower()]
    if len(keep) == len(approved_raw(path)):
        return False
    path.write_text("\n".join(keep) + ("\n" if keep else ""), encoding="utf-8")
    return True


def on_resume(kw: str, text: str) -> bool:
    """Whole-word, case-insensitive: is this skill already in the text?
    (THE canonical copy; score.py imports it too.)"""
    return re.search(rf"(?i)(?<![A-Za-z0-9]){re.escape(kw.strip())}"
                     rf"(?![A-Za-z0-9])", text) is not None


def listed_skills(text: str | None = None) -> list[str]:
    """The skills your resume already lists, one by one: what stands between the
    commas around <tag>, on its line and on the lines right above and below it
    ("Languages: Python, SQL"). [] without a resume template."""
    if text is None:
        text = (paths.RESUME_TEMPLATE.read_text(encoding="utf-8")
                if paths.RESUME_TEMPLATE.exists() else "")
    lines = text.splitlines()
    at = next((i for i, l in enumerate(lines) if MARKER in l), None)
    if at is None:
        return []
    first = last = at
    while first and "," in lines[first - 1]:
        first -= 1
    while last + 1 < len(lines) and "," in lines[last + 1]:
        last += 1
    out = []
    for line in lines[first:last + 1]:
        line = re.sub(r"^[^,:]*:", "", line)            # "Technical Skills:"
        for item in re.split(r"[,;|()•]", line):        # "LLM Pipelines (Ollama)"
            item = re.sub(r"(?i)^\s*and\s+|\.\s*$", "", item).strip()
            if item and item != MARKER and len(item.split()) <= 4:
                out.append(item)                        # longer = a sentence
    return out


def repeats(kw: str, listed: list) -> bool:
    """Whether a skill says again what the resume lists: "SQL Reporting" next to
    SQL, "LLMs" next to LLM Pipelines. One that ENDS in a listed skill is a kind of
    its own and stays: "Embedded Linux" next to Linux."""
    def plain(s: str) -> str:
        return re.sub(r"[\s-]+", " ", singular(s)).strip()
    end, new = r"(?![a-z0-9+#&])", plain(kw)
    for old in map(plain, listed):
        # one or two letters (C, R, Go, AI) begin too many other names
        if new == old or len(old) > 2 and re.match(re.escape(old) + end, new) \
                or len(new) > 2 and re.search(
                    r"(?<![a-z0-9+#&])" + re.escape(new) + end, old):
            return True
    return False


# words too generic to signal that a posting "wants" a multi-word skill
_TOKEN_STOP = {"in", "of", "for", "and", "the", "with", "to", "a", "an",
               "on", "or", "at", "by", "using", "based", "driven"}


def _sig_tokens(s: str) -> list[str]:
    """Significant tokens of a skill phrase (keeps C++/C#/A+); drops stopwords."""
    return [w for w in re.split(r"[^a-z0-9+#]+", s.lower())
            if w and w not in _TOKEN_STOP]


def wants_skill(skill: str, text: str) -> bool:
    """Heuristic: does this posting look like it wants `skill`? A one-word skill
    needs a whole-word literal hit; a multi-word skill needs MOST (>=60%, min 2)
    of its significant tokens present. Deliberately conservative: a false hit
    tags a resume with a skill the job did not ask for, and the auto path never
    asks the user, so we only fire on a strong signal."""
    toks = _sig_tokens(skill)
    if not toks:
        return False
    if len(toks) == 1:
        return on_resume(skill, text)
    hits = sum(1 for t in toks if re.search(
        rf"(?i)(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", text))
    return hits >= max(2, math.ceil(0.6 * len(toks)))


def best_wanted_approved(text: str, resume: str, path=None) -> str | None:
    """The strongest approved skill this posting fuzzily wants that is NOT
    already on the resume and fits the one-line tag. Lets the resume builder
    output a tailored keyword instead of a clean/null copy when the literal
    approved_hit (exact phrase in the description) missed it. None if nothing
    qualifies. Prefers the most specific match (most tokens)."""
    best, best_toks = None, -1
    for skill in approved_raw(path):
        if on_resume(skill, resume) or not fits_tag(skill):
            continue
        if wants_skill(skill, text):
            n = len(_sig_tokens(skill))
            if n > best_toks:
                best, best_toks = skill, n
    return best


# -------------------------------------------------------------- building ----
def _drop_listed(t: str, marker: str, choice: str, xml: bool = False) -> str:
    """When the tagged skill is ALSO a fixed entry on the marker's line (a
    lane tags Docker, and the template already lists it after Git), drop the
    fixed copy so the skill appears once, in the tag slot.
    'Git, Docker, and Excel' -> 'Git, and Excel'. Also handles the skill
    being the LAST item: 'Git, Linux, and Docker.' -> 'Git, and Linux.' Only
    that one line (in a docx, that one text run) is touched, never the
    rest."""
    i = t.find(marker)
    if i < 0:
        return t
    lo, hi = (">", "<") if xml else ("\n", "\n")
    s, e = t.rfind(lo, 0, i) + 1, t.find(hi, i)
    e = len(t) if e < 0 else e
    skill = re.escape(choice)
    line = re.sub(rf"(?i),\s*{skill}(?=\s*,|\.)", "", t[s:e])
    line = re.sub(rf"(?i),\s*([^,]+),\s*and\s+{skill}(?=\s*\.)",
                  r", and \1", line)
    return t[:s] + line + t[e:]


def render(choice: str | None) -> str:
    """Template text with <tag> replaced by the keyword (or removed cleanly)."""
    t = template()
    if choice:
        t = _drop_listed(t, MARKER, choice)
    return t.replace(MARKER, choice) if choice else strip_marker(t, MARKER)


def render_docx(choice: str | None) -> bytes | None:
    """Same swaps inside the ORIGINAL .docx (keeps all formatting). Returns
    None when there's no docx template or Word split the marker across
    XML runs; caller falls back to text output."""
    src = paths.RESUME_TEMPLATE_DOCX
    if not src.exists():
        return None
    try:
        zin = zipfile.ZipFile(src)
        xml = zin.read("word/document.xml").decode("utf-8")
    except (OSError, KeyError, zipfile.BadZipFile):
        return None
    if XML_MARKER not in xml:
        return None
    if choice:
        xml = _drop_listed(xml, XML_MARKER, escape(choice), xml=True)
    xml = (xml.replace(XML_MARKER, escape(choice)) if choice
           else strip_marker(xml, XML_MARKER))
    buf = io.BytesIO()
    # the package's index files go first, the order Word itself writes: Google
    # Docs exports put them last, and a file-type check that only looks at the
    # start of the zip may not recognize that as a Word document
    first = ("[Content_Types].xml", "_rels/.rels")
    names = zin.namelist()
    names = [n for n in first if n in names] + [n for n in names
                                                if n not in first]
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in names:
            zout.writestr(item, xml.encode("utf-8")
                          if item == "word/document.xml" else zin.read(item))
    return buf.getvalue()


# A private, fixed profile dir keeps headless LibreOffice from touching (and
# locking) a real user profile, and works when HOME is unset in the container.
# save() runs one job at a time, so a single shared dir never races.
_LO_PROFILE = "file:///tmp/automatch_libreoffice"


def _to_pdf(src, folder):
    """Best-effort convert the just-written resume (docx or txt) into
    resume.pdf beside it, so sites that only accept PDF work too. Uses
    headless LibreOffice for a faithful match to the .docx. A silent
    no-op returning None if LibreOffice is absent or the convert fails:
    the resume.docx/.txt already stands on its own."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if soffice is None:
        return None
    try:
        subprocess.run(
            [soffice, "--headless", f"-env:UserInstallation={_LO_PROFILE}",
             "--convert-to", "pdf", "--outdir", str(folder), str(src)],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    # soffice writes <stem>.pdf into outdir; normalise it to resume.pdf
    out = folder / (src.stem + ".pdf")
    if out.exists() and out.name != "resume.pdf":
        out = out.replace(folder / "resume.pdf")
    return out if out.exists() else None


def save_generic(tag: str, slot: str):
    """ONE resume for a whole lane (lanes.py): the template with `tag` in the
    skills slot (or a clean copy, the slot removed, when the lane has no tag),
    at output/resumes/<slot>/ as resume.docx (or .txt) plus a best-effort
    resume.pdf, with a job.txt saying what it is. Nothing per job: every
    posting in that lane gets this file."""
    folder = paths.RESUMES / slot
    folder.mkdir(parents=True, exist_ok=True)
    tag = format_tag(tag) if tag else None
    (folder / "job.txt").write_text(
        f"the {slot} lane's resume (one file for every job in that list)\n"
        f"tag: {tag or '(none; clean copy)'}\n")
    docx = render_docx(tag)
    if docx is not None:
        p = folder / "resume.docx"
        p.write_bytes(docx)
    else:
        p = folder / "resume.txt"
        p.write_text(render(tag))
    _to_pdf(p, folder)
    return p


def save(job: dict, choice: str | None, slot: str):
    """Build the per-job resume into output/resumes/<slot>/resume.docx
    (or .txt), a faithful resume.pdf beside it (for PDF-only upload
    forms), plus a job.txt saying which posting the folder belongs to.
    The resume is named plainly so it uploads to applications as-is.
    job.txt also carries the match score and the applied tag so a resume
    folder reads at a glance."""
    folder = paths.RESUMES / slot
    folder.mkdir(parents=True, exist_ok=True)
    # `score` is the final ranked number; cosine is the raw fit anchor and
    # startup jobs carry a flat boost, so both are noted and a near-perfect
    # score can't mislead at a glance
    note = []
    if job.get("cosine") is not None:
        note.append(f"cosine {job['cosine']}")
    if job.get("startup"):
        note.append("startup-boosted")
    note = f"  ({', '.join(note)})" if note else ""
    # last stop before the skills line: whatever route produced this keyword
    # (LLM candidate, approved skill, a choice replayed from resume_choices.json
    # written before casing was normalised), it gets the resume's Title Case here,
    # so the docx/txt/pdf and the tag line below can never disagree
    if choice:
        choice = format_tag(choice)
    # applied tag: the keyword you picked for this resume, plus any
    # already-approved skill the posting wanted (auto-applied)
    tag = choice or "(none; clean copy)"
    if job.get("approved_hit"):
        tag += f"   [approved skill wanted: {job['approved_hit']}]"
    (folder / "job.txt").write_text(
        f"{job.get('title', '')} @ {job.get('company', '')}\n"
        f"{job.get('url', '')}\n"
        f"score: {job.get('score')}{note}\n"
        f"tag: {tag}\n")
    docx = render_docx(choice)
    if docx is not None:
        p = folder / "resume.docx"
        p.write_bytes(docx)
    else:
        p = folder / "resume.txt"
        p.write_text(render(choice))
    _to_pdf(p, folder)          # best-effort resume.pdf alongside; never fatal
    return p                    # still the docx/txt: the primary upload file
