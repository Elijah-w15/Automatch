"""The grading buttons in Discord, by driving the bot's real code (`!build`, `!rate`,
every tap) against a made-up channel. Nothing connects: discord.Client.run is
replaced, and the token is not a real one."""
import asyncio
import contextlib
import io
import json
import os
from types import SimpleNamespace

import sample
from sample import check

root = sample.grading()
os.environ.update(DISCORD_BOT_TOKEN="not-a-real-token", DISCORD_USER_ID="1")

import aiohttp  # noqa: E402
import discord  # noqa: E402
from core import bot, main, paths, rank, review, score  # noqa: E402

score._post = sample.RankedAI()
score.gpu_status = lambda *a: ""
score.company_info.Lookup.about = lambda self, job: ""
GRADES = ["Great", "OK", "Bad", "Skip"]
GREEN, GREY = discord.ButtonStyle.success, discord.ButtonStyle.secondary


class Message:
    def __init__(self, content, view, file):
        self.content, self.view, self.file = content or "", view, file

    async def edit(self, **kw):
        self.content = kw.get("content", self.content)
        self.view = kw.get("view", self.view)


class Channel:
    """Keeps what the bot sends. A skill question is answered with Skip."""

    def __init__(self):
        self.sent = []

    async def send(self, content=None, view=None, file=None, **kw):
        m = Message(content, view, file)
        self.sent.append(m)
        if isinstance(view, bot.KeywordView):
            asyncio.get_running_loop().create_task(
                view.children[-1].callback(tap_on(self, m, "a skill")))
        return m


def tap_on(ch, message, custom_id, values=None, user=1):
    answered = []

    async def edit_message(**kw):
        answered.append(kw)
        await message.edit(**kw)

    async def defer():
        answered.append({})
    data = {"custom_id": custom_id, **({"values": values} if values else {})}
    return SimpleNamespace(channel=ch, message=message, data=data, answered=answered,
                           user=SimpleNamespace(id=user),
                           type=discord.InteractionType.component,
                           response=SimpleNamespace(edit_message=edit_message, defer=defer))


def buttons(message) -> dict:
    return {getattr(c, "label", None) or "the list": c
            for c in (message.view.children if message.view else [])}


def start_bot():
    started = []
    discord.Client.run = lambda self, token, **kw: started.append(self)
    cfg = main.apply_profile(main.load_yaml(paths.CONFIG))
    bot.run(cfg, cfg.pop("vectors"))
    return started[0]


