"""bot.py: Discord bot (ADVANCED), the beat-the-ATS resume builder.

Commands (owner-only):
  !match     scrape + score + rank, then the resume builder
  !scrape    scrape + score + rank only; posts the top list
  !score     re-score the ALREADY scraped jobs (no scrape) + rank
  !build     resume builder on the ALREADY scraped + rated jobs:
             per job, click the skill button you have, Custom to type
             your own (it joins the approved list), or Skip; WaaS
             jobs also get a targeted application note (outreach.py)
  !output    the resume builder with no questions: every job that would ask
             about a new keyword gets a clean (skipped) resume, jobs that
             match an approved skill still get it. Typed with nothing
             running = !build without the questions; typed during a
             !match (scrape, score or mid-build) = the rest of that build
             runs without questions. Those skips are NOT saved, so a
             later !build can still ask about them
  !rate      grade the jobs you applied to (great / ok / bad + why), then the
             next few ranks under your list, then your other graded lists
             (config review.lists); the buttons under each resume and the
             "Done applying" button do the same thing (review.py)
  !lists     every extra list (bridge lists and other lanes) with links
  !now       how far along the scrape or the scoring is, and the time left
  !stats     your grades against what the scorer did, for changing a
             number by hand: Greats per list, what each search pulled,
             and how each major / level / distance was graded (stats.py)
  !model     show / switch the local scoring model
  !tag       show / add / remove approved skills
  !pause     stop the current run; progress is saved
  !kill      shut down the bot (every instance on this token); restart with automatch
  !edit      opens the setup window on your computer, your answers in it
             (!metric, !search, !resume, !discord, !config: on that page)
  !commands  help

Lanes (lanes.py: bridge lists and any other extra list): each lane's top list
is posted AFTER the resume builder finishes (!match / !build), or straight
after the main list on !scrape / !score, in profile order, with the one
resume to apply to all of them with: a clean copy of yours, or your template
with the lane's tag skill when it sets one. Skill questions are only asked
for the main top list, unless a lane sets `builder: true`.

Decisions persist: answered jobs are never re-asked (output/
resume_choices.json), confirmed skills live in config/approvedskills.txt
and auto-apply when future jobs want them.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import threading

import aiohttp
import discord
import requests

from .models import JUDGE_NAMES
from . import (lanes, outreach, paths, pipeline, progress, rank, review, score,
               sessions, settings, stats, tailor, timing)

# Defaults for the config.yaml keys this module reads. Each is looked up per
# call (settings caches on the file's mtime), so editing config.yaml applies on
# the next command with no bot restart.
DEFAULT_REPLY_TIMEOUT = 600     # seconds to wait for a button click
# The judge models !model <n> offers; config.yaml models.tiers overrides this list
# What to do about a login that couldn't be repaired by itself. With start.py there
# (the usual way), one click opens the sign-in window on your computer.
SESSION_ASK = ("the site wants you to sign in again. click **Sign in on my computer**: a "
               "window opens there, and the run goes on once you are in.\n"
               "or take **scrape without it** to skip that site this run.\n"
               "no timer on this one: it waits until you answer.")
SESSION_FIX = ("a new login needs a browser, so it has to happen on the PC:\n"
               "1. in the project_files folder run "
               "`python3 start.py --cookies` (it repairs the login by itself, "
               "and opens a window only if the site wants you to sign in)\n"
               "2. hit **re-check** below\n"
               "or take **scrape without it** to skip that site this run.\n"
               "no timer on this one: it waits until you answer.")


def _reply_timeout() -> int:
    return settings.get_int("bot", "reply_timeout_seconds",
                            DEFAULT_REPLY_TIMEOUT)


def _judge_tiers() -> list:
    return settings.get_list("models", "tiers", JUDGE_NAMES)


def _write_judge(model: str) -> None:
    """Persist the chosen judge to config.yaml so it survives a bot restart."""
    try:
        lines = paths.CONFIG.read_text().splitlines()
    except OSError:
        return
    for i, line in enumerate(lines):
        if line.strip().startswith("judge:"):
            indent = line[:len(line) - len(line.lstrip())]
            lines[i] = f'{indent}judge: "{model}"'
            paths.CONFIG.write_text("\n".join(lines) + "\n")
            return


def _model_pulled(host: str, model: str) -> bool:
    try:
        tags = requests.get(f"{host}/api/tags",
                            timeout=10).json().get("models", [])
    except (requests.RequestException, ValueError):
        return False
    base = model.split(":")[0]
    return any(m.get("name") == model or m.get("name", "").split(":")[0] == base
               for m in tags)


def _pull(host: str, model: str) -> None:
    # stream=False: one blocking call that returns when the pull completes
    requests.post(f"{host}/api/pull", json={"model": model, "stream": False},
                  timeout=None).raise_for_status()


def _top_jobs(lane: str | None = None) -> list[dict]:
    """Top matches joined with their full descriptions (and source site,
    which gates the application note) from the raw scrape."""
    src = paths.MATCHES_JSON if lane is None else paths.lane_matches(lane)
    if not src.exists():
        return []
    data = json.loads(src.read_text())
    matches = data["matches"]
    if lane is None:
        n = settings.build_top_n()
        rows = matches[:n] + [r for r in matches[n:] if r.get("wildcard")]
    else:
        rows = matches          # a lane file already holds its top_n
    raw = {j.get("job_url") or "": j for j in paths.read_jsonl(paths.JOBS)}
    for r in rows:
        j = raw.get(r["url"], {})
        r["description"] = j.get("description") or ""
        r["site"] = j.get("site") or ""
    return rows


def _lane_lists() -> list[dict]:
    """Every lane list rank.py wrote, in profile order: {name, tag, rows,
    builder, resume}. Each file already holds that lane's top_n, so nothing
    is sliced here. Missing or garbled files are skipped: a lane list is a
    bonus, never a blocker."""
    out = []
    for p in paths.OUTPUT_DIR.glob(paths.LANE_MATCHES_GLOB):
        try:
            data = json.loads(p.read_text())
            rows = data.get("matches") or []
        except (OSError, ValueError, AttributeError):
            continue
        out.append({"name": str(data.get("lane")
                                or p.stem.removeprefix("matches_")),
                    "tag": str(data.get("tag") or ""), "rows": rows,
                    "builder": bool(data.get("builder")),
                    "resume": str(data.get("resume") or ""),
                    "order": int(data.get("order") or 99)})
    return sorted(out, key=lambda d: (d["order"], d["name"]))


def _lane_line(i: int, r: dict) -> str:
    """One job in a lane post. Labels are facts from the posting (rank.py),
    shown so you know what you are applying to; they are never scored."""
    bits = []
    if r.get("team"):
        bits.append(r["team"])
    if r.get("pay") and "healthcare" in r:
        bits.append(f"💵 {r['pay']}")
    if "healthcare" in r:
        bits.append(f"🏥 health coverage: {r['healthcare']}")
    score = f"[{r['score']}] "
    star = "⭐ " if r.get("preferred") else ""
    return (f"`{i}.` {star}{score}{r['title'][:80]} @ "
            f"{str(r['company'])[:40]}{_level(r)}"
            + "".join(f" · {b}" for b in bits) + f"\n<{r['url']}>")


def _level(r: dict) -> str:
    """' (level 2)' after a job's company, or nothing on a row with no
    level."""
    return f" ({r['level']})" if r.get("level") else ""


def _choices() -> dict:
    """Per-job decisions: url -> keyword string ('' = skipped)."""
    try:
        return json.loads(paths.CHOICES.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def _choices_save(c: dict) -> None:
    paths.CHOICES.write_text(json.dumps(c, indent=1, ensure_ascii=False))


async def _send(ch, text: str):
    """Discord caps messages at 2000 chars; chunk long ones, at a line break
    when there is one, so a job line is never cut in half."""
    while text:
        cut = len(text) if len(text) <= 1900 else (text.rfind("\n", 0, 1900) + 1
                                                  or 1900)
        await ch.send(text[:cut])
        text = text[cut:]


class CustomSkill(discord.ui.Modal, title="Your own skill for this job"):
    """The box the Custom button opens: type a skill that fits this job.
    It goes on this resume AND the approved list, so later jobs that want
    it get it without asking."""

    skill = discord.ui.TextInput(label="skill", placeholder="e.g. Python",
                                 max_length=80)

    def __init__(self, view: "KeywordView"):
        super().__init__(timeout=_reply_timeout())
        self.view = view

    async def on_submit(self, inter: discord.Interaction):
        kw = " ".join(str(self.skill.value).split())
        if not kw:
            await inter.response.send_message("empty; pick again",
                                              ephemeral=True)
            return
        if not tailor.fits_tag(kw):
            # the question stays open: press Custom again with a shorter one
            await inter.response.send_message(
                f"**{kw}** is too long for the one-line skills slot (keep it "
                f"to {tailor.max_tag_chars()} characters); press Custom "
                "again", ephemeral=True)
            return
        v = self.view
        if v.choice is not None or v.is_finished():
            await inter.response.send_message("that question already closed",
                                              ephemeral=True)
            return
        v.choice = kw
        for c in v.children:
            c.disabled = True
        await inter.response.edit_message(view=v)
        v.stop()


class KeywordView(discord.ui.View):
    """Numbered keyword buttons + Custom (type your own) + Skip: click
    instead of typing."""

    def __init__(self, cands: list[str], owner_id):
        super().__init__(timeout=_reply_timeout())
        self.choice = None          # keyword, "" for skip, None = timeout
        self.owner_id = owner_id
        self.message = None
        for n, kw in enumerate(cands, 1):
            self._add(f"{n}: {kw[:74]}", kw, discord.ButtonStyle.primary)
        custom = discord.ui.Button(label="Custom: type my own",
                                   style=discord.ButtonStyle.success)

        async def ask(inter: discord.Interaction):
            if inter.user.id != self.owner_id:
                await inter.response.defer()
                return
            await inter.response.send_modal(CustomSkill(self))

        custom.callback = ask
        self.add_item(custom)
        self._add("Skip (none of these)", "", discord.ButtonStyle.secondary)

    def _add(self, label: str, value: str, style):
        btn = discord.ui.Button(label=label[:80], style=style)

        async def cb(inter: discord.Interaction):
            if inter.user.id != self.owner_id:
                await inter.response.defer()    # not your session
                return
            self.choice = value
            for c in self.children:
                c.disabled = True
            await inter.response.edit_message(view=self)
            self.stop()

        btn.callback = cb
        self.add_item(btn)

    async def on_timeout(self):
        if self.message:
            for c in self.children:
                c.disabled = True
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


class ConfirmView(discord.ui.View):
    """Owner-only yes/no confirm for a destructive action (e.g. !flush)."""

    def __init__(self, owner_id):
        super().__init__(timeout=60)
        self.confirmed = False      # True only when the owner clicks the danger button
        self.owner_id = owner_id
        self.message = None
        self._add("Flush everything", True, discord.ButtonStyle.danger)
        self._add("Cancel", False, discord.ButtonStyle.secondary)

    def _add(self, label: str, value: bool, style):
        btn = discord.ui.Button(label=label, style=style)

        async def cb(inter: discord.Interaction):
            if inter.user.id != self.owner_id:
                await inter.response.defer()    # not your prompt
                return
            self.confirmed = value
            for c in self.children:
                c.disabled = True
            await inter.response.edit_message(view=self)
            self.stop()

        btn.callback = cb
        self.add_item(btn)

    async def on_timeout(self):
        if self.message:
            for c in self.children:
                c.disabled = True
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


class SessionView(discord.ui.View):
    """A dead login, asked about instead of announced.

    timeout=None on purpose. This fires exactly when you have stepped away
    from the PC, and a countdown here is what used to turn "your login
    died" into a run quietly missing a whole job site: the buttons wait."""

    def __init__(self, owner_id, can_open: bool = False):
        super().__init__(timeout=None)
        self.choice = None          # "window" | "recheck" | "skip" | "cancel"
        self.owner_id = owner_id
        self.message = None
        if can_open:
            self._add("Sign in on my computer", "window", discord.ButtonStyle.primary)
        else:
            self._add("I signed in: re-check", "recheck",
                      discord.ButtonStyle.primary)
        self._add("Scrape without it", "skip", discord.ButtonStyle.secondary)
        self._add("Cancel the run", "cancel", discord.ButtonStyle.danger)

    def _add(self, label: str, value: str, style):
        btn = discord.ui.Button(label=label, style=style)

        async def cb(inter: discord.Interaction):
            if inter.user.id != self.owner_id:
                await inter.response.defer()    # not your prompt
                return
            self.choice = value
            for c in self.children:
                c.disabled = True
            await inter.response.edit_message(view=self)
            self.stop()

        btn.callback = cb
        self.add_item(btn)


