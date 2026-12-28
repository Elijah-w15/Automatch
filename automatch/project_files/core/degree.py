"""degree.py: which majors a posting asks for, read from its own words.

No AI. A posting's degree lines ("Bachelor's degree in Mechanical or Electrical
Engineering") are found by pattern, and the majors named in them are looked up
in config.yaml's score.major_adjust:

    major_adjust:
      mechanical: {adjust: 0.06, mine: true, words: [mechanical]}
      electrical: {adjust: -0.08, words: [electrical, electronics]}

rank.py adds the result to the score, so for a mechanical engineer a job
that names their degree ranks above the same job that doesn't. Like the level
(score.job_level), every answer can be traced to the words that produced it.

`auto` there means the table for_study() makes from what you studied. With an
empty table nothing is named and nothing is nudged.
"""
from __future__ import annotations

import difflib
import re

from .text import cut_words, unescape, word_match

# A sentence that talks about a degree. A parsing rule, not a preference (like
# the years pattern in score.py). BS / BA / MS count only in capitals, and "MS"
# never when it is the Microsoft in front of a product name.
_DEGREE = re.compile(
    r"(?i:\bbachelor(?:['’]?s)?\b|\bmaster['’]?s\b|\bmaster\s+of\b|\bdoctorate\b"
    r"|\bdegrees?\b|\bundergraduate\b|\bph\.?\s?d\b)"
    r"|\bBSN\b|\bMSN\b|\bBBA\b|\bMBA\b|\bBFA\b"
    r"|\bB\.?[SA]\.?(?![A-Za-z])|\bBSc\b|\bMSc\b|\bB\.?Eng\b|\bM\.?Eng\b"
    r"|\bM\.?S\.?(?![A-Za-z])(?!\s+(?:Office|Excel|Word|Project|PowerPoint|"
    r"Access|Teams|Windows|SQL|Outlook|Visio|Suite|Dynamics|365)\b)")
_SENTENCE = re.compile(r"[\n\r]+|(?<=[.;!?])\s+")
# "B.S. in Mechanical Engineering": the dots would end the sentence before the
# major, so dotted degrees are closed up (BS, MS, BA, PhD) before splitting
_DOTTED = re.compile(r"\b([BM])\.\s?(Sc|Eng|S|A)\b\.?|\b([Pp][Hh])\.\s?([Dd])\b\.?")
_BEFORE, _AFTER = 150, 250      # how much of a long sentence is read around the
                                # degree word: majors sit right beside it


def lines(desc: str | None) -> list[str]:
    """The parts of a posting that talk about a degree."""
    text = _DOTTED.sub(lambda m: "".join(g for g in m.groups() if g),
                       unescape(desc))
    out = []
    for sentence in _SENTENCE.split(text):
        m = _DEGREE.search(sentence)
        if m:
            out.append(sentence[max(0, m.start() - _BEFORE):m.end() + _AFTER].strip())
    return out


def _words(row) -> list[str]:
    words = row.get("words") if isinstance(row, dict) else None
    return [str(w) for w in words] if isinstance(words, (list, tuple)) else []


def majors(desc: str | None, spec: dict | None) -> list[str]:
    """The majors from `spec` (config's score.major_adjust) that the posting's
    degree lines name, in config order. Whole words, and a phrase must appear
    together: the same matcher `exclude` uses."""
    if not isinstance(spec, dict) or not spec:
        return []
    text = "\n".join(lines(desc))
    if not text:
        return []
    # "Industrial Design", when that is one you avoid, does not name "industrial"
    rest = cut_words([w for row in spec.values() if _avoided(row)
                      for w in _words(row)], text)
    return [str(name) for name, row in spec.items()
            if any(word_match(w, text if _avoided(row) else rest) for w in _words(row))]


def _avoided(row) -> bool:
    return isinstance(row, dict) and bool(row.get("avoid"))


def adjust(named: list | None, spec: dict | None) -> float:
    """The nudge for a posting naming these majors: one marked `mine: true`
    wins whatever else is listed (the door is open to you); otherwise the
    MILDEST of those named, since a posting open to mechanical or industrial
    graduates is as open as its widest door. One marked `avoid: true` counts when
    every other one named is a `far` away field. No major named: 0."""
    if not named or not isinstance(spec, dict):
        return 0.0
    mine, others, avoided, close = [], [], [], False
    rows = [spec[name] for name in named if isinstance(spec.get(name), dict)]
    if any(map(_avoided, rows)):
        # "Civil Engineering or a related engineering field" is about civil
        rows = [row for row in rows if not row.get("wide")]
    for row in rows:
        try:
            value = float(row.get("adjust") or 0.0)
        except (TypeError, ValueError):     # a typo in config must not stop a run
            continue
        if row.get("mine"):
            mine.append(value)
        elif _avoided(row):
            avoided.append(value)
        else:
            others.append(value)
            close |= value >= 0 and not row.get("far")
    if mine:
        return max(mine)
    if avoided and not close:
        return min(avoided)
    return max(others, default=0.0)