async def go():
    ch, client = Channel(), start_bot()

    async def say(text):
        await client.on_message(SimpleNamespace(
            author=SimpleNamespace(bot=False, id=1), content=text, channel=ch))

    async def tap(message, label, **kw):
        t = tap_on(ch, message, buttons(message)[label].custom_id, **kw)
        await client.on_interaction(t)
        return t

    # ---- coming online ------------------------------------------------------
    async def me(uid):
        async def create_dm():
            return ch
        return SimpleNamespace(create_dm=create_dm)
    client.fetch_user, said = me, io.StringIO()
    with contextlib.redirect_stdout(said):
        await client.on_ready()
        await client.on_ready()             # after a lost connection
    check("once the bot is on, the terminal says what to do in Discord, one time",
          said.getvalue().count("Open Discord") == 1 and "!match" in said.getvalue()
          and "!commands" in said.getvalue() and "bot online" in ch.sent[0].content)
    ch.sent.clear()

    async def blocked(*a, **kw):
        raise discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), {
            "code": 50007, "message": "Cannot send messages to this user"})
    ch.send, said = blocked, io.StringIO()
    with contextlib.redirect_stdout(said):
        await client.on_ready()
    del ch.send
    check("a message Discord blocks is explained", "Privacy Settings" in said.getvalue()
          and "Cannot send messages" in said.getvalue() and "Open Discord" not in said.getvalue())

    # ---- the resumes, with buttons under each ------------------------------
    await say("!build")
    check("nothing went wrong", not [m.content for m in ch.sent if "⚠️" in m.content])
    resumes = [m for m in ch.sent if m.file and "Great" in buttons(m)]
    check("every job on the apply list gets its resume and the buttons",
          len(resumes) == 4 and all(list(buttons(m)) == GRADES for m in resumes))
    check("the buttons keep working for as long as the message is there",
          all(m.view.is_persistent() for m in resumes))
    done = next(m for m in ch.sent if "Done applying: start review" in buttons(m))
    check("the button to start the review comes after the last resume",
          ch.sent.index(done) > ch.sent.index(resumes[-1]))
    check("...and the bridge lists after that", any(
        m.content.startswith("**kitchen: top 1**") for m in ch.sent[ch.sent.index(done):]))

    # ---- grading under a resume --------------------------------------------
    one, two, three, four = resumes
    text, sent = one.content, len(ch.sent)
    await tap(one, "Great")
    check("Great is one tap, and can still be changed",
          one.content == text + "\n📝 rated **great**" and list(buttons(one)) == GRADES)
    await tap(two, "OK")
    check("OK asks what held it back", "what held it back?" in two.content
          and list(buttons(two)) == [r for r, _ in review.reasons()] + ["No reason"])
    job = buttons(two)["Pay"].custom_id.split(":")[3]
    await tap(two, "Weak mission")
    check("a reason turns green, and is kept at once",
          buttons(two)["Weak mission"].style == GREEN and "Done" in buttons(two)
          and review.state()[job]["reasons"] == ["mission"])
    await tap(two, "Wrong field")
    await tap(two, "Pay")
    await tap(two, "Pay")
    check("more than one can be picked, a second tap takes it back",
          buttons(two)["Pay"].style == GREY
          and review.state()[job]["reasons"] == ["field", "mission"])
    await tap(two, "Done")
    check("Done shows the grade with its reasons", list(buttons(two)) == GRADES
          and two.content.endswith("📝 rated **ok** (wrong field, weak mission)"))
    await tap(two, "Bad")
    await tap(two, "No reason")
    check("a changed grade takes the place of the old one",
          two.content.count("📝") == 1 and two.content.endswith("📝 rated **bad**"))
    await tap(three, "Bad", user=2)
    check("someone else's tap does nothing", len(review.state()) == 2)
    other = tap_on(ch, three, "not-one-of-ours")
    await client.on_interaction(other)
    check("other buttons are left alone", other.answered == [])
    check("grading under a resume sends no new messages", len(ch.sent) == sent)

    # ---- the review: one card at a time --------------------------------------
    await tap(done, "Done applying: start review")
    card = ch.sent[-1]
    check("the review starts at the first job without a grade", done.view is None
          and card.content.startswith("**rate this job** · 6 left") and "#3 " in card.content
          and list(buttons(card)) == GRADES + ["Later"])
    await tap(card, "Later")
    check("Later moves on to the next card",
          card.content.endswith("later") and "#4 " in ch.sent[-1].content)
    seen = []
    while "Later" in buttons(ch.sent[-1]):
        card = ch.sent[-1]
        seen.append(card.content.split("\n")[1].split(" Garage")[0].strip("*"))
        await tap(card, "OK" if len(seen) % 2 else "Great")
        if len(seen) % 2:
            await tap(card, "Location")
            await tap(card, "Done")
        if card.view or "📝 rated" not in card.content or len(seen) > 9:
            break
    check("then the ranks under the list, then the bridge list", seen[:4] == [
        "#4 Mechanic @ Dogwood", "#5 Mechanic @ Elm", "#6 Mechanic @ Fir",
        "#7 Mechanic @ Gum"] and len(seen) == 5 and seen[4].startswith("kitchen #1 Prep Cook"))
    best = ch.sent[-1]
    pick = buttons(best).get("the list")
    check("last, it asks for the best ones, by number", "best of this list" in best.content
          and pick.max_values == 3 and pick.options[0].label.startswith("1. Mechanic @ Alder"))
    await tap(best, "the list", values=[pick.options[0].value])
    check("the pick is confirmed, then the summary comes",
          best.content == "**best of the list**: 1. Mechanic @ Alder Garage"
          and ch.sent[-1].content.startswith("**review saved**")
          and "1 put off for later" in ch.sent[-1].content)

    # ---- the bot was closed and started again --------------------------------
    client = start_bot()
    await say("!rate")
    card = ch.sent[-1]
    check("after a restart `!rate` brings back the one put off",
          "· 1 left" in card.content and "#3 " in card.content)
    await tap(three, "Skip")
    check("a button from before the restart still works, and closes the open card",
          "skipped" in three.content and card.view is None and "skipped" in card.content)
    check("nothing left: the summary", ch.sent[-1].content.startswith("**review saved**")
          and "skipped 1" in ch.sent[-1].content and "later" not in ch.sent[-1].content)
    await say("!rate")
    check("a skipped job doesn't come back", ch.sent[-1].content.startswith("**review saved**"))

    # ---- what the grades are for ---------------------------------------------
    sent = len(ch.sent)
    await say("!stats")
    check("`!stats` reads the grades", len(ch.sent) > sent
          and not [m for m in ch.sent[sent:] if "⚠️" in m.content])
    sent = len(ch.sent)
    await say("!build")
    again = [m for m in ch.sent[sent:] if m.file and "Great" in buttons(m)]
    check("building again shows the grades you gave", len(again) == 4
          and again[0].content.endswith("📝 rated **great**")
          and "skipped" in again[2].content)
    real, review.enabled = review.enabled, lambda: False
    sent = len(ch.sent)
    await say("!build")
    await say("!rate")
    check("with grading off there are no buttons, and `!rate` says so",
          not any(buttons(m) for m in ch.sent[sent:])
          and "switched off" in ch.sent[-1].content)
    review.enabled = real


def offline(self, token, **kw):
    raise aiohttp.ClientConnectionError("no network")


discord.Client.run = offline
cfg = main.apply_profile(main.load_yaml(paths.CONFIG))
try:
    bot.run(cfg, cfg.pop("vectors"))
except SystemExit as e:
    check("without internet it says so", "online?" in str(e))
else:
    check("without internet it says so", False)

cfg = main.apply_profile(main.load_yaml(paths.CONFIG))
vectors = cfg.pop("vectors")
score.run(cfg, vectors)
rank.run(cfg, vectors)
asyncio.run(go())
check("every grade is on file", len(paths.REVIEW_LABELS.read_text().splitlines()) > 10
      and all(json.loads(x) for x in paths.REVIEW_LABELS.read_text().splitlines()))
sample.done()