_RATED = "📝"        # leads the line a grade adds under a job's resume
_WHY = "❓"          # leads the "why" question while it is open


def _list_date() -> str:
    """The day the current main list was ranked: where its grades are filed."""
    try:
        data = json.loads(paths.MATCHES_JSON.read_text())
    except (OSError, ValueError):
        data = {}
    return review.list_date(data)


class ReviewUI:
    """The grading buttons. core/review.py holds what they save.

    A button carries its whole meaning in its custom_id and is answered by
    `handle` (from on_interaction), never by a callback on a View object. So a
    button posted before a bot restart still works after it, and nothing here
    waits on a timer: you can apply for three hours and then tap.

      am:g:<where>:<job>:<grade>   great | ok | bad | skip | later. skip is
                                   "can't judge it" (taken down, site won't
                                   load): saved for good, counted as nothing,
                                   no why asked. where is `j` for
                                   the buttons under a job's resume (they stay
                                   and can change the grade) or `r` for a review
                                   card (the next card follows)
      am:w:<where>:<job>:<knob>    why, asked after an ok or a bad. Each
                                   reason is a switch (tap on, tap again off)
                                   and is saved the moment it is tapped; the
                                   last button (knob `none`) closes the
                                   question: "Done", or "No reason" while
                                   nothing is picked
      am:start                     Done applying: start review
      am:best:<date>               the best-3 dropdown; am:bestskip:<date>
    """

    STYLES = {"great": discord.ButtonStyle.success,
              "ok": discord.ButtonStyle.primary,
              "bad": discord.ButtonStyle.danger}
    NAMES = {"great": "Great", "ok": "OK", "bad": "Bad"}
    GREY = discord.ButtonStyle.secondary

    def __init__(self, owner: dict):
        self.owner = owner
        self.later: set = set()     # put off this sitting; `!rate` forgets it
        self.open = None            # job id of the review card awaiting a tap
        self.open_msg = None        # ...and that card's message
        self.day = None             # the list this sitting covers (newest)
        self.everything = False     # `!rate all`: older lists' leftovers too

    # ---- the buttons ---------------------------------------------------- #
    @staticmethod
    def _view(buttons: list) -> discord.ui.View:
        view = discord.ui.View(timeout=None)
        for label, cid, style in buttons:
            view.add_item(discord.ui.Button(label=label[:80], custom_id=cid,
                                            style=style))
        return view

    def grade_view(self, where: str, job_id: str, chosen=None):
        btns = [(self.NAMES[g], f"am:g:{where}:{job_id}:{g}",
                 self.STYLES[g] if chosen in (None, g) else self.GREY)
                for g in review.GRADES]
        # the posting was taken down or won't load: nothing to grade
        btns.append(("Skip", f"am:g:{where}:{job_id}:{review.SKIP}", self.GREY))
        if where == "r":
            btns.append(("Later", f"am:g:r:{job_id}:later", self.GREY))
        return self._view(btns)

    def reason_view(self, where: str, job_id: str, picked=()):
        """The why buttons. The picked ones are green; any number can be on."""
        btns = [(label, f"am:w:{where}:{job_id}:{knob}",
                 discord.ButtonStyle.success if knob in picked else self.GREY)
                for label, knob in review.reasons()]
        btns.append(("Done" if picked else "No reason",
                     f"am:w:{where}:{job_id}:{review.NO_REASON}",
                     discord.ButtonStyle.primary if picked else self.GREY))
        return self._view(btns)

    def start_view(self):
        return self._view([("Done applying: start review", "am:start",
                            discord.ButtonStyle.success)])

    def best_view(self, date: str, jobs: list):
        most = min(review.best_picks(), len(jobs))
        nos = review.numbers(date)      # "12. Title @ Company": the number
        view = discord.ui.View(timeout=None)    # that sat above its resume
        view.add_item(discord.ui.Select(
            custom_id=f"am:best:{date}", placeholder=f"pick up to {most}",
            min_values=1, max_values=most,
            options=[discord.SelectOption(
                label=review.named(e, nos.get(e["jid"]))[:100],
                value=e["jid"]) for e in jobs]))
        view.add_item(discord.ui.Button(label="Skip",
                                        custom_id=f"am:bestskip:{date}",
                                        style=self.GREY))
        return view

    @staticmethod
    def rated_line(grade: str, knobs=None) -> str:
        if grade == review.SKIP:
            return f"{_RATED} skipped (taken down or would not load): not graded"
        why = review.reason_text(knobs)
        return f"{_RATED} rated **{grade}**" + (f" ({why})" if why else "")

    # ---- the flow ------------------------------------------------------- #
    async def start(self, ch, everything: bool = False) -> None:
        """`!rate`, or the Done applying button: each ungraded job of the
        newest list, one card at a time. `!rate all` carries on into the
        leftovers of older lists (review.backlog_days back)."""
        self.later.clear()
        self.open = None
        self.day = (review.dates() or [None])[0]
        self.everything = everything
        await self.advance(ch)

    def _day(self):
        """The list being reviewed. After a bot restart nothing was started
        here, so a tap on an old card falls back to the newest list."""
        return self.day or (review.dates() or [None])[0]

    def _card(self, job: dict, left=None) -> str:
        return review.card(job, left, self._day())

    async def advance(self, ch) -> None:
        if self.open is not None:       # a card is already waiting for a tap
            return
        todo = await asyncio.to_thread(
            review.pending, set(self.later),
            None if self.everything else self._day())
        if todo:
            job = todo[0]
            self.open = job["jid"]
            self.open_msg = await ch.send(
                self._card(job, left=len(todo)),
                view=self.grade_view("r", job["jid"]))
            return
        await self.finish(ch)

    async def finish(self, ch) -> None:
        day = self._day()
        if day is None:
            await ch.send("nothing to rate yet: `!match` (or `!build`) posts "
                          "the jobs first")
            return
        if review.best_picks() and review.best_for(day) is None:
            cands = review.best_candidates(day)
            if len(cands) >= 2:
                most = min(review.best_picks(), len(cands))
                await ch.send("**last step**: which were the best of this "
                              f"list? pick up to {most}, or skip",
                              view=self.best_view(day, cands))
                return
        await self._wrap_up(ch, day)

    async def _wrap_up(self, ch, day: str) -> None:
        text = review.summary(day)
        if self.later:
            text += (f"\n{len(self.later)} put off for later: `!rate` brings "
                     "them back")
        older = sum(1 for e in review.pending(set(self.later))
                    if e.get("date") != day)
        if older:
            text += (f"\n{older} still ungraded from earlier lists: "
                     "`!rate all` goes through them")
        await _send(ch, text)

    # ---- one tap -------------------------------------------------------- #
    async def handle(self, inter) -> None:
        cid = str((inter.data or {}).get("custom_id") or "")
        if not cid.startswith("am:"):
            return                       # some other View's button
        if self.owner["id"] is not None and inter.user.id != self.owner["id"]:
            await inter.response.defer()    # not your session
            return
        ch = inter.channel or inter.message.channel
        parts = cid.split(":")
        kind = parts[1] if len(parts) > 1 else ""
        if kind == "start":
            await inter.response.edit_message(view=None)
            await self.start(ch)
        elif kind == "g" and len(parts) == 5:
            await self._grade(inter, ch, parts[2], parts[3], parts[4])
        elif kind == "w" and len(parts) == 5:
            await self._why(inter, ch, parts[2], parts[3], parts[4])
        elif kind in ("best", "bestskip") and len(parts) == 3:
            picks = list((inter.data or {}).get("values") or []) \
                if kind == "best" else []
            review.best(parts[2], picks)
            nos = review.numbers(parts[2])
            names = [review.named(e, nos.get(e["jid"]))
                     for e in review.offered(parts[2]) if e["jid"] in picks]
            await inter.response.edit_message(
                content=("**best of the list**: " + "; ".join(names)) if names
                else "best of the list: skipped", view=None)
            await self._wrap_up(ch, parts[2])
        else:
            await inter.response.defer()

    def _base(self, inter, where: str, job: dict) -> str:
        """The message without anything a grade added to it."""
        if where == "r":
            return self._card(job)
        return re.split(rf"\n(?:{_RATED}|{_WHY}) ", inter.message.content or "")[0]

    async def _gone(self, inter) -> None:
        await inter.response.edit_message(view=None)
        await (inter.channel or inter.message.channel).send(
            "that job's record is no longer on file, so it can't be rated")

    async def _grade(self, inter, ch, where, job_id, grade) -> None:
        job = review.find(job_id)
        if job is None:
            await self._gone(inter)
            return
        if grade == "later":
            self.later.add(job_id)
            await inter.response.edit_message(
                content=self._card(job) + "\n⏭️ later", view=None)
            await self._next(ch, job_id)
        elif grade not in review.ANSWERS:
            await inter.response.defer()
        else:
            review.grade(job_id, grade)
            if grade in ("great", review.SKIP):     # no why to ask
                await self._settle(inter, ch, where, job, grade, None)
                return
            await inter.response.edit_message(
                content=self._asking(inter, where, job, grade),
                view=self.reason_view(where, job_id))

    def _asking(self, inter, where, job, grade) -> str:
        ask = "what held it back?" if grade == "ok" else "what was wrong?"
        return (f"{self._base(inter, where, job)}\n{_WHY} **{grade}**: {ask} "
                "pick every one that applies, then **Done**")

    async def _why(self, inter, ch, where, job_id, knob) -> None:
        job = review.find(job_id)
        was = review.state().get(job_id) or {}
        grade = was.get("grade")
        if job is None or grade is None:
            await self._gone(inter)
            return
        picked = list(was.get("reasons") or [])
        if knob == review.NO_REASON:        # Done / No reason: close the question
            if was.get("reasons") is None:
                review.reason(job_id, [])   # asked, and answered "none"
            await self._settle(inter, ch, where, job, grade, picked)
            return
        # a reason is a switch. Saved on every tap, so two reasons tapped and
        # Done never pressed are still two reasons on file
        picked = [k for k in picked if k != knob] if knob in picked \
            else picked + [knob]
        review.reason(job_id, picked)
        picked = (review.state().get(job_id) or {}).get("reasons") or []
        await inter.response.edit_message(
            content=self._asking(inter, where, job, grade),
            view=self.reason_view(where, job_id, picked))

    async def _settle(self, inter, ch, where, job, grade, knobs) -> None:
        text = f"{self._base(inter, where, job)}\n{self.rated_line(grade, knobs)}"
        if where == "j":
            # under a resume the buttons stay, so a grade can be changed
            await inter.response.edit_message(
                content=text, view=self.grade_view("j", job["jid"], grade))
            if self.open == job["jid"]:
                # the same job's review card was open below: close it out
                # there too, or the review would sit waiting on a graded job
                try:
                    await self.open_msg.edit(
                        content=f"{self._card(job)}\n"
                                f"{self.rated_line(grade, knobs)}", view=None)
                except (discord.HTTPException, AttributeError):
                    pass
                await self._next(ch, job["jid"])
            return
        await inter.response.edit_message(content=text, view=None)
        await self._next(ch, job["jid"])

    async def _next(self, ch, job_id: str) -> None:
        if self.open == job_id:
            self.open = None
        await self.advance(ch)


