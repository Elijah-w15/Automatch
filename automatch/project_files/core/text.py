"""text.py: resume text cleanup shared by the app and the terminal tools.

Standard library only, because setup.py and edit.py run on the host, where the
app's packages may not be installed.
"""
from __future__ import annotations

import re
import unicodedata


def clean_text(s: str) -> str:
    s = "".join(c for c in s if unicodedata.category(c) != "Cf")
    return re.sub(r"\s+", " ", s).strip()


_ESCAPED = re.compile(r"\\([^\w\s])")     # JobSpy's markdown escapes: \- \& \. \+ \|


def unescape(s: str | None) -> str:
    """A scraped posting without JobSpy's backslash escapes ("AI\\-native",
    "B\\.S\\."), so a word or phrase in it can be matched as it reads."""
    return _ESCAPED.sub(r"\1", s or "")


def plain_401k(s: str) -> str:
    """'401(k)' and '401 (k)' as '401k': most postings write it with the brackets,
    and most people type it without."""
    return re.sub(r"(?i)(?<=\d)\s?\(([a-z])\)", r"\1", s)


_CONTACT = re.compile(
    r"[\w.+-]+@[\w-]+\.[\w.]+"                       # emails
    r"|(?:https?://|www\.)\S+"                       # urls
    r"|\b(?:github|linkedin)\.com/\S+"               # handles without scheme
    r"|(?:\+?\d{1,3}[-. ]*)?\(?\d{3}\)?[-. ]*\d{3}[-. ]*\d{4}"  # phones
    r"|•", re.I)


def strip_contact(text: str) -> str:
    """Resume minus contact boilerplate: EMBEDDING ONLY (the judge and
    the <tag> resume builder still see the full text). The first line is
    taken as the candidate's NAME, and every instance of that name is
    stripped. So company names elsewhere are never touched."""
    lines = text.splitlines()
    while lines and not lines[0].strip():            # docx exports often
        lines.pop(0)                                 # start with blank lines
    name = ""
    if lines and 0 < len(lines[0].split()) <= 5:     # 'John Doe' header line
        name = lines[0].strip()
        lines = lines[1:]
    body = "\n".join(lines)
    if name:
        body = re.sub(re.escape(name), " ", body, flags=re.I)
        for w in name.split():                       # first/last name alone
            if len(w) >= 3:
                body = re.sub(rf"(?i)(?<![a-z']){re.escape(w)}(?![a-z'])",
                              " ", body)
    return _CONTACT.sub(" ", body)


def strip_marker(text: str, marker: str) -> str:
    """Remove the marker and tidy the commas around it: the ONE place
    the comma rules live, for .txt and .docx alike."""
    for pat in (f", {marker}", f",{marker}", f"{marker}, ", f"{marker},",
                marker):
        text = text.replace(pat, "")
    return text


def word_match(needle: str, hay: str) -> bool:
    """Word-boundary, case-insensitive: 'int' must NOT match 'Maintenance'.
    Multi-word needles match as a TOGETHER phrase: 'project manager' hits
    'Senior Project-Manager' but not 'Project Coordinator ... Manager'."""
    pat = _phrase(needle)
    return bool(pat) and re.search(pat, hay) is not None


def _one(word: str) -> str:
    """'cooks' -> 'cook', 'bakeries' -> 'bakery', 'salesmen' -> 'salesman'. Only
    for comparing two words that both went through here."""
    if len(word) < 4:
        return word
    if word.endswith("men"):
        return word[:-2] + "an"
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith(("sses", "shes", "ches", "xes", "zes")):
        return word[:-2]
    return word if word.endswith(("ss", "us", "is")) else word.removesuffix("s")


def singular(text: str) -> str:
    return re.sub(r"[a-z]+", lambda m: _one(m.group()), text.lower())


def title_match(needle: str, title: str) -> bool:
    """word_match for job titles, where one and many are the same: 'line cook'
    hits 'Line Cooks - Downtown'."""
    return word_match(singular(needle), singular(title))


def _phrase(needle: str) -> str:
    words = needle.split()
    return words and (r"(?i)(?<![a-z0-9])" + r"[\s\-/]+".join(
        re.escape(w) for w in words) + r"(?![a-z0-9])") or ""


def cut_words(needles: list, hay: str) -> str:
    """The text without these words, found the way word_match finds them."""
    for n in sorted(needles, key=len, reverse=True):
        if _phrase(n):
            hay = re.sub(_phrase(n), " | ", hay)
    return hay