# ------------------------------------------------- from what you studied ----
MINE, AVOID = 0.1, -0.1         # to start with; `boosts:` in config.yaml (profile.BOOSTS)
WIDE = "engineering"            # says little beside the name of one kind of it

# (name, groups, words). `words` name the field in a posting's degree lines, so
# they are ones that hardly mean anything else there ("communication" would be
# a skill). The name itself also counts when YOU type it. Fields that share a
# group are close enough that a job asking for one is not held against the other;
# "any" is close to everything, because postings use the word so loosely.
FIELDS = (
    ("engineering", "engineering computing", ["engineering", "STEM"]),
    ("mechanical", "engineering", ["mechanical", "mechatronics"]),
    ("electrical", "engineering", ["electrical", "electronics", "electronic"]),
    ("computer engineering", "engineering computing", ["computer engineering"]),
    ("civil", "engineering building", ["civil", "structural engineering"]),
    ("construction", "building", ["construction management",
                                  "construction engineering", "construction science"]),
    ("architecture", "building", ["architectural", "degree in architecture"]),
    ("industrial", "engineering", ["industrial", "manufacturing engineering",
                                   "systems engineering"]),
    ("chemical", "engineering science", ["chemical"]),
    ("materials", "engineering science", ["materials science", "materials engineering",
                                          "metallurgy", "metallurgical"]),
    ("aerospace", "engineering", ["aerospace", "aeronautical", "aeronautics"]),
    ("biomedical", "engineering science", ["biomedical", "bioengineering"]),
    ("environmental", "engineering science", ["environmental science",
                                              "environmental engineering"]),
    ("computer science", "computing", ["computer science", "software engineering",
                                       "information systems", "information technology",
                                       "cybersecurity", "computer information"]),
    ("data science", "computing math", ["data science", "data analytics",
                                        "business analytics"]),
    ("math", "math science computing engineering", ["mathematics", "math",
                                                    "statistics"]),
    ("physics", "science math engineering", ["physics"]),
    ("chemistry", "science", ["chemistry", "biochemistry"]),
    ("biology", "science health", ["biology", "biological", "life science",
                                   "life sciences", "microbiology", "ecology",
                                   "genetics", "neuroscience", "zoology"]),
    ("agriculture", "science", ["agriculture", "agricultural", "agronomy",
                                "horticulture", "animal science", "food science"]),
    ("nursing", "health", ["nursing", "BSN", "MSN"]),
    ("health", "health", ["public health", "health administration", "health science",
                          "health sciences", "healthcare administration", "kinesiology"]),
    ("pharmacy", "health science", ["pharmacy"]),
    ("psychology", "people health", ["psychology", "behavioral science", "counseling"]),
    ("social work", "people", ["social work", "sociology", "human services"]),
    ("education", "people", ["degree in education", "early childhood education",
                             "elementary education", "special education"]),
    ("criminal justice", "people law", ["criminal justice", "criminology"]),
    ("political science", "people law", ["political science", "public policy",
                                         "public administration",
                                         "international relations"]),
    ("law", "law", ["juris doctor", "law degree", "legal studies", "paralegal"]),
    ("business", "any", ["business", "BBA", "MBA"]),
    ("accounting", "money", ["accounting", "accountancy"]),
    ("finance", "money", ["finance"]),
    ("economics", "money math people", ["economics"]),
    ("marketing", "media", ["marketing", "advertising"]),
    ("communications", "media", ["communications", "journalism", "public relations"]),
    ("english", "media", ["degree in english", "english literature"]),
    ("design", "media", ["graphic design", "visual design", "industrial design",
                         "interaction design", "fine arts", "BFA"]),
    ("human resources", "people", ["human resources", "human resource management"]),
    ("supply chain", "money", ["supply chain", "logistics"]),
    ("hospitality", "service", ["hospitality", "hotel management", "culinary"]),
    ("petroleum", "engineering science", ["petroleum", "petroleum geology"]),
    ("nuclear", "engineering science", ["nuclear engineering", "nuclear science"]),
    ("geology", "science engineering", ["geology", "geological", "geoscience",
                                        "geosciences", "earth science"]),
    ("geography", "science building", ["geography", "geographic information"]),
    ("urban planning", "building", ["urban planning", "city planning",
                                    "regional planning"]),
    ("nutrition", "health science", ["nutrition", "dietetics"]),
    ("veterinary", "health science", ["veterinary", "veterinary technology"]),
    ("dental", "health", ["dental", "dentistry"]),
    ("radiology", "health", ["radiology", "radiologic", "radiography", "sonography"]),
    ("therapy", "health", ["physical therapy", "occupational therapy",
                           "exercise science", "respiratory therapy"]),
    ("speech pathology", "health people", ["speech pathology", "audiology",
                                           "speech language pathology"]),
    ("medical laboratory", "health science", ["medical laboratory", "medical technology",
                                              "clinical laboratory"]),
    ("music", "arts media", ["degree in music", "musicology", "music education",
                             "music performance"]),
    ("theater", "arts media", ["theater", "theatre", "dance", "performing arts"]),
    ("film", "arts media", ["film production", "film studies", "cinematography"]),
    ("history", "people", ["degree in history", "historical studies"]),
    ("philosophy", "people", ["philosophy", "theology", "religious studies"]),
    ("anthropology", "people science", ["anthropology", "archaeology"]),
    ("languages", "people media", ["linguistics", "foreign language",
                                   "foreign languages", "modern languages"]),
)
# Looked for as well when the field is YOURS, up to two close ones at least: what a
# posting open to you often says instead. Not proof of what someone studied.
CLOSE = {
    "engineering": ["engineering technology"], "mechanical": ["electromechanical"],
    "computer engineering": ["computer hardware", "hardware engineering"],
    "civil": ["transportation engineering"], "architecture": ["bachelor of architecture"],
    "chemical": ["biochemical", "petrochemical"], "biomedical": ["biological engineering"],
    "environmental": ["environmental studies"], "physics": ["astrophysics",
    "physical science", "physical sciences"], "chemistry": ["chemical sciences",
    "physical sciences"], "pharmacy": ["pharmaceutical sciences", "PharmD"],
    "criminal justice": ["justice studies"], "accounting": ["CPA"],
    "finance": ["banking", "financial management"], "economics": ["finance", "econometrics"],
    "marketing": ["communications"], "english": ["creative writing", "journalism"],
    "human resources": ["labor relations"], "supply chain": ["operations management"],
    "petroleum": ["natural gas engineering"], "nuclear": ["radiological"],
    "geography": ["urban planning"], "nutrition": ["food science"],
    "veterinary": ["animal science"], "dental": ["dental hygiene"],
    "history": ["liberal arts"], "anthropology": ["sociology"],
}
# Said in degree lines about other things ("Education: a bachelor's", "fluent in
# English", "software architecture"), so alone they only count as "degree in ..."
LOOSE = {"architecture", "art", "arts", "communication", "design", "education",
         "english", "health", "history", "law", "music", "science", "languages",
         "management", "technology", "film", "therapy"}