# in the terminal, once the bot is on
READY = """
The bot is on. Open Discord: it should have DMed you. Send it:

  !match      to start a run
  !commands   for a list of everything you can send it

Keep this terminal open while you use the bot.
"""
NO_DM = """
The bot is on, but Discord didn't let it message you ({}).
  1. The bot has to be in a server that you are in too.
  2. Right-click that server's icon, open Privacy Settings and turn ON Direct Messages.
  3. Your user ID has to be right. The Discord Bot page of the setup window can send
     you a test message:  python3 start.py --setup
Then start automatch again.
"""

HELP = ("**commands**\n"
        "`!match`: scrape + score + rank, then the resume builder\n"
        "`!scrape`: scrape + score + rank only; posts the top list\n"
        "`!score`: re-score the already-scraped jobs (no new scrape) + rank; "
        "use after changing your metrics or resume\n"
        "`!build`: resume builder on the already scraped + rated jobs "
        "(do-you-have-this-skill, one at a time; **Custom** lets you type "
        "your own skill for that job, and it joins your approved skills; "
        "Work at a Startup jobs "
        "also get a targeted why-you-want-to-work-here note to copy)\n"
        "`!output`: the resume builder with no questions: approved skills "
        "still go on, every other job gets a clean resume. type it with "
        "nothing running (= `!build` without questions) or during a "
        "`!match`/`!build` (the rest of that run stops asking)\n"
        "`!rate`: grade the jobs you applied to (great / ok / bad, and why; "
        "Skip for one that was taken down or would not load), "
        "then the next few ranks under your list, then your other graded "
        "lists (`review.lists` in config.yaml). same as the buttons under "
        "each resume and the **Done applying** button. `!rate all` also "
        "goes back through anything left ungraded on earlier lists\n"
        "`!lists`: every extra list (your bridge lists and other lanes) with "
        "links and the resume to apply with, any time\n"
        "`!now`: how far along the run is and how long the PC stays busy "
        "(`scoring 40/212, 172 left, about 1h 25m`)\n"
        "`!stats`: your grades against what the scorer did (Greats per list, "
        "what each search pulled, how each major, level and distance was "
        "graded), for changing a number in config.yaml by hand. `!stats 30` "
        "= the last 30 days, `!stats all` = everything\n"
        "`!tag`: show your approved skills\n"
        "`!tag <skill>`: add a skill (auto-applies, never asked again)\n"
        "`!tag remove <skill>`: forget one\n"
        "`!model` / `!model <n>`: show or switch the local scoring model "
        "(re-scores on your next `!scrape`)\n"
        "`!pause` (or `!stop`): stop the current scrape/score run; progress "
        "is saved and `!scrape` resumes it\n"
        "`!kill`: shut down the bot, every instance on this token; restart "
        "with `automatch`\n"
        "`!flush`: wipe ALL scraped jobs, scores and matches for a clean "
        "slate (your profile + approved skills are kept); `!scrape` then "
        "starts fresh\n"
        "extra lists (bridge lists, set up with `!edit`): each "
        "comes after the resume builder finishes (or after the list on "
        "`!scrape`/`!score`), with the resume to apply with\n"
        "`!edit`: opens the setup on your computer, with your answers in it. "
        "`!metric`, `!search`, `!resume`, `!discord` and `!config` open it on "
        "that page\n"
        "`!commands`: this list\n"
        "\n"
        "**in the terminal** (where you launched the bot)\n"
        "`automatch`: start this bot; keep that window open while you use it. "
        "run it again anytime to restart (no setup needed)\n"
        "`python3 start.py --setup`: the setup window, like `!edit`\n"
        "`python3 edit.py`: change the same things in the terminal")


