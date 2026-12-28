"""workplace.py: is a job fully remote, hybrid or on site?

Read from the posting's own words, no AI. The job boards can't be trusted with it:
JobSpy calls a LinkedIn or Indeed job remote as soon as the word is anywhere in it,
also in "remote sensing" or "our remote offices". It matters for more than the
preference (`workplaces` in profile.yaml): a remote job may be anywhere, but a hybrid
one has you in the office some days, so it has to be within your miles like any other.
"""
from __future__ import annotations

import re

from .text import unescape

REMOTE, HYBRID, LOCAL = "remote", "hybrid", "local"
PLACES = (LOCAL, HYBRID, REMOTE)

# "remote" about something else than where you work
_OTHER = re.compile(
    r"(?i)\bremote(?:ly)?[\s-]+(?:sens\w+|access\w*|control\w*|monitor\w*|support\w*|desktop\w*|"
    r"server\w*|site\w*|office\w*|location\w*|area\w*|team\w*|system\w*|operat\w+|pilot\w*|"
    r"research|environment\w*|diagnos\w+|deposition\w*|device\w*|patient\w*|connect\w*|"
    r"troubleshoot\w*|communit\w+|region\w*|village\w*|terminal\w*|field)\b")
# every kind in one breath says nothing about this job
_ALL = re.compile(
    r"(?i)\b(?:remote|hybrid|on[\s-]?site|in[\s-]?(?:person|office))\b(?:\s+\w+)?"
    r"(?:\s*(?:,|/|&|\band\b|\bor\b)+\s*(?:fully\s+|\w+\s+)?"
    r"(?:remote|hybrid|on[\s-]?site|in[\s-]?(?:person|office))\b)+")
_NOT_REMOTE = re.compile(
    r"(?i)\b(?:not|no|non|isn't|cannot|can't|never)\b[^.\n]{0,40}\bremote(?:ly)?\b"
    r"|\bremote(?: work| option\w*)?\s+(?:is|are)\s+not\b")
_JOB = (r"(?:role|position|job|opportunit\w+|schedule|work(?:ing|place|er|ers)?|model|"
        r"environment|arrangement|setting|basis|option\w*|contract|employee\w*|candidate\w*)")
_HYBRID = re.compile(
    rf"(?i)\bhybrid[\s:;,()*/-]*(?:remote[\s/-]*)?{_JOB}\b|\bhybrid\b[\s(,:*-]*\d|#li-hybrid\b|\bhybrid\s+of\b"
    r"|\(\s*hybrid\b[^()\n]{0,30}\)|\b(?:is|are|be|of|local)\s+(?:an?\s+)?hybrid\b"
    r"|\b(?:location|type|model|arrangement|setting|workplace|schedule)\b[^\n.]{0,60}\bhybrid\b"
    r"|\b(?:partly|partially|occasional(?:ly)?)\s+remote\b"
    r"|\b(?:\d|one|two|three|four)(?:\s*(?:-|–|to)\s*\d)?\s+(?:remote\s+)?days?\b[^.\n]{0,25}"
    r"\b(?:in|at)[\s-]+(?:the\s+|our\s+)?office\b"
    r"|\b(?:\d|one|two|three|four)\s+(?:days?\s+(?:\w+\s+){0,3}remote|remote\s+(?:work)?days?)\b")
_REMOTE = re.compile(
    rf"(?i)\b(?:fully|100\s?%|completely|entirely|permanently|all)[\s-]+remote\b|#li-remote\b"
    rf"|\bremote[\s:,-]*(?:first\s+)?(?:\w+\s+)?{_JOB}\b"
    r"|\b(?:is|be)\s+(?:an?\s+)?(?:\w+\s+)?remote\b|\(remote\b[^)]{0,30}\)"
    r"|\b(?:location|type|workplace)\W{1,6}remote\b|\blocations?:[^\n.]{0,60}\bremote\b"
    r"|\bremote\W{1,4}(?:us|usa|u\.s\.|united states|anywhere|nationwide)\b"
    r"|\bwork(?:ing)?\s+(?:fully\s+)?remotely\s+from\b|\bwork\s+from\s+anywhere\b"
    r"|\bwork[\s-]from[\s-]home\s+(?:role|position|job|opportunity)\b")
_SAYS = re.compile(r"(?i)remote|work from home|wfh")


def of(job: dict) -> str:
    """REMOTE, HYBRID or LOCAL. A posting that says nothing is LOCAL: most jobs on
    site don't mention it."""
    if job.get("workplace") in PLACES:              # the site has a field for it
        return job["workplace"]
    head = _OTHER.sub(" ", unescape(f"{job.get('title') or ''} \n {job.get('location') or ''}"))
    if re.search(r"(?i)\bhybrid\b", head):
        return HYBRID
    if re.search(r"(?i)\bremote\b|\bwork from home\b", head):
        return REMOTE
    said = unescape(str(job.get("description") or "")).replace("*", "")
    body = _NOT_REMOTE.sub(" ", _ALL.sub(" ", _OTHER.sub(" ", said)))
    if _HYBRID.search(body):
        return HYBRID
    if _REMOTE.search(body):
        return REMOTE
    # marked remote although its text never says so: the board had it from the employer
    sure = job.get("site") not in ("indeed", "linkedin") or not _SAYS.search(said)
    return REMOTE if job.get("is_remote") is True and sure else LOCAL
