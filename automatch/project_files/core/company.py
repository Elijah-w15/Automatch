"""company.py: what a company actually does, for the AI scoring its jobs.

"Field Technician" means something different at a phone company, and a posting
often doesn't say. So each job's prompt gets a short background on its employer,
built from sources tied to the posting itself, never from guessing a domain
(gravitee.com is a snowboard shop; the real one is gravitee.io):

  1. the site the board links (Indeed's direct link, or the website listed on
     the company's LinkedIn page), its About or Mission page when it has one
  2. the description the board, LinkedIn or Built In gives for the company

Each company is fetched once and kept in output/companies.json, so repeat
employers cost nothing. Any failure just means no background: the job is then
judged from its posting alone, and a run is never stopped by this.
"""
from __future__ import annotations

import html
import json
import re
import time
import urllib.parse
from datetime import date, timedelta

import requests

from . import paths, settings

CACHE = paths.OUTPUT_DIR / "companies.json"
_UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 "
                     "Firefox/128.0", "Accept-Language": "en-US,en;q=0.9"}
_SUFFIX = {"inc", "llc", "ltd", "corp", "corporation", "co", "company", "the",
           "gmbh", "lp", "plc"}
_MIN_TEXT = 300       # shorter than this is a cookie wall or an empty shell
_RECRUITER = re.compile(r"(?i)\b(recruit(?:ing|ment|ers?)|staffing|talent "
                        r"acquisition|executive search|headhunt\w*)\b")
_TAGS = re.compile(r"(?is)<(script|style|noscript|svg|nav|header|footer|form)\b"
                   r".*?</\1>")


def _key(name: str) -> str:
    toks = re.findall(r"[a-z0-9]+", str(name or "").lower())
    return " ".join(t for t in toks if t not in _SUFFIX)


def _text(page: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(
        re.sub(r"<[^>]+>", " ", _TAGS.sub(" ", page)))).strip()


def _get(url: str) -> tuple[str, str]:
    r = requests.get(url, headers=_UA, timeout=15)
    r.raise_for_status()
    return r.url, r.text[:900_000]


def _about_link(base: str, page: str) -> str | None:
    """The site's own About or Mission page, from the links on its home page."""
    dom = urllib.parse.urlparse(base).netloc.replace("www.", "")
    best, best_score = None, 0
    for href, label in re.findall(r'(?is)<a\b[^>]*href="([^"#]+)"[^>]*>(.*?)</a>',
                                  page):
        words = re.sub(r"<[^>]+>", "", label).strip().lower()
        try:
            url = urllib.parse.urljoin(base, html.unescape(href))
            parts = urllib.parse.urlparse(url)
        except ValueError:
            continue    # a broken link on their page ("https://[menu-url]")
        if parts.netloc.replace("www.", "") != dom or len(words) > 30:
            continue
        score = 3 * bool(re.search(r"mission", words + parts.path, re.I)) \
            + 2 * bool(re.search(r"\babout\b|who we are|what we do|our story", words)) \
            + bool(re.search(r"about|who-we-are|what-we-do", parts.path, re.I))
        if re.search(r"(?i)career|job|news|blog|contact|team|investor|press",
                     parts.path):
            score -= 2
        if score > best_score:
            best, best_score = url, score
    return best


def _size(page: str) -> str:
    """'11-50' from a LinkedIn company page's "Company size", or ''."""
    m = re.search(r"(?s)about-us__size.{0,600}?([\d,]+(?:-[\d,]+|\+)?)\s+employees", page)
    return m.group(1) if m else ""


def smallest(size) -> int:
    """The least people a company of this stated size ('201-500', '10,000+', '11 to
    50') can have. 0 = nobody says."""
    m = re.search(r"\d[\d,]*", str(size or ""))
    return int(m.group().replace(",", "")) if m else 0


def _linkedin(url: str) -> tuple[str | None, str, str]:
    """(website, description, size) from a public LinkedIn company page."""
    _, page = _get(url)
    site, about = None, ""
    m = re.search(r'data-tracking-control-name="about_website"[^>]*href="([^"]+)"',
                  page) or re.search(
        r'href="([^"]+)"[^>]*data-tracking-control-name="about_website"', page)
    if m:
        link = html.unescape(m.group(1))
        site = (urllib.parse.parse_qs(urllib.parse.urlparse(link).query)
                .get("url") or [link])[0]
    for block in re.findall(
            r'(?s)<script type="application/ld\+json">(.*?)</script>', page):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        for item in data.get("@graph") or [data]:
            if isinstance(item, dict) and item.get("@type") == "Organization":
                about = about or str(item.get("description") or "")
                same = item.get("sameAs")
                if not site and isinstance(same, str) and "linkedin" not in same:
                    site = same
    return site, re.sub(r"\s+", " ", html.unescape(about)).strip(), _size(page)