async def open_setup(send, page: str, running: bool = False) -> None:
    """`!edit`: the setup window, on the computer. Docker can't open one, so this
    leaves a file for start.py, which can. The window takes the file away. Not
    during a run."""
    if running:
        await send("⏳ a run is going, so the setup can't be opened right now. `!now` "
                   "shows how far it is, `!pause` stops it. when it's over, send "
                   f"`!{page}` again")
        return
    paths.OPEN_SETUP.write_text(page)
    for _ in range(24):
        await asyncio.sleep(0.5)
        if not paths.OPEN_SETUP.exists():
            await send("🛠️ the setup is open on your computer. change what you like, "
                       "then click **Save** on its last page. it counts from your next "
                       "`!scrape`")
            return
    paths.OPEN_SETUP.unlink(missing_ok=True)
    await send("couldn't open the setup window. the terminal automatch was started in "
               "was probably closed, and only that one can open windows on your computer. "
               f"start automatch again and keep its terminal open, then send `!{page}`. "
               "if that terminal is still open, run `python3 edit.py` in the project "
               "folder to change things there")


async def fix_logins(how: str, wait: int) -> bool:
    """Have start.py get a new login on your computer (get_cookies.py). how: "quiet" =
    in the background, "window" = the sign-in window. Comes back when that is over;
    False = nobody there to do it (the bot wasn't started by start.py)."""
    paths.FIXING.unlink(missing_ok=True)
    paths.FIX_LOGINS.write_text(how)
    for _ in range(12):
        await asyncio.sleep(0.5)
        if not paths.FIX_LOGINS.exists():
            break
    else:
        paths.FIX_LOGINS.unlink(missing_ok=True)
        return False
    for _ in range(wait * 2):
        if not paths.FIXING.exists():
            break
        await asyncio.sleep(0.5)
    return True