_GENERAL = {"engineering", "engineer", "science", "sciences", "studies", "arts",
            "management", "administration", "technology", "applied", "general",
            "degree", "with", "design", "education", "development", "systems",
            "services", "health", "international", "social", "human", "public"}
_SPELLED = {w for f in FIELDS for x in (f[0], *f[2], *CLOSE.get(f[0], ()))
            for w in re.findall(r"[a-z]{5,}", x.lower())} | _GENERAL
# what is in a sentence about a degree and never in its name
_PROSE = re.compile(r"(?i)\b(?:i|i'm|my|me|we|at|from|was|have|had|got|studied|majored|"
                    r"minored|graduated|university|college|because|but|then)\b")
# "Bachelor of Science in", "BS in", "degree in", at the start of what was typed
_TITLE = re.compile(
    r"(?i)^(?:an?\s+)?(?:(?:bachelor|master|associate|doctor)(?:ate)?(?:['’]?s)?"
    r"(?:\s+degree)?(?:\s+of\s+(?:applied\s+)?(?:science|arts))?|degree|major(?:ed)?"
    r"|b\.?\s?sc?\.?|b\.?a\.?|m\.?\s?sc?\.?|m\.?a\.?|ph\.?\s?d\.?)\s+(?:(?:in|of)\s+)?")


def _spell(part: str) -> str:
    """What was typed, its slips put right: 'chemcial' reads as chemical. Only words
    of the table can be meant, and 'mechanic' is a word of its own, not a slip."""
    def fix(m):
        word = m.group().lower()
        if len(word) < 5 or word in _SPELLED:
            return m.group()
        near = difflib.get_close_matches(word, _SPELLED, 1, 0.85)
        return near[0] if near and near[0] not in word and word not in near[0] \
            else m.group()
    return re.sub(r"[A-Za-z]+", fix, part)