class Lookup:
    """One per scoring run: loads the cache once, saves after each new company."""

    def __init__(self):
        self.max_chars = settings.get_int("company_context", "max_chars", 1500)
        self.delay = settings.get_int("company_context", "delay_seconds", 3)
        self.on = settings.get_bool("company_context", "enabled", True)
        self.linkedin_ok = True     # a block stops LinkedIn for this run only
        self.fetched = self.found = 0
        try:
            self.cache = json.loads(CACHE.read_text())
        except (OSError, ValueError):
            self.cache = {}

    def _stale(self, row: dict) -> bool:
        age = timedelta(days=(
            settings.get_int("company_context", "keep_days", 180) if row.get("text")
            else settings.get_int("company_context", "retry_days", 30)))
        return str(row.get("date") or "") < (date.today() - age).isoformat()

    def _fetch(self, job: dict) -> dict:
        about = _text(str(job.get("company_description") or ""))
        site = str(job.get("company_url_direct") or "").strip() or None
        link = str(job.get("company_url") or "")
        size = self._listed(job)
        if "linkedin.com" in link and self.linkedin_ok:
            try:
                found, blurb, people = _linkedin(link)
                site, about, size = site or found, about or blurb, size or people
            except requests.HTTPError as e:
                if e.response is not None and e.response.status_code in (429, 999):
                    self.linkedin_ok = False
                    print("  ! LinkedIn is limiting company lookups; skipping "
                          "them for the rest of this run", flush=True)
            except (requests.RequestException, ValueError):
                pass
            time.sleep(self.delay)
        elif "builtin.com/company" in link and not about:
            try:                # Built In links its own company page, not the site
                about = _text(_get(link)[1])[:800]
            except requests.RequestException:
                pass
        page_text = ""
        if site:
            try:
                base, home = _get(site)
                page_text = _text(home)
                link = _about_link(base, home)
                if link:
                    time.sleep(1)
                    _, page = _get(link)
                    text = _text(page)
                    if len(text) >= _MIN_TEXT:
                        page_text = text
            except (requests.RequestException, ValueError):
                pass    # ValueError: a redirect to an address that won't parse
        page_text = page_text if len(page_text) >= _MIN_TEXT else ""
        recruiter = bool(_RECRUITER.search(about[:600] or page_text[:600]))
        parts = []
        if size:
            parts.append(f"Employees: {size}.")
        if job.get("company_industry"):
            parts.append(f"Industry: {job['company_industry']}.")
        if recruiter:
            parts.append("This appears to be a recruiter or staffing firm, so "
                         "the actual employer may be a different company.")
        parts += [about, page_text]
        text = " ".join(p for p in parts if p)[:self.max_chars].strip()
        # industry alone says little: only keep it with something behind it
        return {"date": date.today().isoformat(), "site": site,
                "recruiter": recruiter, "size": size,
                "text": text if (about or page_text) else ""}

    @staticmethod
    def _listed(job: dict) -> str:
        size = str(job.get("company_num_employees") or "").strip()
        return size if re.search(r"\d", size) else ""

    def size(self, job: dict) -> str:
        """How many people work there ('11-50'), from the posting or what about()
        found, or '' when nobody says."""
        return self._listed(job) or str(
            (self.cache.get(_key(job.get("company"))) or {}).get("size") or "")

    def is_recruiter(self, job: dict) -> bool:
        return bool((self.cache.get(_key(job.get("company"))) or {}).get("recruiter"))

    def about(self, job: dict) -> str:
        """Background on this job's employer, or '' if none could be found."""
        if not self.on:
            return ""
        key = _key(job.get("company"))
        if not key:
            return ""
        row = self.cache.get(key)
        if not (row and row.get("text")) and not job.get("company_url") \
                and not job.get("company_url_direct"):
            # no link on this posting ("Acme"): another posting of the same
            # name may have one ("Acme Energy"), if exactly one matches. Not
            # cached, so it still works when this posting is judged first and
            # that one is found later
            kin = [v for k, v in self.cache.items()
                   if v.get("text") and k.startswith(key + " ")]
            if len(kin) == 1:
                return kin[0]["text"]
        if row is None or self._stale(row):
            try:
                row = self._fetch(job)
            except Exception as e:
                # the promise up top: whatever a stranger's web page throws, the
                # job is judged from its posting alone and the run carries on
                print(f"\n  ! no background for {job.get('company')}: "
                      f"{type(e).__name__}: {e}", flush=True)
                row = {"date": date.today().isoformat(), "site": None,
                       "recruiter": False, "text": ""}
            self.cache[key] = row
            self.fetched += 1
            self.found += bool(row["text"])
            paths.write_atomic(CACHE, json.dumps(self.cache, ensure_ascii=False))
        return row.get("text") or ""