def _session_report() -> str:
    """Which logged-in sources are alive, as a Discord message.

    Costs one request per source. Returns "" when everything is fine, so a
    healthy run stays quiet instead of posting a wall of green ticks every
    time."""
    lines, stale = [], False
    for label, ok, url, note in sessions.statuses():
        if ok:
            lines.append(f"✅ {label}")
        else:
            stale = True
            lines.append(f"⚠️ **{label}**: {note or 'signed out'}")
    return "**session check**\n" + "\n".join(lines) if stale else ""


async def ready_logins(ch, owner_id, cancel) -> bool:
    """Before a scrape: every site login works, or you said to go on without it. A
    dead one is repaired by itself first; only when the site wants a person is it
    ASKED about, because a dead login otherwise just looks like a quiet day with
    fewer results. False = you cancelled the run."""
    tried = here = False
    while True:
        report = await asyncio.to_thread(_session_report)
        if not report:
            if tried:
                await ch.send("✅ signed in again")
            return True
        if not tried:
            tried = True
            await ch.send("🔑 a site login stopped working. getting a new one on your "
                          "computer...")
            here = await fix_logins("quiet", 90)
            if here:
                continue
        view = SessionView(owner_id, here)
        view.message = await ch.send(
            f"{report}\n{SESSION_ASK if here else SESSION_FIX}", view=view)
        await view.wait()
        if view.choice == "skip":
            await ch.send("ok: scraping without it")
            return True
        if view.choice == "cancel" or cancel.is_set():
            await ch.send("cancelled; nothing was scraped")
            return False
        if view.choice == "window":
            await ch.send("the sign-in window is opening on your computer. it waits "
                          "5 minutes")
            here = await fix_logins("window", 330)
        else:
            await ch.send("re-checking...")


def _reload_profile():
    """Re-read config.yaml + profile.yaml from disk so edits made while the bot
    is running (metrics via edit_metrics.py, threshold, search terms, the
    persisted judge) apply on the next !scrape with NO restart. Returns
    (cfg, vectors), or None if the profile is missing/invalid -- the caller then
    keeps the last good settings instead of letting a bad edit crash the bot."""
    try:
        from . import main           # lazy: avoids a circular import at load
        cfg = main.apply_profile(main.load_yaml(paths.CONFIG))
        vectors = cfg.pop("vectors", None)
        if vectors is None and paths.VECTORS.exists():
            vectors = (main.load_yaml(paths.VECTORS) or {}).get("vectors")
        if not vectors:
            return None
        return cfg, vectors
    except (SystemExit, Exception):   # _die() raises SystemExit on a bad profile
        return None