def _parts(text: str) -> list:
    """What someone typed as [(their phrase, its FIELDS, its groups)], one for each
    degree. In a sentence or a paragraph only the fields it names count, without a
    phrase: nobody's posting says 'I studied chemistry in Ohio'."""
    split = [_spell(_TITLE.sub("", " ".join(x.split()) + " ").strip())      # "BA": ""
             for x in re.split(r"[,;/\n]", str(text or ""))]
    prose = any(len(x.split()) > 6 or _PROSE.search(x) for x in split)
    out = []
    for part in filter(None, split):
        hits = [(w, f) for f in FIELDS for w in (f[0], *f[2]) if word_match(w, part)]
        # "industrial" inside "industrial design" is not the engineering field
        hits = [(w, f) for w, f in hits if not any(
            word_match(w, x) and len(w) < len(x) for x, _ in hits)]
        found = [f for f in FIELDS if any(f is g for _, g in hits)]
        groups = {g for f in found for g in f[1].split()}
        if len(found) > 1 or not prose and part.lower() != WIDE:
            # "Mechanical Engineering" is not all of it, "Mining Engineering" neither
            found = [f for f in found if f[0] != WIDE]
        if found or not prose:
            out.append(("" if prose else part, found, groups))
    return out


def _named(phrase: str, fields: list) -> list[str]:
    """What names this degree in a posting: their exact words, then the close ones."""
    low = phrase.lower()
    out = [f"degree in {low}" if low in LOOSE else low] if low else []
    out += [w for f in fields for w in (*f[2], *CLOSE.get(f[0], ()))]
    if not fields:                  # not in the table: "mining", of Mining Engineering
        out += [w for w in re.findall(r"[a-z]{4,}", low) if w not in _GENERAL]
    first = {}
    for w in out:
        first.setdefault(w.lower(), w)
    return list(first.values())


def _studied(text: str) -> tuple[list, list]:
    """(the FIELDS someone studied, what they typed that is none of them)."""
    known, other = [], []
    for phrase, fields, _ in _parts(text):
        known += [f for f in fields if f not in known]
        other += [phrase] if phrase and not fields else []
    return known, other


def looks_for(studied: str) -> list[str]:
    """The words that make a posting one for your field, for showing: your own,
    then the close ones. [] when no field was named, only a degree."""
    return list(dict.fromkeys(w for phrase, fields, _ in _parts(studied)
                              for w in _named(phrase, fields)))


def avoids(avoid, studied: str = "") -> dict:
    """{a degree to avoid, as typed: the words that name it in a posting}. That is
    its whole field, or only what was typed when that field is yours as well:
    Computer Science that stays away from Information Technology."""
    mine, _ = _studied(studied)
    out = {}
    for part in re.split(r"[,;/]", avoid if isinstance(avoid, str) else
                         ",".join(map(str, avoid or []))):
        part = _spell(_TITLE.sub("", " ".join(part.split()) + " ").strip())
        part = re.sub(r"(?i)\bengineer$", "engineering", part)
        known, words = _studied(part)
        for f in known:
            words = words + ([w for w in f[2] if word_match(w, part)] or [part]
                             if f in mine else f[2])
        if words:
            out[part] = words
    return out


def clash(avoid, studied: str) -> str:
    """The degree to avoid that is the one you have, or ''."""
    return next((part for part, words in avoids(avoid, studied).items()
                 if any(word_match(w, studied) for w in words)), "")


def for_study(studied: str, avoid=(), prefer: bool = True, mine_gets: float = MINE,
              avoided_gets: float = AVOID) -> dict:
    """The major_adjust table for someone who studied this, in their own words: a
    job naming their field moves up, one that doesn't stays where it is. Only the
    degrees to `avoid` move a job down, also without `prefer`. The other fields are
    in it as `far` or not, for telling whether an avoided one is the only way in."""
    parts = _parts(studied)
    known, other = _studied(studied)
    near = {g for *_, groups in parts for g in groups}
    away = avoids(avoid, studied)
    up = mine_gets if prefer else 0.0
    mine = {fields[0][0] if fields else phrase: _named(phrase, fields)
            for phrase, fields, _ in reversed(parts)}
    out = {x: {"adjust": up, "mine": True, "words": mine[x]} for x in other}
    for f in FIELDS:
        name, groups, words = f
        far = near and "any" not in groups and not near & set(groups.split())
        words = [w for w in mine.get(name, words) if not any(w in x for x in away.values())]
        out[name] = {"adjust": up, "mine": True, "words": words} if f in known else \
            {"adjust": 0.0, "far": bool(far), "words": words}
    out[WIDE]["wide"] = True
    for part, words in away.items():
        out[part.lower()] = {"adjust": avoided_gets, "avoid": True, "words": words}
    return out if known or other or away else {}