def run(cfg: dict, vectors: dict) -> None:
    token = os.environ.get("DISCORD_BOT_TOKEN", "")
    if not token:
        raise SystemExit("DISCORD_BOT_TOKEN missing from .env; rerun python3 setup.py")
    tailor.template()            # fail fast if the <tag> template isn't ready

    intents = discord.Intents.default()
    intents.message_content = True    # privileged: enable it in the dev portal
    client = discord.Client(intents=intents)
    busy = {"on": False}
    # !output: answer every keyword question with Skip. "view" is the question
    # on screen right now, so !output typed mid-build closes it too
    quick = {"on": False, "view": None}
    cancel = threading.Event()       # set by !pause; read inside the worker
    env_uid = os.environ.get("DISCORD_USER_ID", "").strip()
    owner = {"id": int(env_uid) if env_uid.isdigit() else None}
    rv = ReviewUI(owner)             # the grading buttons (review.py)

    async def _target():
        cid = os.environ.get("DISCORD_CHANNEL_ID", "").strip()
        if cid:
            return await client.fetch_channel(int(cid))
        uid = os.environ.get("DISCORD_USER_ID", "").strip()
        if uid:
            return await (await client.fetch_user(int(uid))).create_dm()
        raise SystemExit("set DISCORD_USER_ID or DISCORD_CHANNEL_ID in .env")

    async def refresh(ch, scrape_first: bool = True):
        """scrape -> score -> rank (score -> rank when scrape_first is False);
        returns the top jobs (or [])."""
        nonlocal cfg, vectors
        cancel.clear()                  # a stale !pause must not kill this run
        fresh = await asyncio.to_thread(_reload_profile)
        if fresh:                       # adopt profile.yaml edits, no restart
            cfg, vectors = fresh
        else:
            await ch.send("note: config/profile.yaml didn't reload (missing or "
                          "mid-edit?); using the settings from bot startup")
        if scrape_first and not await ready_logins(ch, owner["id"], cancel):
            return []
        await ch.send("on it: scraping fresh postings..." if scrape_first
                      else "on it: re-scoring your already-scraped jobs "
                           "(no new scrape)...")
        lock = paths.PipelineLock()
        if not await asyncio.to_thread(lock.try_acquire):
            # never block forever: a terminal closed mid-run can leave a
            # container alive still holding the lock, which used to wedge the
            # bot silently ("stuck mid-scrape"). Wait a few seconds, then bail
            # with an actionable message instead of hanging.
            await ch.send("another automatch run is already going; giving it "
                          "a moment...")
            for _ in range(10):
                await asyncio.sleep(1)
                if await asyncio.to_thread(lock.try_acquire):
                    break
            else:
                lock.release()
                await ch.send("still locked. if you closed a terminal mid-run, "
                              "that container may still be alive holding the "
                              "lock; stop it (`docker compose down`), then "
                              "try `!scrape` again")
                return []
        # every line gets the time, and the whole run is kept in output/logs
        # (docker's own log is deleted whenever this container is replaced)
        log = timing.run_log(paths.LOGS,
                             "run" if scrape_first else "score-only")
        log.__enter__()
        try:
            if scrape_first:
                new = await asyncio.to_thread(pipeline.scrape_all, cfg, None,
                                              cancel.is_set)
                if cancel.is_set():
                    await ch.send("⏸️ paused. what scraped so far is saved; "
                                  "`!scrape` picks up where it left off")
                    return []
                await ch.send(f"scrape done: {new} new postings found.")
            loop = asyncio.get_running_loop()

            def announce(count: int, split: str) -> None:
                # called from the scoring thread once it knows its queue. THE
                # number the terminal prints ("scoring N jobs"): not the count
                # of new postings above, which leaves out jobs still unscored
                # from earlier and includes ones that are never judged
                msg = ("nothing new to score." if not count else
                       f"scoring {count} jobs{split} against your rubric "
                       "(the slow part). `!now` shows how far along it is")
                asyncio.run_coroutine_threadsafe(ch.send(msg), loop)

            await asyncio.to_thread(score.run, cfg, vectors, cancel.is_set,
                                    announce)
            if cancel.is_set():
                await ch.send("⏸️ paused mid-scoring. scored jobs are saved; "
                              "`!scrape` resumes the rest")
                return []
            progress.start("ranking")
            await asyncio.to_thread(rank.run, cfg, vectors)
        finally:
            progress.finish()
            try:
                log.__exit__(*sys.exc_info())   # a crash's traceback goes in
            finally:
                lock.release()
        jobs = _top_jobs()
        if not jobs:
            await ch.send("no matches survived your filters; widen the "
                          "profile and try again")
            return []
        await _send(ch, f"**top {len(jobs)} matches**\n" + "\n".join(
            f"`{i}.` [{r['score']}] {r['title'][:80]} @ "
            f"{str(r['company'])[:40]}{_level(r)}"
            for i, r in enumerate(jobs, 1)))
        return jobs

    async def post_lanes(ch, build: bool = False) -> bool:
        """Each lane's list (lanes.py), in profile order. Posted AFTER the main
        list's resume builder has finished (the main list and its questions
        first, the extra lists after), or right after the list on the
        commands that have no builder step. A `builder: true` lane runs its
        own skill questions right after its list when `build` is set; False
        when that walkthrough timed out, so the caller stops there."""
        for lane in _lane_lists():
            name, tag, rows = lane["name"], lane["tag"], lane["rows"]
            if not rows:
                await ch.send(f"**{name} list**: nothing in it today")
                continue
            stars = sum(1 for r in rows if r.get("preferred"))
            head = f"**{name}: top {len(rows)}**"
            if stars:
                head += (f" (⭐ {stars} from the teams they said you fit, "
                         "listed first)")
            await _send(ch, head + "\n" + "\n".join(
                _lane_line(i, r) for i, r in enumerate(rows, 1)))
            if lane["builder"]:
                if build:
                    if not await walkthrough(ch, _top_jobs(name), name):
                        return False
                else:
                    await ch.send(f"`!build` builds a resume for each "
                                  f"{name} job too, after the main list")
                continue
            # the one resume for the whole lane, written by rank.py; a lane
            # with `resume: <other lane>` borrows that lane's instead
            folder = paths.RESUMES / lanes.slot(lane["resume"] or name)
            p = next((q for q in (folder / "resume.docx", folder / "resume.txt")
                      if q.exists()), None)
            if p is None:
                continue
            if lane["resume"]:
                what = f"the {lane['resume']} resume"
            elif tag:
                what = f"this (your resume tagged **{tag}**)"
            else:
                what = "this (a clean copy of your resume)"
            await ch.send(f"apply to all of these with {what}: "
                          f"`output/resumes/{folder.name}/{p.name}`",
                          file=discord.File(str(p)))
        return True

    async def walkthrough(ch, jobs, lane: str = lanes.MAIN) -> bool:
        """The do-you-have-this-skill loop: one job at a time, answers
        remembered, approved skills auto-applied. A `builder: true` lane
        runs the same loop against its OWN approved list, into its own folders.
        False when it timed out (progress saved, !build resumes)."""
        tmpl = tailor.template()
        listed = tailor.listed_skills(tmpl)
        choices = _choices()
        asked = 0
        alist = lanes.approved_path(lane)
        # grading (review.py): main list only. Each resume gets Great / OK /
        # Bad under it, so a job can be graded the moment you finish applying
        rate = lane == lanes.MAIN and review.enabled()
        graded = {}
        if rate:
            try:
                # marks these as handed to you, so a second ranking today
                # can't drop one you applied to before you graded it
                await asyncio.to_thread(review.posted, jobs, _list_date())
                graded = await asyncio.to_thread(review.state)
            except (OSError, ValueError):
                rate = False        # grading must never block the resumes

        async def finish(job, i, choice, note, persist=True):
            slot = lanes.job_slot(lane, i, bool(job.get("wildcard")))
            p = await asyncio.to_thread(tailor.save, job, choice, slot)
            if persist:                       # a true-null is NOT saved, so a
                choices[job.get("url") or ""] = choice or ""   # skill approved
                _choices_save(choices)                          # later can still land
            text, view = f"{note}: `output/resumes/{slot}/{p.name}`", None
            if rate:
                job_id = review.jid(job.get("url"))
                was = graded.get(job_id) or {}
                if was.get("grade"):    # graded on an earlier `!build`
                    text += "\n" + rv.rated_line(was["grade"], was.get("reasons"))
                view = rv.grade_view("j", job_id, was.get("grade"))
            await ch.send(text, file=discord.File(str(p)), view=view)
            # targeted application note: config/note_template.txt filled in
            # with this posting's company + role, plus a clearance line when
            # its description asks for one
            pitch = await asyncio.to_thread(outreach.for_job, job, slot)
            if pitch:
                await ch.send("✉️ **why-you-want-to-work-here** (copy into "
                              f"the application):\n```{pitch}```")
        for i, job in enumerate(jobs, 1):
            progress.start("building", done=i, total=len(jobs))
            url = job.get("url") or ""
            tag = "🃏 WILD CARD" if job.get("wildcard") else f"#{i}"
            head = (f"---\n**{tag}: {job['title'][:80]} @ "
                    f"{str(job['company'])[:40]}{_level(job)}**\n{job['url']}")
            if job.get("day_to_day"):
                head += f"\n_{str(job['day_to_day'])[:300]}_"
            if url in choices:               # answered before: rebuild + repost
                kw = choices[url] or None    # the saved choice; reuses your
                # decision (no re-ask) but rebuilds from the CURRENT resume
                # template, so a resume edit flows into every job's resume and
                # the file is re-posted here for a quick apply
                if kw and not tailor.fits_tag(kw):
                    # decided under a looser cap or against the previous resume:
                    # applying it now would wrap the skills line onto page 2
                    note = (f"⚠️ **{kw}** no longer fits the skills line "
                            f"({tailor.max_tag_chars()} char cap); clean copy")
                    kw = None
                else:
                    note = (f"✅ **{kw}** (saved)" if kw
                            else "⏭️ skipped (saved)")
                await ch.send(head)
                # persist only a kw that survived: a decision dropped for width
                # stays on file, so raising the cap brings it back
                await finish(job, i, kw, f"{note}; resume rebuilt",
                             persist=kw is not None)
                continue
            approved = tailor.approved_list(alist)
            cands = [c for c in (job.get("keywords") or [])
                     if isinstance(c, str) and c
                     and not tailor.on_resume(c, tmpl)]
            hit = (job.get("approved_hit") or "").strip()
            if hit and tailor.on_resume(hit, tmpl):
                hit = ""    # scored before the skill joined the resume
            auto = (hit if hit and hit.lower() in approved else
                    next((c for c in cands if c.lower() in approved), None))
            if auto and not tailor.fits_tag(auto):
                auto = None     # on the approved list from before the cap
                                # tightened; the ask/fuzzy paths already check
                                # width, so this was the last route that bypassed
            # a repeat of a skill on the resume isn't worth asking about. One you
            # approved yourself still counts (just above)
            cands = [c for c in cands if c.lower() not in approved
                     and not tailor.repeats(c, listed)]
            if auto:        # you already confirmed this skill once
                await ch.send(head)
                await finish(job, i, auto,
                             f"✅ **{auto}** (already approved); resume built")
                continue
            if not cands:
                # no NEW keyword to ask about and no literal approved_hit: before
                # falling back to a clean/null copy, see if the posting fuzzily
                # wants one of your approved skills (the literal approved_hit
                # misses phrasings like "automate with AI" vs the approved
                # "data-driven planning"). You said you'd rather it output.
                fuzzy = tailor.best_wanted_approved(
                    f"{job.get('title', '')} {job.get('description', '')}", tmpl,
                    alist)
                await ch.send(head)
                if fuzzy:
                    await finish(job, i, fuzzy,
                                 f"✅ **{fuzzy}** (approved; the posting looks "
                                 "like it wants it); resume built")
                else:
                    # nothing approved fit: clean copy, NOT saved as a decision
                    await finish(job, i, None,
                                 "keyword: **null** (nothing approved fit; tag "
                                 "removed)", persist=False)
                continue
            if quick["on"]:     # !output: skip instead of asking. Not saved
                await ch.send(head)     # as a decision, so !build can ask later
                await finish(job, i, None, "⏭️ skipped (!output); clean "
                             "resume saved", persist=False)
                continue
            asked += 1
            view = KeywordView(cands, owner["id"])
            view.message = await ch.send(
                head + "\n**do you have experience with:**", view=view)
            quick["view"] = view
            try:
                await view.wait()
            finally:
                quick["view"] = None
            if view.choice == "" and quick["on"]:   # closed by !output
                await finish(job, i, None, "⏭️ skipped (!output); clean "
                             "resume saved", persist=False)
                continue
            if view.choice is None:          # timed out
                await ch.send("timed out. progress is saved; `!build` "
                              "to continue where you left off")
                return False
            if view.choice == "":
                await finish(job, i, None, "⏭️ skipped; clean resume saved")
            else:
                kw = view.choice
                tailor.approved_add(kw, alist)
                await finish(job, i, kw,
                             f"✅ **{kw}** stored + resume rebuilt with it")
        what = "" if lane == lanes.MAIN else f"{lane} "
        await ch.send(f"**{what}done**: everything is in `output/resumes/`. "
                      "review before you apply; nothing is sent anywhere."
                      + ("" if asked else " (no questions this round: all "
                         "jobs were already answered or auto-resolved)")
                      + ("\nrate each job with the buttons under its resume as "
                         "you go, or press the button below when you have "
                         "finished applying (same as `!rate`)" if rate else ""),
                      view=rv.start_view() if rate else None)
        return True

    async def guarded(ch, coro):
        if busy["on"]:
            await ch.send("already on a run; hang tight")
            return
        busy["on"] = True
        try:
            await coro
        except Exception as e:          # one bad send must not kill the bot
            try:
                await ch.send(f"⚠️ run failed: {type(e).__name__}: "
                              f"{str(e)[:300]}")
            except Exception:
                pass
        finally:
            busy["on"] = False
            quick["on"] = False     # !output lasts one run, never the next
            progress.finish()

    async def do_output(ch):
        """!output: skip the keyword questions for the rest of this build.
        Nothing running = !build without questions."""
        quick["on"] = True
        if not busy["on"]:
            await guarded(ch, do_build(ch))
            return
        view = quick["view"]
        if view is not None and view.choice is None:    # a question is open
            view.choice = ""
            for c in view.children:
                c.disabled = True
            try:
                await view.message.edit(view=view)
            except (discord.HTTPException, AttributeError):
                pass
            view.stop()
        await ch.send("⏩ **!output**: no more keyword questions this run. "
                      "jobs with an approved skill get it, the rest get a "
                      "clean resume")

    async def do_match(ch):
        jobs = await refresh(ch)
        if jobs and await walkthrough(ch, jobs):
            await post_lanes(ch, build=True)   # the lanes come after the build

    async def do_lists(ch):
        """Every extra list (bridge lists, other lanes) on demand, with links."""
        if not _lane_lists():
            await ch.send("no extra list yet. set one up with `!edit` "
                          "(bridge lists), then `!scrape`")
            return
        await post_lanes(ch)

    async def do_build(ch):
        jobs = _top_jobs()
        if not jobs:
            await ch.send("nothing scraped + rated yet; `!scrape` (or "
                          "`!match`) first")
            return
        if await walkthrough(ch, jobs):
            await post_lanes(ch, build=True)

    async def do_scrape(ch):
        jobs = await refresh(ch)
        if jobs:
            await post_lanes(ch)
            await ch.send("`!build` to start the resume builder on these")

    async def do_score(ch):
        # re-evaluate jobs WITHOUT scraping: judges anything unscored under the
        # current rubric (a metric/resume edit re-judges everything), then ranks
        jobs = await refresh(ch, scrape_first=False)
        if jobs:
            await post_lanes(ch)
            await ch.send("`!build` to start the resume builder on these")

    async def do_flush(ch):
        """Wipe the scrape/score/rank pipeline for a clean slate. Keeps the
        user's profile, approved skills and answered-job memory; clearing
        seen.json is what lets the next !scrape repopulate from scratch."""
        if busy["on"]:
            await ch.send("a run is in progress; `!pause` it first, then `!flush`")
            return
        targets = [paths.JOBS, paths.SCORES, paths.SEEN,
                   paths.MATCHES_JSON, paths.MATCHES_HTML]
        targets += sorted(paths.OUTPUT_DIR.glob(paths.LANE_MATCHES_GLOB))
        present = [p for p in targets if p.exists()]
        if not present:
            await ch.send("pipeline is already empty; nothing to flush")
            return
        njobs = (sum(1 for _ in paths.read_jsonl(paths.JOBS))
                 if paths.JOBS.exists() else 0)
        view = ConfirmView(owner["id"])
        view.message = await ch.send(
            f"⚠️ **flush the pipeline?** this deletes all scraped jobs "
            f"({njobs}), their scores, the seen-list and the current matches "
            "for a clean slate. your profile, approved skills and answered "
            "jobs are kept. `!scrape` afterward starts fresh.", view=view)
        await view.wait()
        if not view.confirmed:
            await ch.send("flush cancelled; nothing was removed")
            return
        removed = []
        for p in present:
            try:
                p.unlink()
                removed.append(p.name)
            except OSError as e:
                await ch.send(f"couldn't remove {p.name}: {type(e).__name__}")
        await ch.send("🧹 flushed: " + ", ".join(removed) +
                      "\n`!scrape` (or `!match`) for a fresh run")

    async def do_stats(ch, arg: str):
        """Your grades against what the scorer did (stats.py): what to read
        before changing a number by hand. `!stats 30` looks back 30 days,
        `!stats all` at everything; plain `!stats` uses config stats.days."""
        if arg and arg != "all" and not arg.isdigit():
            await ch.send("usage: `!stats`, `!stats 30` (days back) or "
                          "`!stats all`")
            return
        days = None if not arg else 0 if arg == "all" else int(arg)
        for part in await asyncio.to_thread(stats.report, days):
            await _send(ch, part)

    async def do_tag(ch, arg: str):
        if not arg:
            skills = tailor.approved_raw()
            await _send(ch, "**approved skills:**\n"
                        + "\n".join(f"- {s}" for s in skills) if skills else
                        "no approved skills yet; pick some during `!build` "
                        "or add one: `!tag <skill>`")
        elif arg.lower() == "remove" or arg.lower().startswith("remove "):
            kw = arg[6:].strip()
            if not kw:
                await ch.send("usage: `!tag remove <skill>` (name the skill to "
                              "forget, e.g. `!tag remove Docker`)")
                return
            ok = tailor.approved_remove(kw)
            await ch.send(f"removed **{kw}**" if ok
                          else f"**{kw}** wasn't on the list")
        elif not tailor.fits_tag(arg):
            await ch.send(f"**{arg}** is too long for the one-line skills slot "
                          f"(keep it to {tailor.max_tag_chars()} characters or "
                          "fewer so the resume stays one page); not added")
        else:
            tailor.approved_add(arg)
            await ch.send(f"✅ **{arg}** added; jobs wanting it will get it "
                          "auto-applied, and you won't be asked about it")

    async def do_model(ch, n):
        model = _judge_tiers()[n - 1]
        if model == str(cfg["models"].get("judge")):
            await ch.send(f"already using **{model}**")
            return
        host = score.ollama_host(cfg)
        if not await asyncio.to_thread(_model_pulled, host, model):
            await ch.send(f"downloading **{model}** (one-time; can take a few "
                          "minutes)...")
            try:
                await asyncio.to_thread(_pull, host, model)
            except Exception as e:
                await ch.send(f"couldn't download {model}: {type(e).__name__}; "
                              "model unchanged")
                return
        cfg["models"]["judge"] = model      # propagate to THIS running session
        _write_judge(model)                 # and persist for the next start
        await ch.send(f"✅ scoring model is now **{model}**. your next "
                      "`!scrape` re-scores your jobs with it")

    told = []

    @client.event
    async def on_ready():
        try:
            ch = await _target()
            await ch.send("automatch bot online: `!match` to scrape, rate and "
                          "match fresh jobs, `!build` to build resumes for the "
                          "current matches, `!commands` for everything")
        except discord.HTTPException as e:
            print(NO_DM.format(e.text or e.status), flush=True)
            return
        if not told:                    # (a lost connection comes back here too)
            told.append(True)
            print(READY, flush=True)

    @client.event
    async def on_interaction(inter):
        # the grading buttons answer here (ReviewUI.handle); every other button
        # belongs to a View with its own callback and is ignored by handle
        if inter.type is not discord.InteractionType.component:
            return
        try:
            await rv.handle(inter)
        except Exception as e:           # a failed tap must not kill the bot
            try:
                await (inter.channel or inter.message.channel).send(
                    f"⚠️ couldn't save that tap: {type(e).__name__}: "
                    f"{str(e)[:200]}")
            except Exception:
                pass

    @client.event
    async def on_message(msg):
        if msg.author.bot:               # never take orders from other bots
            return
        if owner["id"] is None:          # first human becomes the owner
            owner["id"] = msg.author.id
        elif msg.author.id != owner["id"]:
            return
        text = msg.content.strip()
        low = text.lower()
        if low == "!match":
            await guarded(msg.channel, do_match(msg.channel))
        elif low == "!scrape":
            await guarded(msg.channel, do_scrape(msg.channel))
        elif low == "!score":
            await guarded(msg.channel, do_score(msg.channel))
        elif low == "!build":
            await guarded(msg.channel, do_build(msg.channel))
        elif low in ("!output", "!out"):
            await do_output(msg.channel)
        elif low in ("!rate", "!review", "!rate all", "!review all"):
            if review.enabled():
                await rv.start(msg.channel, everything=low.endswith(" all"))
            else:
                await msg.channel.send("grading is switched off "
                                       "(`review.enabled` in config.yaml)")
        elif low in ("!lists", "!list", "!lanes", "!bridge"):
            await do_lists(msg.channel)
        elif low in ("!now", "!status", "!progress"):
            # answered at once, mid-run included: the run is on its own thread
            await msg.channel.send(progress.text())
        elif low in ("!pause", "!stop"):
            if busy["on"]:
                cancel.set()
                await msg.channel.send("⏸️ pausing once the current step "
                                       "finishes; everything so far is saved")
            else:
                await msg.channel.send("nothing is running right now")
        elif low == "!kill":
            # every bot connected to this token receives this message, so each
            # one shutting ITSELF down takes them all down (the only way from
            # inside the container, which has no docker access). --rm drops each
            # container as it exits.
            await msg.channel.send(
                "🛑 shutting down. every bot on this token gets this, so all "
                "instances stop. run `automatch` for a fresh single one.")
            cancel.set()              # let any in-progress run stop cleanly
            await client.close()      # ends this instance
        elif low == "!flush":
            await do_flush(msg.channel)
        elif low == "!stats" or low.startswith("!stats "):
            await do_stats(msg.channel, low[6:].strip())
        elif low == "!model" or low.startswith("!model "):
            arg = text[6:].strip()
            cur = str(cfg["models"].get("judge", "?"))
            tiers = _judge_tiers()          # config models.tiers, else built-in
            if not arg:
                lst = "\n".join(
                    f"`{i}.` {m}" + ("  <- current" if m == cur else "")
                    for i, m in enumerate(tiers, 1))
                await _send(msg.channel, f"**scoring model** (now: {cur})\n"
                            f"{lst}\nsend `!model 1`-`{len(tiers)}` to switch")
            elif arg.isdigit() and 1 <= int(arg) <= len(tiers):
                if busy["on"]:
                    await msg.channel.send("a run is in progress; `!pause` "
                                           "first, then switch models")
                else:
                    await guarded(msg.channel, do_model(msg.channel, int(arg)))
            else:
                await msg.channel.send(f"use `!model 1`-`{len(tiers)}` (or "
                                       "`!model` to see the options)")
        elif low in ("!commands", "!comands", "!help"):
            await _send(msg.channel, HELP)
        elif low.split(" ")[0] in ("!edit", "!setup", "!metric", "!metrics",
                                   "!search", "!resume", "!discord", "!config"):
            await open_setup(msg.channel.send, low.split(" ")[0].strip("!"),
                             busy["on"])
        elif low == "!tag" or low.startswith("!tag "):
            await do_tag(msg.channel, text[4:].strip())

    try:
        client.run(token)
    except aiohttp.ClientConnectionError:
        raise SystemExit("\nDiscord can't be reached. Is this computer online? Start "
                         "automatch again once it is.")
    except discord.LoginFailure:
        raise SystemExit(
            "discord rejected the token; rerun python3 setup.py and paste a "
            "fresh one (developer portal -> Bot page -> Reset Token)")
    except discord.PrivilegedIntentsRequired:
        raise SystemExit(
            "\nthe bot can't start: MESSAGE CONTENT INTENT is off.\n"
            "  1. open https://discord.com/developers/applications and click your bot\n"
            "  2. click Bot on the left, scroll to Privileged Gateway Intents, turn ON\n"
            "     Message Content Intent, and save if it asks\n"
            "  3. start automatch again")
