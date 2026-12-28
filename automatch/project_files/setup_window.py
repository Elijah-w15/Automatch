#!/usr/bin/env python3
"""automatch setup, in a window.

    python3 setup_window.py      (or: python3 start.py --setup)

Asks for your job search, your questions, resume, bridge lists and
(advanced) the Discord bot, and writes the same files as the terminal wizard:
config/profile.yaml, config/resume*.txt, config/config.yaml and .env. Open it
again anytime to change something: it starts from what you saved.

A computer that can't show a window gets the same questions in the terminal
(setup.py). Standard library only.

Exit codes, for start.py: 0 saved, run now. 1 cancelled. 2 saved, but something
on the install page still needs you. 3 saved, don't run now. 4 saved, start the
Discord bot.
"""
import sys

if sys.version_info < (3, 10):
    sys.exit("automatch needs Python 3.10+; you have " + sys.version.split()[0])

import functools
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
import traceback
import webbrowser
from copy import deepcopy
from pathlib import Path

try:
    import tkinter as tk
    from tkinter import filedialog, font, messagebox, ttk
except ImportError:                 # Linux without python3-tk
    tk = None

import desktop_icon
import setup
from core import degree, paths, profile, session_store, tailor, zips
from core.models import JUDGE_TIERS, MIN_JOBS, TIER_JOBS

DRAFT = setup.HERE / "config" / "setup_draft.json"    # unfinished answers
ASKED = setup.HERE / "output" / ".open-setup"         # the bot's !edit
PICTURE = setup.HERE / "docs" / "resume_tag.example.png"
RUN, CANCELLED, NOT_READY, LATER, BOT = 0, 1, 2, 3, 4

# dark on purpose: page, side bar, boxes you type in, text, quieter text
BG, SIDE, BOX, INK, SOFT = "#181a1f", "#111317", "#22252c", "#e4e7ec", "#9ba4b1"
LINE, BLUE, GREEN, RED = "#3a404b", "#7aa5ff", "#56c98d", "#ff8078"
BUTTON, HOVER, FADED, MAIN = "#2c313a", "#3a414d", "#6b7380", "#2f62d9"
DIVIDER = "#77808f"
STEP_WORDS = ("0\nworst", "0.2", "0.4", "0.6", "0.8", "1\nbest")


# ------------------------------------------------------------ small parts ----
def label(parent, text="", soft=False, bold=False, wrap=760, **kw):
    style = "Soft.TLabel" if soft else "Bold.TLabel" if bold else "TLabel"
    return ttk.Label(parent, text=text, style=style, wraplength=wrap,
                     justify="left", **kw)


def bullets(parent, points):
    f = ttk.Frame(parent)
    for r, (words, meaning) in enumerate(points):
        label(f, "•").grid(row=r, column=0, sticky="nw", padx=(4, 8), pady=4)
        label(f, words, bold=True).grid(row=r, column=1, sticky="nw", pady=4)
        label(f, meaning, wrap=600).grid(row=r, column=2, sticky="nw",
                                         padx=(20, 0), pady=4)
    return f


def textbox(parent, width, height, value=""):
    """A few lines of text. Tab moves on instead of typing a tab."""
    t = tk.Text(parent, width=width, height=height, wrap="word", bg=BOX, fg=INK,
                relief="flat", highlightthickness=1, highlightbackground=LINE,
                highlightcolor=BLUE, padx=6, pady=5, insertbackground=INK,
                selectbackground=MAIN, selectforeground="#ffffff",
                font="TkTextFont", undo=True)
    t.insert("1.0", value)

    def move(back):
        (t.tk_focusPrev() if back else t.tk_focusNext()).focus_set()
        return "break"
    t.bind("<Tab>", lambda e: move(False))
    t.bind("<Shift-Tab>", lambda e: move(True))
    try:
        t.bind("<ISO_Left_Tab>", lambda e: move(True))       # Linux
    except tk.TclError:
        pass
    return t


def lines_in(t) -> int:
    """How many lines a text box needs at its current width."""
    n = t.count("1.0", "end", "displaylines")
    return (n[0] if isinstance(n, tuple) else n) or 1


def text_of(t) -> str:
    return " ".join(t.get("1.0", "end").split())


def divider(parent):
    tk.Frame(parent, height=1, bg=DIVIDER).pack(fill="x", pady=(6, 16))


def link(parent, text, url):
    w = ttk.Label(parent, text=text, style="Link.TLabel", cursor="hand2")
    w.bind("<Button-1>", lambda e: webbrowser.open(url))
    return w


DIGITS = 3          # a box for a number up to 999


class Field:
    """A label, a box, and a line saying what it is for. With `after`, the box sits
    inside a sentence: title [box] after. `unit` is what the number counts, beside the
    box. `empty` is shown there, in gray, while nothing is typed."""

    def __init__(self, parent, title, value="", hint="", width=46, choices=None,
                 show="", after="", empty="", unit=""):
        f = outer = self.frame = ttk.Frame(parent)
        f.pack(fill="x", pady=(0, 13), anchor="w")
        if after:
            f = ttk.Frame(outer)
            f.pack(anchor="w")
        side = "left" if after else "top"
        self.title = label(f, title, bold=True)
        self.title.pack(anchor="w", side=side)
        if unit or empty:
            f, side = ttk.Frame(outer), "left"
            f.pack(anchor="w")
        self.var = tk.StringVar(value=str(value if value is not None else ""))
        if choices:
            self.box = ttk.Combobox(f, textvariable=self.var, values=choices,
                                    width=width, state="readonly")
        else:
            self.box = ttk.Entry(f, textvariable=self.var, width=width, show=show)
        self.box.pack(anchor="w", pady=(3, 2), side=side, padx=8 if after else 0)
        if after or unit:
            label(f, after or unit, bold=True).pack(side="left", padx=(8 if unit else 0, 0))
        self.hint = label(outer, hint, soft=True)
        if hint:
            self.hint.pack(anchor="w")
        if empty:
            self.ghost = label(f, empty, soft=True)
            self.var.trace_add("write", lambda *_: self.haunt())
            self.haunt()

    def haunt(self):
        if self.var.get():
            self.ghost.pack_forget()
        else:
            self.ghost.pack(side="left", padx=(8, 0))

    def get(self) -> str:
        return self.var.get().strip()


class Scroll(ttk.Frame):
    """A frame that scrolls up and down when it doesn't fit."""

    def __init__(self, parent):
        super().__init__(parent)
        self.canvas = tk.Canvas(self, bg=BG, highlightthickness=0)
        bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = ttk.Frame(self.canvas, padding=(30, 24, 26, 30))
        win = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.configure(yscrollincrement=20)
        self.inner.bind("<Configure>", self.resized)
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(
            win, width=e.width))

    def resized(self, event) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        todo = [self.inner]
        while todo:
            w = todo.pop()
            todo += w.winfo_children()
            if isinstance(w, ttk.Label) and w.winfo_ismapped():
                self.wrap(w)

    def wrap(self, text) -> None:
        """Break a text where this window ends, so it never runs off the edge."""
        now = int(str(text.cget("wraplength") or 0))
        text.most = getattr(text, "most", now)
        end = self.inner.winfo_rootx() + self.inner.winfo_width() - 32
        if "bridgeform" in str(text):
            end -= 14                       # the border around a bridge list
        room = max(120, min(text.most, end - text.winfo_rootx()))
        if now and now != room:
            text.configure(wraplength=room)

    def to_end(self) -> None:
        self.update_idletasks()
        self.canvas.yview_moveto(1)

    def wheel(self, steps: int) -> None:
        if self.inner.winfo_height() > self.canvas.winfo_height():
            self.canvas.yview_scroll(steps, "units")


@functools.lru_cache(maxsize=1)
def _x11():
    import ctypes
    x = ctypes.CDLL("libX11.so.6")              # tk itself needs this one
    x.XOpenDisplay.restype = ctypes.c_void_p
    x.XGetInputFocus.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong),
                                 ctypes.POINTER(ctypes.c_int)]
    return x, x.XOpenDisplay(None)


def keyboard_window() -> int:
    """Linux: the window the keyboard goes to. tk doesn't know while a dropdown is
    open: it holds on to the keys and skips the news that another window has them."""
    import ctypes
    try:
        x, screen = _x11()
    except (OSError, AttributeError):
        return 0
    window, back = ctypes.c_ulong(), ctypes.c_int()
    if screen:
        x.XGetInputFocus(screen, ctypes.byref(window), ctypes.byref(back))
    return window.value


# --------------------------------------------------- the table of questions ----
class Questions(ttk.Frame):
    """The questions Ollama is asked about every job, as a table: one row each,
    one column for what each score looks like."""

    def __init__(self, parent, metrics, examples, main=None):
        super().__init__(parent)
        self.rows, self.main, self.copy = [], main, None
        self.table = ttk.Frame(self)
        self.table.pack(fill="x")
        self.divider(0)
        for c, words in enumerate(("Question", *STEP_WORDS)):
            ttk.Label(self.table, text=words, style="Bold.TLabel",
                      justify="center" if c else "left").grid(
                row=1, column=c, sticky="" if c else "w", padx=3)
            self.table.columnconfigure(c, weight=3 if c == 0 else 2,
                                       uniform="q" if c else "")
        self.divider(2)
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(6, 0))
        ttk.Button(bar, text="+  Add question", command=self.add).pack(side="left")
        self.examples = examples
        self.ready = ttk.Menubutton(bar, text="Add a ready-made one")
        self.menu = tk.Menu(self.ready, tearoff=False, postcommand=self.offer)
        self.ready["menu"] = self.menu
        self.ready.pack(side="left", padx=8)
        if main:                            # () -> the main list's questions
            self.copy = ttk.Button(bar, text="Use my main questions",
                                   command=self.use_main)
            self.copy.pack(side="left")
        for m in metrics:
            self.add(m)
        self.offer()

    def offer(self):
        """The ready-made questions whose name is not in the table: a picked one can
        be picked again once it was removed or renamed."""
        used = {profile.clean_name(row["name"].get()) for row in self.rows}
        left = [m for m in self.examples if m["name"] not in used]
        self.menu.delete(0, "end")
        for m in left:
            self.menu.add_command(label=f"{m['name'].replace('_', ' ')}:  "
                                  f"{m['question'].split('?')[0]}?",
                                  command=lambda m=m: self.add(deepcopy(m)))
        self.ready.state(["!disabled" if left else "disabled"])
        if self.copy:
            self.copy.state(["disabled" if self.is_main() else "!disabled"])

    @staticmethod
    def asks(m) -> tuple:
        """What makes a question the same one."""
        return (m["name"], m.get("question"), m.get("anchors"),
                str(m.get("weight") or 1))

    def is_main(self) -> bool:
        """Are these the main list's questions already? (or has it none yet)"""
        return sorted(map(str, map(self.asks, self.main()))) in (
            [], sorted(map(str, map(self.asks, self.read()))))

    def use_main(self):
        """The main list's questions in place of these. Asks first when that would
        lose something you wrote here."""
        known = [self.asks(m) for m in (*self.examples, *profile.BRIDGE_METRICS,
                                        *self.main())]
        if any(self.asks(m) not in known for m in self.read()) and \
                not messagebox.askyesno(
                    "Automatch", "This removes the questions of this list, also the "
                    "ones you wrote or changed yourself, and puts your main questions "
                    "there. Go on?"):
            return
        for row in list(self.rows):
            self.remove(row)
        for m in self.main():
            self.add(profile.for_bridge(m))

    def divider(self, r):
        line = tk.Frame(self.table, height=2, bg=DIVIDER)
        line.grid(row=r, column=0, columnspan=len(STEP_WORDS) + 1, sticky="ew",
                  padx=3, pady=7)
        return line

    def add(self, m=None):
        new = m is None
        m = m or {"name": "", "weight": 1, "question": "", "anchors": {}}
        # a question, then the divider under it
        r = max((x["at"] for x in self.rows), default=1) + 2
        row = {"at": r, "raw": m.get("raw"), "m": m, "cells": [],
               "parts": [self.divider(r + 1)]}
        head = ttk.Frame(self.table)
        head.grid(row=r, column=0, sticky="nsew", padx=3, pady=5)
        row["parts"].append(head)
        label(head, "Short name", soft=True).pack(anchor="w")
        row["name"] = tk.StringVar(value=m["name"].replace("_", " "))
        e = ttk.Entry(head, textvariable=row["name"], width=22)
        e.pack(anchor="w", fill="x")
        if m.get("raw"):
            # written by hand with settings this table has no column for
            e.configure(state="disabled")
            label(head, "Set by hand in config/profile.yaml; kept as it is.",
                  soft=True, wrap=190).pack(anchor="w")
        else:
            ask = label(head, "What question Ollama is asked", soft=True)
            ask.pack(anchor="w", pady=(4, 0))
            self.table.columnconfigure(0, minsize=ask.winfo_reqwidth() + 8)
            row["question"] = textbox(head, 24, 3, m["question"])
            row["question"].pack(anchor="w", fill="x")
            for c, step in enumerate(profile.STEPS, 1):
                t = textbox(self.table, 13, 6, m["anchors"].get(step, ""))
                t.grid(row=r, column=c, sticky="nsew", padx=3, pady=5)
                row["cells"].append(t)
                row["parts"].append(t)
        foot = ttk.Frame(head)
        foot.pack(anchor="w", fill="x", pady=(5, 0))
        row["weight"] = tk.StringVar(value=str(m.get("weight") or 1))
        if not m.get("raw"):
            label(foot, "Weight", soft=True).pack(side="left")
            box = ttk.Combobox(foot, textvariable=row["weight"], width=4,
                               values=("0.5", "1", "1.5", "2", "3"))
            box.pack(side="left", padx=(4, 8))
            # an emptied box means 1, so show that
            box.bind("<FocusOut>", lambda e: row["weight"].get().strip()
                     or row["weight"].set("1"))
        ttk.Button(foot, text="Remove", style="Small.TButton", width=0,
                   command=lambda: self.remove(row)).pack(side="left")
        self.rows.append(row)
        for t in row["cells"] + ([row["question"]] if row["cells"] else []):
            t.bind("<KeyRelease>", lambda e: self.fit(row))
            t.bind("<Configure>", lambda e, t=t: self.widened(row, t, e.width))
        row["name"].trace_add("write", lambda *_: self.offer())
        if new:
            e.focus_set()
        self.offer()

    def widened(self, row, t, width):
        if getattr(t, "seen_width", 0) != width:      # a new height isn't one
            t.seen_width = width
            self.after_idle(lambda: self.fit(row))

    def fit(self, row):
        """Grow the row until nothing typed in it is cut off."""
        if row not in self.rows or not row["cells"]:
            return
        row["question"].configure(height=max(3, lines_in(row["question"])))
        tall = max(6, *(lines_in(t) for t in row["cells"]))
        for t in row["cells"]:
            t.configure(height=tall)

    def remove(self, row):
        for w in row["parts"]:
            w.destroy()
        self.rows.remove(row)
        self.offer()

    def read(self) -> list:
        out = []
        for row in self.rows:
            if row["raw"]:
                out.append(row["m"])
                continue
            anchors = {s: text_of(t) for s, t in zip(profile.STEPS, row["cells"])}
            m = {"name": profile.clean_name(row["name"].get()),
                 "weight": row["weight"].get().strip() or 1,
                 "question": text_of(row["question"]),
                 "anchors": {s: v for s, v in anchors.items() if v}}
            if m["name"] or m["question"] or m["anchors"]:     # skip an empty row
                out.append(m)
        return out


# ------------------------------------------------------------------ pages ----
class Page:
    """One step. leave() returns what is wrong in plain words, or ''."""
    short = title = intro = ""
    points = ()                 # (a few words, what they mean): shown as bullets

    def __init__(self, w):
        self.w, self.a = w, w.a

    def wanted(self) -> bool:
        return True

    def build(self, f):
        pass

    def shown(self):
        pass

    def leave(self) -> str:
        return ""

    def hold(self) -> str:
        """What has to be put right before going anywhere at all, Back and the menu
        too. The rest may stay unfinished until the end."""
        return ""

    def keep(self):
        """Closing halfway: store what is typed, finished or not."""
        self.leave()


class Welcome(Page):
    short = "Start"
    title = "Welcome to Automatch"
    intro = ("Automatch is software that scrapes and grades large amounts of job "
             "descriptions, based on metrics you define. It uses a program called "
             "Ollama, which lets your computer run an AI locally on your GPU/CPU. That "
             "keeps your data safe: everything is read and graded on your own computer, "
             "never by an AI company, and you get to choose which companies receive your "
             "resume.")
    points = (
        ("What You Get Completely for Free", "After each run, a ranked list of your top jobs with "
         "links. In the Full version you also pick a custom skill for each job, in "
         "Discord."),
        ("Setup Time", "About 10 to 20 minutes, plus the downloads. The Full "
         "version adds about 15."),
        ("Progress Is Saved", "You can close this window, save your work and come back to "
         "it later."),
        ("Open Source", "Completely open source, provided as is (MIT license). Feel free to "
         "download and alter this program to better suit your needs."))

    def build(self, f):
        self.name = Field(f, "Your First Name (Optional)", self.a["name"],
                          "Ollama uses it when it reasons about what your day to day "
                          "would look like. Leave the box blank to be called \"the "
                          "user\".",
                          width=16)
        label(f, "What Version of Automatch Do You Want?", bold=True).pack(anchor="w", pady=(6, 4))
        self.kind = tk.BooleanVar(value=self.w.advanced)
        for value, head, text in (
                (False, "Simple (less setup)",
                 "Finds and ranks jobs based on your metrics. You get an HTML page that "
                 "automatically opens when the program is done. It lists your top jobs, "
                 "each with a link. Start here if unsure."),
                (True, "Full (more setup)",
                 "Everything in Simple, and it builds a custom resume for each of your "
                 "top jobs. The list comes to your Discord instead of opening as a "
                 "page.\n\n"
                 "During the evaluation, Ollama searches the job description for skills "
                 "they are seeking in a candidate that aren't on your resume yet. The "
                 "bot then asks you in Discord if you have them. You can then pick "
                 "one, and it's added to that job's resume. The skill is then stored in your skills "
                 "keyword bank: if the bot ever sees it in another job, it adds it "
                 "automatically, without asking again.\n\n"
                 "Each resume is saved as a PDF and a .docx file in automatch/"
                 "project_files/output/resumes/, in a folder for each job: J01, J02 "
                 "and so on, and W1 for the wild card.\n\n"
                 "This version requires a free Discord account. The setup walks you "
                 "through making the bot. Adds about 15 minutes.")):
            ttk.Radiobutton(f, text=head, value=value, variable=self.kind,
                            command=self.pick).pack(anchor="w", pady=(4, 0))
            label(f, text, soft=True, wrap=640).pack(anchor="w", padx=(24, 0))

    def pick(self):
        self.w.advanced = self.kind.get()
        self.w.draw_steps()

    def leave(self):
        self.a["name"] = self.name.get()[:40]
        return ""


class Installs(Page):
    short = "Setup"
    title = "Set Up This Computer"
    intro = ("Dependencies: two free programs (Docker and Ollama), plus a model for Ollama "
             "that runs locally, so your data isn't harvested by an AI company. Python is "
             "needed too, but you already have it: this setup runs on it. Automatch only "
             "installs what you click.\n\n"
             "Your data stays on your computer, except your job titles and city, which "
             "the job sites need for the search, what you send to the companies you "
             "choose to apply to, and what the bot sends to your own Discord in the Full "
             "version.")

    def build(self, f):
        self.list = ttk.Frame(f)
        self.list.pack(fill="x")
        ttk.Button(f, text="Check again", command=self.check).pack(
            anchor="w", pady=(8, 20))
        label(f, "The Ollama Model", bold=True).pack(anchor="w")
        gpu = setup._gpu_info()
        rec = setup._recommended_tier()
        label(f, "Bigger models judge better but need a stronger graphics card. "
              + (f"Yours: {gpu[0]}, {round(gpu[1] / 1024)}GB." if gpu else ""),
              soft=True).pack(anchor="w", pady=(0, 4))
        if not gpu:
            self.no_card(f)
        self.judge = tk.StringVar(value=self.w.judge)
        for i, (model, tier, who, size) in enumerate(JUDGE_TIERS):
            ttk.Radiobutton(
                f, value=model, variable=self.judge, command=self.pick,
                text=f"{tier.capitalize()}  ({model}, {size.strip('~')} download): "
                     f"{who}" + ("   ← fits this computer" if i == rec else "")
            ).pack(anchor="w", pady=2)
        row = ttk.Frame(f)
        row.pack(anchor="w", pady=(10, 0))
        self.get = ttk.Button(row, text="Download", command=self.download)
        self.get.pack(side="left")
        self.bar = ttk.Progressbar(row, length=260, maximum=100)
        self.said = label(row, "", soft=True, wrap=420)
        self.said.pack(side="left", padx=10)
        tk.Frame(f, height=1, bg=DIVIDER).pack(fill="x", pady=(24, 18))
        self.cap = Field(
            f, "Max Jobs Scraped Per Run", self.a["cap"],
            setup.jobs_hint() + " Blank = no limit.\nIf your computer is taking too long "
            f"and you want to scrape fewer jobs, lower this number ({MIN_JOBS}+ minimum to run).\n"
            + ", ".join(f"{tier.capitalize()}: {n or 'no limit'}" for (_, tier, *_), n
                        in zip(JUDGE_TIERS, TIER_JOBS)) + ".", 4, empty="(no limit)")
        self.age = Field(f, "Skip Posts Older Than", self.a["age"],
                         "24 covers all jobs if you run it every day at the same time.", DIGITS,
                         after="Hours")
        self.same = Field(f, "Max Jobs Per Company", self.a["per_company"],
                          "How many jobs from the same company a list can show, best "
                          "ones first. Blank = no limit.", DIGITS, empty="(no limit)")

    def hold(self):
        typed = self.cap.get().replace(",", "")
        if typed and not re.fullmatch(r"-?\d+", typed):
            return ("Use a whole number for the max jobs per run, or leave it blank for "
                    "no limit.")
        self.a["cap"] = max(int(typed), MIN_JOBS) if typed else ""      # "" = no limit
        if typed and int(typed) < MIN_JOBS:
            self.cap.var.set(str(MIN_JOBS))
            return (f"Max jobs per run can't be under {MIN_JOBS}, so it is {MIN_JOBS} now. "
                    "Leave it blank for no limit.")
        return ""

    def leave(self):
        bad, hours = self.hold(), self.age.get().replace(",", "")
        if hours.isdigit() and int(hours) > 0:
            self.a["age"] = int(hours)
        else:
            bad = bad or "Use a whole number for how old a post may be."
        same = self.same.get()
        if not same or same.isdigit():
            self.a["per_company"] = int(same or 0) or ""        # "" = no limit
        else:
            bad = bad or ("Use a whole number for the max jobs per company, or leave it "
                          "blank for no limit.")
        return bad

    def no_card(self, f):
        """No graphics card: say what that means, and ask whether to go on."""
        box = tk.Frame(f, bg=BG, highlightthickness=1, highlightbackground=DIVIDER)
        box.pack(anchor="w", pady=(6, 12))
        f = ttk.Frame(box)
        f.pack(padx=14, pady=12)
        label(f, "No Graphics Card Found", bold=True).pack(anchor="w")
        self.slow = label(f, setup.NO_CARD, wrap=640)
        self.slow.pack(anchor="w", pady=(4, 0))
        self.ask = ttk.Frame(f)
        self.ask.pack(anchor="w", pady=(10, 0))
        ttk.Button(self.ask, text="Yes, try it", command=self.try_it).pack(side="left")
        ttk.Button(self.ask, text="No, close the setup", command=self.w.close).pack(
            side="left", padx=8)
        label(f, "Only NVIDIA cards are recognized here. With an AMD card it may well be "
              "faster.", soft=True, wrap=640).pack(anchor="w", pady=(10, 0))
        if self.w.slow_ok:
            self.try_it()

    def try_it(self):
        self.w.slow_ok = True
        self.ask.pack_forget()
        self.slow.configure(text="✓ You are trying it without one. " + setup.NO_CARD_TIP)

    def shown(self):
        self.check()

    def pick(self):
        self.w.judge = self.judge.get()
        self.models(self.w.have)

    # --- programs
    def check(self):
        for x in self.list.winfo_children():
            x.destroy()
        label(self.list, "Looking at what is installed...", soft=True).pack(anchor="w")
        self.w.work(lambda: (setup.system_checks(), setup._ollama_models()),
                    self.found)

    def found(self, result, err):
        for x in self.list.winfo_children():
            x.destroy()
        if err:
            label(self.list, f"The check failed: {err}").pack(anchor="w")
            return
        self.w.checks, self.w.have = result
        for c in self.w.checks:
            f = ttk.Frame(self.list)
            f.pack(fill="x", pady=4)
            ttk.Label(f, text="✓" if c["ok"] else "✗", width=2,
                      style="Good.TLabel" if c["ok"] else "Bad.TLabel").grid(
                row=0, column=0, sticky="n")
            label(f, f"{c['label']}: {c['say']}").grid(row=0, column=1, sticky="w")
            if c["ok"]:
                continue
            row = ttk.Frame(f)
            row.grid(row=1, column=1, sticky="w", pady=(3, 4))
            if c["cmd"]:
                b = ttk.Button(row, text="Fix this" if "not installed" not in
                               c["say"] else "Install")
                b.configure(command=lambda c=c, b=b: self.fix(c, b))
                b.pack(side="left")
            if c["link"]:
                link(row, "Do it myself", c["link"]).pack(side="left", padx=10)
            if c["cmd"]:
                label(f, "Runs"
                      + (" as administrator" if c["admin"] else "") + f":  {c['cmd']}",
                      soft=True, wrap=700).grid(row=2, column=1, sticky="w")
        self.models(self.w.have)

    def fix(self, c, button):
        button.configure(state="disabled", text="Working...")
        self.w.work(lambda: run_command(c["cmd"], c["admin"]),
                    lambda r, err: self.fixed(c, r if not err else str(err)))

    def fixed(self, c, problem):
        if problem:
            messagebox.showerror("Automatch", f"{c['label']} is not ready yet.\n\n"
                                 f"{problem}\n\nThe full output is in "
                                 f"{paths.LOGS / 'setup.log'}")
        elif c["key"] == "docker" and os.name == "nt" and setup._reboot_pending():
            messagebox.showinfo("Automatch", "Docker is installed. Restart your "
                                "computer to finish, then open "
                                "WINDOWS_START_HERE again. Your answers are kept.")
        elif c["after"]:
            messagebox.showinfo("Automatch", c["after"])
        self.check()

    # --- the model
    def missing(self) -> list:
        return [m for m in ("nomic-embed-text", self.judge.get())
                if not setup._model_present(m, self.w.have or [])]

    def models(self, have):
        if self.w.downloading:
            return
        if have is None:
            self.get.configure(state="disabled")
            self.said.configure(text="Ollama has to be running first.")
        elif not self.missing():
            self.get.configure(state="disabled")
            self.said.configure(text="✓ Downloaded and ready.")
        else:
            self.get.configure(state="normal")
            self.said.configure(text="You can go on while it downloads.")

    def download(self):
        todo, self.w.downloading = self.missing(), True
        self.get.configure(state="disabled")
        self.bar.pack(side="left", padx=(10, 0), before=self.said)

        def go():
            for model in todo:
                last = 0.0
                for status, done, total in setup.pull_progress(model):
                    if time.monotonic() - last > 0.3:
                        last = time.monotonic()
                        self.w.later(lambda m=model, s=status, d=done, t=total:
                                     self.progress(m, s, d, t))
        self.w.work(go, self.downloaded)

    def progress(self, model, status, done, total):
        pct = 100 * done / total if total else 0
        self.bar.configure(value=pct)
        self.said.configure(text=f"{model}: {pct:.0f}% of {setup._human(total)}"
                            if total else f"{model}: {status}")
        self.w.note.configure(text=f"Downloading the Ollama model: {pct:.0f}%")

    def downloaded(self, _, err):
        self.w.downloading = False
        self.bar.pack_forget()
        self.w.note.configure(text="")
        self.w.have = setup._ollama_models()
        self.models(self.w.have)
        if err:
            self.said.configure(text=f"The download stopped: {err}. Click "
                                "Download to go on where it left off.")
        page = self.w.pages[self.w.at]
        if isinstance(page, Finish):        # it lists what is still missing
            page.shown()


class PayField:
    """The lowest pay: a box, Per year or Per hour beside it, and a line that
    says how the number was understood, or what is wrong with it."""

    def __init__(self, parent, title, setting, per, country, salary_only=None):
        self.country = country              # () -> the country being searched
        try:
            pay = profile.read_pay(setting)
            text, per = (f"{pay[0]}", pay[1]) if pay else ("", per)
        except profile.PayProblem:
            text = str(setting)
        f = ttk.Frame(parent)
        f.pack(fill="x", pady=(0, 13), anchor="w")
        label(f, title, bold=True).pack(anchor="w")
        row = ttk.Frame(f)
        row.pack(anchor="w", pady=(3, 2))
        self.var = tk.StringVar(value=text)
        self.per = tk.StringVar(value=per)
        box = self.box = ttk.Entry(row, textvariable=self.var, width=10)
        box.pack(side="left", padx=(0, 8))
        self.unit = label(row, "", bold=True)       # the country's own currency
        self.unit.pack(side="left", padx=(0, 16))
        for words, value in (("Per year", "year"), ("Per hour", "hour")):
            ttk.Radiobutton(row, text=words, value=value, variable=self.per,
                            command=self.switch).pack(side="left", padx=(0, 12))
        self.said = label(f, "", soft=True)
        self.said.pack(anchor="w")
        self.only, self.toggle = None, None
        if salary_only is not None:
            self.only = tk.BooleanVar(value=bool(salary_only))
            self.toggle = ttk.Checkbutton(row, text="Salary only", variable=self.only)
            self.toggle.pack(side="left", padx=(16, 0))
            label(f, "Salary only hides jobs paid by the hour or by commission alone. "
                     "Jobs that don't say how they pay are kept.",
                  soft=True).pack(anchor="w")
        self.var.trace_add("write", lambda *_: self.look())
        box.bind("<FocusOut>", lambda e: self.look(done=True))
        self.look(done=True)

    def read(self):
        """(amount, 'year' or 'hour'), or None for no minimum. Raises PayProblem."""
        return profile.read_pay(self.var.get(), self.per.get(), self.country())

    def salary_only(self) -> bool:
        return bool(self.only and self.only.get() and self.per.get() == "year")

    def switch(self):
        """Per year or Per hour was clicked: it wins over a unit in the box."""
        self.var.set(re.sub(r"(?i)(?<=[0-9k])\s*(?:/|per|an?\b|h|y).*", "",
                            self.var.get()))
        self.look(done=True)

    def look(self, done=False):
        """Say how the box reads. What is wrong with it waits until you are done
        typing, or 6 on the way to 60000 would already be called too low."""
        text, style = ("Blank = no minimum. Jobs that list less are dropped; jobs that "
                       "list no pay are kept."), "Soft.TLabel"
        try:
            pay = self.read()
            if pay:
                self.per.set(pay[1])        # "27/hr" typed in the box
                text = profile.pay_words(pay, self.country())
        except profile.PayProblem as e:
            if done:
                text, style = str(e), "Bad.TLabel"
        self.said.configure(text=text, style=style)
        code = profile.currency(self.country())
        self.unit.configure(text=f"{code} {profile.sign(code)}"
                            if profile.sign(code) != code else code)
        if self.toggle:
            self.toggle.state(["!disabled" if self.per.get() == "year" else "disabled"])


class Picks:
    """Tick the ones you want. All of them is no preference, kept as []."""

    def __init__(self, parent, title, rows, picked, hint=""):
        f = ttk.Frame(parent)
        f.pack(fill="x", pady=(0, 13), anchor="w")
        label(f, title, bold=True).pack(anchor="w")
        if hint:
            label(f, hint, soft=True).pack(anchor="w")
        self.vars = {}
        for key, name, *about in rows:
            self.vars[key] = tk.BooleanVar(value=not picked or key in picked)
            ttk.Checkbutton(f, text=name, variable=self.vars[key]).pack(
                anchor="w", pady=(4, 0))
            for text in about:
                label(f, text, soft=True).pack(anchor="w", padx=(24, 0))

    def none(self) -> bool:
        return not any(v.get() for v in self.vars.values())

    def get(self) -> list:
        out = [k for k, v in self.vars.items() if v.get()]
        return [] if len(out) == len(self.vars) else out


class LevelPick:
    """Your experience level: one row each, with its years, the job titles it
    covers, and how far jobs of that level move once you picked yours."""

    def __init__(self, parent, level, near, entry_only, interns, numbers, senior=True):
        f = ttk.Frame(parent)
        f.pack(fill="x", pady=(0, 13), anchor="w")
        label(f, "Choose Your Target Role's Score Spread", bold=True).pack(anchor="w")
        label(f, "Select the level of role you are targeting, based on the years of "
                 "experience they are asking for. Jobs at that level move up the list, "
                 "and each level away counts a little less.",
              soft=True).pack(anchor="w", pady=(0, 4))
        g = ttk.Frame(f)
        g.pack(anchor="w")
        # (an older draft may hold an answer that is no longer on offer)
        keys = [key for key, *_ in profile.LEVELS]
        self.var = tk.StringVar(value=level if level in keys else "")
        self.moves, self.numbers = {}, numbers
        for col, head in enumerate(("Level", "Years they ask for", "Usual job titles",
                                  "Score change")):
            label(g, head, soft=True).grid(row=0, column=col, sticky="w", padx=(0, 28))
        for i, (key, job, name, years, titles) in enumerate(profile.LEVELS, 1):
            ttk.Radiobutton(g, text=name, value=key, variable=self.var,
                            command=self.show).grid(row=i, column=0, sticky="w",
                                                    padx=(0, 28), pady=1)
            self.moves[job] = label(g)
            for col, w in ((1, label(g, years)), (2, label(g, titles, soft=True)),
                           (3, self.moves[job])):
                w.grid(row=i, column=col, sticky="w", padx=(0, 28))
                w.bind("<Button-1>", lambda e, k=key: self.pick(k))
        self.near = tk.BooleanVar(value=bool(near))
        ttk.Checkbutton(f, text="Hide jobs more than one level away from my target",
                        variable=self.near).pack(anchor="w", pady=(20, 0))
        self.senior = tk.BooleanVar(value=bool(senior))
        self.junior = ttk.Frame(f)          # there for Entry, Level 1 and Level 2
        ttk.Checkbutton(self.junior, text="Skip senior jobs (faster runs)",
                        variable=self.senior).pack(anchor="w", pady=(8, 0))
        label(self.junior, setup.SKIP_SENIOR + " Turn it off if you want a wild card that asks "
              "for more experience than you have.", soft=True).pack(anchor="w", padx=(24, 0))
        self.fresh = tk.BooleanVar(value=bool(entry_only))
        self.grad = ttk.Checkbutton(f, text="Fresh grad: only grade entry level jobs",
                                    variable=self.fresh, command=self.show)
        self.grad.pack(anchor="w", pady=(4, 0))
        label(f, f"For Entry. Grades only jobs that are asking for {profile.FRESH_YEARS} years or "
                 "less, which makes the runtime of the program much shorter. Jobs that "
                 "state no level are kept.",
              soft=True).pack(anchor="w", padx=(24, 0))
        self.interns = tk.BooleanVar(value=bool(interns))
        self.more = ttk.Frame(f)            # there once Fresh grad is ticked
        ttk.Checkbutton(self.more, text="Include internships",
                        variable=self.interns).pack(anchor="w", pady=(6, 0))
        label(self.more, "Off: internships are skipped. On: they show up too, with "
                         f"{profile.score_change(numbers['internships_included'])} (entry "
                         f"level jobs get {profile.score_change(numbers['target_level'])}).",
              soft=True).pack(anchor="w", padx=(24, 0))
        self.show()

    def pick(self, key):
        self.var.set(key)
        self.show()

    def show(self):
        boosts = profile.level_boosts(self.get(), b=self.numbers) if self.get() else {}
        for job, w in self.moves.items():
            n = boosts.get(job)
            w.configure(text="" if n is None else profile.score_change(n))
        self.grad.state(["!disabled" if self.get() == "entry" else "disabled"])
        if self.get() in profile.JUNIOR and not self.entry_only():
            self.junior.pack(anchor="w", before=self.grad)
        else:                               # Fresh grad skips them, and more
            self.junior.pack_forget()
        if self.entry_only():
            self.more.pack(anchor="w", padx=(24, 0))
        else:
            self.more.pack_forget()

    def entry_only(self) -> bool:
        return self.get() == "entry" and self.fresh.get()

    def with_interns(self) -> bool:
        return self.entry_only() and self.interns.get()

    def get(self) -> str:
        return self.var.get()


class College:
    """Do you have a college degree? A yes asks for your major."""

    def __init__(self, f, studied, prefer, avoid, numbers):
        box = ttk.Frame(f)
        box.pack(fill="x", anchor="w", pady=(0, 13))
        label(box, "Do You Have a College Degree?", bold=True).pack(anchor="w")
        label(box, "Getting one soon? Choose Yes.", soft=True).pack(anchor="w")
        self.went = tk.BooleanVar(value=bool(studied))
        row = ttk.Frame(box)
        row.pack(anchor="w", pady=(4, 0))
        for value, word in ((True, "Yes"), (False, "No")):
            ttk.Radiobutton(row, text=word, value=value, variable=self.went,
                            command=self.show).pack(side="left", padx=(0, 20))
        self.area = ttk.Frame(box, padding=(24, 10, 0, 0))
        self.field = Field(self.area, "What Was Your Degree In?", studied,
                           "Your major, not the level of the degree. Comma separated if "
                           "you have two. Example: Mechanical Engineering")
        self.prefer = tk.BooleanVar(value=bool(prefer))
        ttk.Checkbutton(self.area, text="Prefer jobs that suit this field",
                        variable=self.prefer).pack(anchor="w")
        label(self.area, "If a posting lists your degree, it gets "
              f"{profile.score_change(numbers['your_degree'])} to its score. If it "
              "doesn't, nothing changes: a job is never penalized for not listing it.",
              soft=True).pack(
                  anchor="w", padx=(24, 0))
        self.words = label(self.area, "", soft=True)
        self.words.pack(anchor="w", padx=(24, 0), pady=(4, 12))
        self.avoid = Field(self.area, "Any Similar-Sounding Degrees You Want to Avoid? "
                           "(Optional)", ", ".join(avoid),
                           "Some job postings share similar words but are very different "
                           "work: project management can mean anything from building "
                           "houses to launching software. List the degrees that typically "
                           "fill the positions you don't want. A posting that only asks "
                           "for one of them gets "
                           f"{profile.score_change(numbers['avoided_degree'])} to its "
                           "score. If a specific type of "
                           "posting keeps coming up in your list and it's unrelated, this "
                           "is a good way to trim it. Comma separated. Example: your "
                           "degree is in Business and you want project management jobs, "
                           "so you list Construction Management, Civil Engineering")
        self.avoid.frame.pack(pady=0)
        self.away = label(self.area, "", soft=True)
        self.away.pack(anchor="w")
        for x in (self.field, self.avoid):
            x.var.trace_add("write", lambda *_: self.look())
        self.look()
        self.show()

    def look(self):
        words = degree.looks_for(self.field.get())
        away = [w for ws in degree.avoids(self.avoid.get(), self.field.get()).values()
                for w in ws]
        for line, found in ((self.words, [w for w in words if w not in away]),
                            (self.away, away)):
            line.configure(text="In a posting it looks for: " + ", ".join(found)
                           if found else "")

    def show(self):
        if self.went.get():
            self.area.pack(fill="x", anchor="w")
        else:
            self.area.pack_forget()

    def studied(self) -> str:
        return self.field.get() if self.went.get() else ""

    def read(self) -> dict:
        return {"studied": self.studied(),
                "prefer_my_field": bool(self.studied()) and self.prefer.get(),
                "avoid_degrees": setup._listify(self.avoid.get()) if self.studied()
                else []}


class StartupSite:
    """Work at a Startup, under "Prefer startups": the one job site with a login."""

    def __init__(self, w, f):
        self.w = w
        self.on = tk.BooleanVar(value=w.waas)
        ttk.Checkbutton(f, text="Also search Work at a Startup", variable=self.on,
                        command=self.show).pack(anchor="w")
        label(f, "A job site with only startups. It shows its jobs to people with a free "
              "account.", soft=True).pack(anchor="w", padx=(24, 0))
        self.area = ttk.Frame(f)
        label(self.area, "Click Sign in. A browser window opens on the site's own sign-in "
              "page, where you can also make an account. Once you are in, the window "
              "closes by itself. Automatch never sees your password, and never touches "
              "your everyday browser.").pack(anchor="w", pady=(8, 6))
        label(self.area, "Did the site email you a link? Copy it and paste it into that "
              "same window. Clicked in your email, it signs in your everyday browser "
              "instead.", soft=True).pack(anchor="w", pady=(0, 6))
        label(self.area, "The login is checked before every run. When it stops working, "
              "Automatch signs in again by itself, without a window. Now and then "
              "the site wants you to sign in yourself: then a message says so.",
              soft=True).pack(anchor="w", pady=(0, 10))
        row = ttk.Frame(self.area)
        row.pack(anchor="w")
        self.go = ttk.Button(row, text="Sign in", command=self.sign_in)
        self.go.pack(side="left")
        self.stop = ttk.Button(row, text="Stop waiting",
                               command=lambda: self.cancel.set())
        self.test = ttk.Button(row, text="Check the login", command=self.check)
        self.cancel, self.checked, self.busy = threading.Event(), False, False
        if session_store.get("waas"):
            self.test.pack(side="left", padx=8)
        self.said = label(self.area, "")
        self.said.pack(anchor="w", pady=(10, 0))

    def show(self):
        if self.on.get():
            self.area.pack(anchor="w", padx=(24, 0))
            self.shown()
        else:
            self.area.pack_forget()
            self.w.waas = self.checked = False

    def shown(self):
        if self.on.get() and session_store.get("waas") and not self.checked:
            self.check()

    def ask(self, mode, tick=None):
        """get_cookies.py's answer, also written to its log."""
        import get_cookies
        ok, why = get_cookies.refresh("waas", mode, tick, self.cancel.is_set)
        get_cookies.log(f"[waas] {'ok' if ok else 'FAILED'}: {why}", show=False)
        return ok, why

    def check(self):
        """Does the saved login still work? One that doesn't is repaired right here,
        the way every run does it: in the background, without a window."""
        self.cancel.clear()
        self.checked = self.busy = True
        for b in (self.go, self.test):
            b.configure(state="disabled")
        self.said.configure(text="Checking your login...", style="Soft.TLabel")

        def done(result, err):
            self.busy = False
            ok, why = result if result else (False, str(err))
            self.w.waas = self.w.waas or ok and self.on.get()
            for b in (self.go, self.test):
                b.configure(state="normal")
            self.said.configure(
                text="✓ Your login works." if ok and "works" in why else
                "✓ Your login had stopped working, so Automatch got a new one by itself."
                if ok else "The site wants you to sign in again. Click Sign in."
                if "sign in again" in why else f"Couldn't check it: {why}.",
                style="Good.TLabel" if ok else "Bad.TLabel")
        self.w.work(lambda: self.ask("no-open"), done)

    def sign_in(self):
        self.cancel.clear()
        self.go.configure(state="disabled")
        self.test.pack_forget()
        self.stop.pack(side="left", padx=8)
        tick = lambda left: self.w.later(lambda: self.said.configure(
            text=f"Waiting for you to sign in... {max(left, 0)} seconds left"))

        def done(result, err):
            ok, why = result if result else (False, str(err))
            self.w.waas = self.w.waas or ok     # a login saved before is still there
            self.go.configure(state="normal")
            self.stop.pack_forget()
            if session_store.get("waas"):
                self.test.pack(side="left", padx=8)
            self.said.configure(
                text="✓ Signed in. Automatch keeps it working from here." if ok else
                f"Not signed in: {why}.", style="Good.TLabel" if ok else "Bad.TLabel")
        self.w.work(lambda: self.ask("setup", tick), done)

    def leave(self):
        if self.on.get() and not self.w.waas:
            return ("Still checking your Work at a Startup login. One moment." if self.busy
                    else "Sign in to Work at a Startup first, or untick it to skip it.")
        return ""


class Search(Page):
    short = "Job Search"
    title = "What Are You Looking For?"
    intro = ("This is your main list of positions you want. Later you can add another "
             "section to search for a job just to pay the bills in an unrelated field.")

    def build(self, f):
        a = self.a
        numbers = self.w.config["boosts"]       # also ones just typed on Config
        self.college = College(f, a["studied"], a["prefer_my_field"],
                               a["avoid_degrees"], numbers)
        self.terms = Field(f, "Desired Job Titles", ", ".join(a["terms"]),
                           "Each one is searched on every job site. Comma separated. "
                           "Example: Financial Analyst, Data Analyst", 70)
        self.country = Field(f, "Country", profile.country(a["country"]),
                             "Built In is searched in the USA only; the other "
                             "sites work in every country listed.", 24,
                             choices=profile.COUNTRIES)
        self.country.var.trace_add("write", lambda *_: self.salary.look())
        # the address and its ZIP code are only there for the USA
        street, code = zips.split(a["home"])
        self.home = Field(f, "Address", street, "Optional. It never leaves your "
                          "computer. Example: 1 Main St", 40)
        self.place = ttk.Frame(f)
        self.place.pack(fill="x", anchor="w")
        self.loc = Field(self.place, "City", a["loc"], "Example: Philadelphia, PA", 26)
        self.loc.frame.pack(side="left", fill="none", anchor="n")
        self.zip = Field(self.place, "ZIP Code", code, width=6)
        self.radius = Field(f, "Maximum Job Distance", a["radius"], width=DIGITS,
                            unit="miles")
        self.near_me = ttk.Frame(f)
        self.boosted = tk.BooleanVar(value=bool(a["distance_boost"]))
        ttk.Checkbutton(self.near_me, text="Distance boost", variable=self.boosted,
                        command=self.show_distance).pack(anchor="w")
        label(self.near_me, "Closer jobs get a boost and farther ones score lower, based "
              "on the maximum job distance above. Remote jobs stay where they are.",
              soft=True).pack(anchor="w", padx=(24, 0))
        self.bands = ttk.Frame(self.near_me)
        table = ttk.Frame(self.bands)
        table.pack(anchor="w")
        self.steps, self.miles = [], []
        table.columnconfigure(2, weight=1)      # so each % stays beside its box
        for col, text in ((0, "Distance"), (1, "% of maximum"), (3, "Score change")):
            label(table, text, soft=True).grid(row=0, column=col, sticky="w",
                                               columnspan=2 if col == 1 else 1,
                                               padx=(0, 28 if col < 3 else 0))
        for r, change in enumerate((*(numbers[x] for x in profile.DISTANCE_PARTS),
                                    profile.TOO_FAR), 1):
            self.miles.append(label(table, ""))
            self.miles[-1].grid(row=r, column=0, sticky="w", padx=(0, 28), pady=2)
            if r <= len(profile.DISTANCE_STEPS):
                var = tk.StringVar(value=str(a["distance_steps"][r - 1]))
                ttk.Entry(table, textvariable=var, width=DIGITS).grid(
                    row=r, column=1, sticky="w", pady=2)
                self.steps.append(var)
                var.trace_add("write", lambda *_: self.show_distance())
            elif change != profile.TOO_FAR:
                label(table, "100").grid(row=r, column=1, sticky="w", padx=(7, 0))
            if change != profile.TOO_FAR:
                label(table, "%").grid(row=r, column=2, sticky="w", padx=(4, 0))
            label(table, change if change == profile.TOO_FAR else
                  profile.score_change(change)).grid(row=r, column=3, sticky="w")
        label(self.bands, "The percentages are parts of your maximum job distance. Change "
              "them to fit how far you don't mind driving, or leave them as they are. "
              "Example: 40 in the first box if driving 40% of your maximum is no problem.",
              soft=True).pack(anchor="w", pady=(4, 0))
        self.radius.var.trace_add("write", lambda *_: self.show_distance())
        self.show_distance()
        self.places = Picks(f, "Where Do You Want to Work?", setup.WORKPLACES, a["places"])
        self.types = Picks(f, "Job Type", setup.JOB_TYPES, a["job_types"],
                           "Jobs that don't say are kept.")
        self.salary = PayField(f, "Lowest Pay You Would Take", a["salary"], "year",
                               lambda: profile.country(self.country.get()),
                               a["salary_only"])
        self.level = LevelPick(f, a["level"], a["near"], a["entry_only"], a["interns"],
                               numbers, a["skip_senior"])
        self.startups = tk.BooleanVar(value=bool(a["prefer_startups"]))
        ttk.Checkbutton(f, text="Prefer startups", variable=self.startups,
                        command=self.show_site).pack(anchor="w")
        label(f, "Jobs at small companies move up your list. Bigger companies still show "
              "up, they just get no boost.", soft=True).pack(anchor="w", padx=(24, 0))
        sizes = ttk.Frame(f)
        sizes.pack(anchor="w", padx=(24, 0), pady=(4, 13))
        for r, row in enumerate([("Company size", "Score change"), *profile.size_rows(numbers)]):
            for col, text in enumerate(row):
                label(sizes, text, soft=not r).grid(row=r, column=col, sticky="w",
                                                    padx=(0, 28))
        self.under, self.site_area = sizes, ttk.Frame(f)
        self.site = StartupSite(self.w, self.site_area)
        self.boost = Field(f, "Words That Boost a Job's Score (Optional)",
                           ", ".join(a["boost_words"]),
                           "A job with any of these words in its job title or job "
                           f"description gets a boost: {profile.word_boost_says(numbers)}. "
                           "1 to 3 words "
                           "work best, but list as many as you want. Comma separated. "
                           "Example: spanish, "
                           "forklift, security clearance, 401k, health insurance, python, "
                           "hybrid", 70)
        self.lower = Field(f, "Words That Lower a Job's Score (Optional)",
                           ", ".join(a["lower_words"]), setup.LOWER_WORDS.format(
                               profile.score_change(numbers["lower_word"])), 70)
        self.excludes = Field(f, "Never Show Me", ", ".join(a["excludes"]),
                              "A job with any of these words in its job title, company "
                              "name or company industry is discarded and not considered. "
                              "The job description is not searched. Comma separated. "
                              "Example: amazon, construction, management, defense", 70)
        self.country.var.trace_add("write", lambda *_: self.ask_address())
        self.ask_address()

    def shown(self):
        self.show_site()

    def show_site(self):
        """Work at a Startup is only there for who prefers startups."""
        if self.startups.get():
            self.site_area.pack(anchor="w", padx=(24, 0), pady=(0, 13), after=self.under)
            self.site.show()
        else:
            self.site_area.pack_forget()
            self.w.waas = self.site.checked = False

    def ask_address(self):
        """In the USA, True. Anywhere else the address and ZIP code are gone."""
        usa = profile.country(self.country.get()) == "USA"
        if usa:
            self.home.frame.pack(fill="x", pady=(0, 13), anchor="w",
                                 before=self.place)
            self.zip.frame.pack(side="left", padx=(24, 0), pady=(0, 13), anchor="n")
            self.near_me.pack(fill="x", pady=(0, 13), anchor="w", after=self.radius.frame)
        else:
            self.home.frame.pack_forget()
            self.zip.frame.pack_forget()
            self.near_me.pack_forget()
        self.loc.title.configure(text="City and State" if usa else "City")
        return usa

    def show_distance(self):
        """What each distance does to a score, for the miles and percentages typed."""
        miles = self.radius.get().replace(",", "")
        if not self.boosted.get() or not miles.isdigit() or int(miles) < 1:
            self.bands.pack_forget()
            return
        try:
            levels = profile.distance_levels(int(miles), profile.distance_steps(
                [x.get() for x in self.steps]))
            said = [f"{low} to {far} miles" if far > low else "none"
                    for low, far, _ in levels] + [f"More than {levels[-1][1]} miles"]
        except ValueError:                  # half typed; Next says what is wrong
            said = [""] * (len(self.miles) - 1) + [f"More than {int(miles)} miles"]
        for x, text in zip(self.miles, said):
            x.configure(text=text)
        self.bands.pack(anchor="w", padx=(24, 0), pady=(4, 0))

    def address(self) -> str:
        """The address with its ZIP code, in one line. A ZIP code typed with the
        address counts too; the one in its own box wins."""
        street, code = zips.split(self.home.get())
        return f"{street} {self.zip.get() or code}".strip()

    def keep(self):
        a = self.a
        a.update(terms=setup._listify(self.terms.get()), loc=self.loc.get(),
                 country=profile.country(self.country.get()) or a["country"],
                 home=self.address(), distance_boost=self.boosted.get(),
                 level=self.level.get(),
                 near=self.level.near.get(), entry_only=self.level.entry_only(),
                 interns=self.level.with_interns(),
                 excludes=setup._listify(self.excludes.get()), **self.wishes())
        if self.radius.get().isdigit():
            a["radius"] = int(self.radius.get())
        try:
            a.update(salary=profile.pay_setting(self.salary.read()),
                     salary_only=self.salary.salary_only())
        except profile.PayProblem:
            pass
        self.leave()

    def wishes(self) -> dict:
        """What moves a job up or down here, besides its level and distance."""
        return {**self.college.read(), "prefer_startups": self.startups.get(),
                "boost_words": setup._listify(self.boost.get()),
                "lower_words": setup._listify(self.lower.get()),
                "places": self.places.get(), "job_types": self.types.get(),
                "skip_senior": self.level.senior.get()}

    def leave(self):
        a = self.a
        if self.college.went.get() and not degree.looks_for(self.college.studied()):
            return ("What was your degree in? Type just the name of your major, "
                    "like Mechanical Engineering, or choose No.")
        same = degree.clash(self.college.avoid.get(), self.college.studied())
        if same:
            return f"{same} is what you studied. Take it out of the degrees to avoid."
        terms = setup._listify(self.terms.get())
        country = profile.country(self.country.get())
        if not terms:
            return "Add at least one job title."
        if not self.loc.get():
            return "Add the city to search around."
        if not country:
            return "Pick a country from the list."
        home = self.address() if self.ask_address() else ""
        if home and not zips.find(home):
            return ("ZIP code: use a real one with 5 numbers, like 19103." if self.zip.get()
                    else "Add the ZIP code that goes with your address, like 19103.")
        boosted = self.boosted.get() and self.ask_address()
        if boosted and not home:
            return "Distance boost needs your ZIP code. Add it, or untick the boost."
        miles = self.radius.get().replace(",", "")
        if not miles.isdigit() or int(miles) < 1:
            return "Use a whole number of miles for the maximum job distance."
        a["radius"] = int(miles)
        if boosted:
            try:
                a["distance_steps"] = profile.distance_steps([x.get() for x in self.steps])
            except ValueError as e:
                return f"Distance boost: {e}."
        if self.places.none():
            return "Tick at least one place where you want to work."
        if self.types.none():
            return "Tick at least one job type."
        both = {w.lower() for w in setup._listify(self.boost.get())} & {
            w.lower() for w in setup._listify(self.lower.get())}
        if both:
            return f"\"{both.pop()}\" can't both boost and lower a score. Take it out of one."
        try:
            pay = self.salary.read()
        except profile.PayProblem as e:
            self.salary.look(done=True)
            return f"Lowest pay: {e}"
        if not self.level.get():
            return "Select the level of role you are targeting."
        site = self.site.leave() if self.startups.get() else ""
        if site:
            return site
        a.update(terms=terms, loc=self.loc.get(), country=country,
                 home=home, distance_boost=boosted, salary=profile.pay_setting(pay),
                 salary_only=self.salary.salary_only(),
                 entry_only=self.level.entry_only(), interns=self.level.with_interns(),
                 excludes=setup._listify(self.excludes.get()),
                 level=self.level.get(), near=self.level.near.get(), **self.wishes())
        return ""


HOW_QUESTIONS = (
    ("Scores go from 0 to 1", "Your descriptions are anchor points. A job can land "
     "between them, like 0.73."),
    ("Describe real situations", "\"Pressing one button all day\" works. \"Boring\" "
     "is too general."),
    ("One idea per question", "Fill in at least 0 and 1. The steps between make it "
     "sharper."),
    ("Weight", "How much a question matters compared to the others. 1 is normal, "
     "2 counts double."))


AVOID_BOX = ("Disqualifying Conditions (Optional)",
             "A question where yes = the job is not considered. Separated by ; if you "
             "have more than one. Example: Will I be working nights?")


class Rubric(Page):
    short = "Questions"
    title = "What Makes a Job Good for You?"
    intro = ("Ollama is asked each question about every job, and scores it by your "
             "anchor points.")
    points = HOW_QUESTIONS

    def build(self, f):
        self.table = Questions(f, self.a["metrics"], profile.EXAMPLE_METRICS)
        self.table.pack(fill="x", pady=(0, 22))
        self.avoid = Field(f, *AVOID_BOX[:1], self.a["avoid"], "Each question "
                           "makes a run longer: about 2 to 3 minutes per 100 jobs on a "
                           "good graphics card. " + AVOID_BOX[1], 70)
        self.count = Field(
            f, "How Many Jobs to Show", self.a["top_n"],
            "The best ones of each run. A wild card and your bridge lists come on "
            "top of this number.", DIGITS)
        self.wild_on = tk.BooleanVar(value=bool(self.a["wildcard"]))
        ttk.Checkbutton(f, text="Include a wild card", variable=self.wild_on,
                        command=self.tick_wild).pack(anchor="w")
        label(f, "One extra job each run that you would normally miss, like one that wants "
              "several of your skills but asks for more experience. You describe it, and "
              "the best match is shown even if it scored too low for your list. It is "
              "marked W.", soft=True).pack(
                  anchor="w", padx=(24, 0), pady=(0, 10))
        self.wild = Field(f, "Describe a Job You Would Take a Chance On",
                          self.a["wildcard"] or setup.WILD_CARD,
                          "One sentence about the job itself. Ollama scores how well each "
                          "job matches it, so \"something different\" is too general. "
                          "Another example: "
                          + setup.WILD_STARTUP, 70)
        self.show_wild()

    def tick_wild(self):
        self.show_wild()
        self.w.views[self.w.at].to_end()    # what appeared is the last thing here

    def show_wild(self):
        if self.wild_on.get():
            self.wild.frame.pack(fill="x", anchor="w", padx=(24, 0), pady=(0, 13))
        else:
            self.wild.frame.pack_forget()

    def wildcard(self) -> str:
        return self.wild.get() if self.wild_on.get() else ""

    def keep(self):
        self.a.update(metrics=self.table.read(), wildcard=self.wildcard(),
                      top_n=self.count.get(), avoid=self.avoid.get())

    def leave(self):
        metrics = self.table.read()
        bad = profile.metrics_problem(metrics)
        if bad:
            return bad[0].upper() + bad[1:] + "."
        top_n = profile.how_many(self.count.get())
        if not top_n:
            return "How many jobs to show is a whole number, like 15."
        if self.wild_on.get() and not self.wild.get():
            return "Say what the wild card should look for, or untick it."
        self.a.update(metrics=metrics, wildcard=self.wildcard(), top_n=top_n,
                      avoid=self.avoid.get())
        return ""


class BridgeForm(ttk.Frame):
    """One bridge list."""

    def __init__(self, parent, w, old=None):
        super().__init__(parent, padding=(14, 14, 10, 14))
        self.w, self.old = w, old
        b = old or {"name": "", "terms": [], "words": None, "salary": "",
                    "top_n": profile.SHOW_BRIDGE, "resume_match": False, "avoid": "",
                    "miles": "",
                    "metrics": deepcopy(profile.BRIDGE_METRICS)}
        self.name = Field(self, "Name of This List", b["name"].replace("_", " "),
                          "Example: kitchen", 20)
        self.terms = Field(self, "Job Titles to Search For", ", ".join(b["terms"]),
                           "Comma separated. Example: Line Cook, Prep Cook", 70)
        self.terms.frame.pack(pady=0)
        self.words = label(self, "", soft=True)
        self.words.pack(anchor="w", pady=(0, 13))
        self.terms.var.trace_add("write", lambda *_: self.look())
        self.salary = PayField(self, "Lowest Pay You Would Take Here", b["salary"],
                               "hour", lambda: w.a["country"])
        self.miles = Field(self, "Maximum Distance for These Jobs (Optional)", b.get("miles") or "",
                           " ", DIGITS, unit="miles")
        self.count = Field(self, "How Many Jobs to Show", b["top_n"],
                           "The best ones of each run. They come on top of your main "
                           "list.", DIGITS)
        self.avoid = Field(self, *AVOID_BOX[:1], b["avoid"], AVOID_BOX[1], 70)
        self.match = tk.BooleanVar(value=b["resume_match"])
        ttk.Checkbutton(self, text="Compare how similar the job description is to my "
                        "resume", variable=self.match).pack(anchor="w")
        label(self, "Leave this off if these jobs don't have to be related to your "
              "resume's history. Check it if you are looking in the same field.",
              soft=True).pack(anchor="w", padx=(24, 0))
        self.builder = tk.BooleanVar(value=bool(b.get("builder")))
        self.custom = ttk.Frame(self)
        ttk.Checkbutton(self.custom, text="Build a custom resume for each of these jobs",
                        variable=self.builder, command=self.look).pack(
                            anchor="w", pady=(8, 0))
        label(self.custom, "Off: you apply to all of them with one resume. On: the bot "
              "asks about skills for each job here too.",
              soft=True).pack(anchor="w", padx=(24, 0))
        self.tag = Field(self.custom, "One Skill to Add to This List's Resume (Optional)",
                         b.get("tag") or "", "It goes where your resume says <tag>, on the "
                         "one resume for all of these jobs. Blank = your usual resume. "
                         "Example: Food Safety", 32)
        self.good = label(self, "What Makes a Job on This List Good?", bold=True)
        self.good.pack(anchor="w", pady=(14, 0))
        label(self, "Starts with how fast you would be hired and how well it pays. "
              "Change them, add your own, or replace them with your main questions. Each "
              "job also shows whether it offers health coverage.", soft=True).pack(anchor="w", pady=(0, 8))
        self.table = Questions(self, b["metrics"], profile.EXAMPLE_METRICS,
                               lambda: w.a["metrics"])
        self.table.pack(fill="x")
        self.look()

    def look(self):
        """What depends on other boxes and pages: the title words, the currency, the
        main questions, and the resume choice, which only the bot can do."""
        words = profile.title_words(setup._listify(self.terms.get()), self.w.a["terms"],
                                    (self.old or {}).get("words"))
        self.words.configure(text="A job goes in this list when its title has: "
                             + ", ".join(words) if words else "")
        self.salary.look()
        near = self.w.a["country"] == "USA" and self.w.a["home"]
        self.miles.hint.configure(text=(
            f"Blank = the same as your main list, {self.w.a['radius']} miles. A smaller number if "
            "you wouldn't drive that far for these.") if near else
            "This needs your ZIP code. Add it on the Job Search page.")
        if self.w.a["country"] == "USA":
            self.miles.frame.pack(fill="x", pady=(0, 13), anchor="w", before=self.count.frame)
        else:
            self.miles.frame.pack_forget()
        self.table.offer()
        if self.w.advanced:
            self.custom.pack(anchor="w", before=self.good)
            if self.builder.get():          # each job gets a skill of its own
                self.tag.frame.pack_forget()
            else:
                self.tag.frame.pack(fill="x", anchor="w", padx=(24, 0), pady=(8, 0))
        else:
            self.custom.pack_forget()

    def read(self, strict=True) -> dict:
        """The list as typed. PayProblem when the pay can't be read."""
        terms = setup._listify(self.terms.get())
        try:
            pay = profile.pay_setting(self.salary.read())
        except profile.PayProblem:
            if strict:
                raise
            pay = ""
        new = {"name": profile.clean_name(self.name.get()), "terms": terms,
               "words": (self.old or {}).get("words"),      # only changed by hand
               "salary": pay,
               "top_n": profile.how_many(self.count.get(), every=True)
               or self.count.get(), "builder": self.builder.get(),
               "tag": "" if self.builder.get() else self.tag.get(),
               "miles": int(self.miles.get()) if self.miles.get().isdigit()
               and int(self.miles.get()) else self.miles.get().strip("0"),
               "resume_match": self.match.get(), "avoid": self.avoid.get(),
               "metrics": self.table.read()}
        old = self.old or {}
        if old.get("raw") and all(str(new[k]) == str(old.get(k)) for k in new):
            return old                      # untouched: written back as it was
        return {**new, "extra": old.get("extra") or [], "changed": True}


class Bridges(Page):
    short = "Bridge Lists"
    title = "Do You Want a Bridge List Too?"
    intro = ("A bridge list is a second list, ranked apart from your main one: a job "
             "to pay the bills while you look, or another field you would also "
             "take. Each has its own searches and its own questions, and you can "
             "have several.")

    def build(self, f):
        self.on = tk.BooleanVar(value=bool(self.a["bridges"]))
        ttk.Radiobutton(f, text="No, just my main list", value=False,
                        variable=self.on, command=self.show).pack(anchor="w")
        ttk.Radiobutton(f, text="Yes, add bridge lists", value=True,
                        variable=self.on, command=self.show).pack(anchor="w", pady=4)
        self.area = ttk.Frame(f)
        row = ttk.Frame(self.area)
        row.pack(anchor="w", pady=(12, 8))
        ttk.Button(row, text="+  Add another list", command=self.add).pack(side="left")
        ttk.Button(row, text="Remove this list", command=self.remove).pack(
            side="left", padx=8)
        self.tabs = ttk.Notebook(self.area)
        self.tabs.pack(fill="both", expand=True)
        self.forms = []
        for b in self.a["bridges"]:
            self.add(b)
        self.show()

    def show(self):
        if self.on.get():
            if not self.forms:
                self.add()
            self.area.pack(fill="both", expand=True)
        else:
            self.area.pack_forget()

    def shown(self):
        for form in self.forms:
            form.look()

    def add(self, old=None):
        form = BridgeForm(self.tabs, self.w, old)
        self.forms.append(form)
        self.tabs.add(form, text="New list")
        form.name.var.trace_add("write", lambda *_: self.tabs.tab(
            form, text=form.name.get() or "New list"))
        form.name.var.set(form.name.var.get())
        self.tabs.select(form)

    def remove(self):
        if not self.forms:
            return
        form = self.forms[self.tabs.index("current")]
        if form.name.get() and not messagebox.askyesno(
                "Automatch", f"Remove the list \"{form.name.get()}\"?"):
            return
        self.tabs.forget(form)
        self.forms.remove(form)
        form.destroy()
        if not self.forms:
            self.on.set(False)
            self.show()

    def keep(self):
        self.a["bridges"] = [form.read(strict=False) for form in
                             (self.forms if self.on.get() else [])]

    def leave(self):
        out = []
        for form in self.forms if self.on.get() else []:
            try:
                b = form.read()
            except profile.PayProblem as e:
                form.salary.look(done=True)
                self.tabs.select(form)
                return f"{form.name.get() or 'New list'}: lowest pay: {e}"
            bad = profile.bridge_problem(b, {x["name"] for x in out}) \
                or setup.tag_problem(b["tag"]) \
                or setup.far_problem(b.get("miles"), self.a["radius"])
            if bad:
                self.tabs.select(form)
                return f"{form.name.get() or 'New list'}: {bad}."
            out.append(b)
        self.a["bridges"] = out
        return ""


class Resume(Page):
    short = "Resume"
    title = "Upload Your Resume"
    with_bot = ("Upload Your Resume For Custom Skills Per Job "
                "(asked via Discord bot)")

    def build(self, f):
        self.bad = ""                       # what is wrong with the file you chose
        self.help = label(f, "")
        self.help.pack(anchor="w", pady=(0, 14))
        row = ttk.Frame(f)
        row.pack(anchor="w")
        ttk.Button(row, text="Choose a file...", command=self.choose).pack(side="left")
        ttk.Button(row, text="Open the example", command=self.example).pack(
            side="left", padx=8)
        self.said = label(f, "")
        self.said.pack(anchor="w", pady=(12, 0))
        self.place = label(f, "", soft=True)
        self.place.pack(anchor="w", pady=(4, 0))
        # the example with its <tag> marked; no picture is no reason to stop
        try:
            self.image = tk.PhotoImage(file=str(PICTURE))
        except tk.TclError:
            self.image = ""
        self.picture = ttk.Label(f, image=self.image)

    def shown(self):
        self.w.views[self.w.PAGES.index(Resume)].title.configure(
            text=self.with_bot if self.w.advanced else self.title)
        if self.w.advanced:
            self.picture.pack(anchor="w", pady=(14, 0))
        else:
            self.picture.pack_forget()
        self.help.configure(text=(
            "Word (.docx) or text (.txt). Only you get to see it: Ollama runs on this "
            "computer, and the bot only writes to you.\n"
            "For each job, the bot asks in Discord which of its skills you have, and "
            "sends you a copy of your resume with that skill in it. "
            "So it needs to know where to place the skill once selected. Type "
            f"\"{setup.MARKER},\" with the comma, in your skills section, between two "
            "skills like in the picture, and save.")
            if self.w.advanced else
            "Word (.docx) or text (.txt). It stays on this computer.\n"
            "Ollama compares every job with it to rank your list. Your resume itself is "
            "not changed: you apply with your own. To get a copy for each job with a "
            "matching skill in it, choose Full on the Start page.")
        self.tell()

    def have(self) -> Path:
        return setup.RESUME_TEMPLATE if self.w.advanced else setup.RESUME

    def saved_at(self) -> Path:
        """The copy in use: your own Word file where that one is kept."""
        word = setup.RESUME_TEMPLATE.with_suffix(".docx")
        return word if self.w.advanced and word.exists() else self.have()

    def tell(self):
        ok, problem = self.have().exists(), self.bad
        self.place.configure(text=(
            f"Saved in: {self.saved_at()}\n"
            "This is Automatch's own copy. When you change your resume, choose it here "
            "again.") if ok else "")
        if problem and ok:
            problem += "\nYour earlier resume is still the one in use."
        self.said.configure(
            text=problem or (f"✓ Your resume is saved ({len(self.have().read_text(encoding='utf-8', errors='ignore').split())} words)."
                             if ok else "No resume chosen yet."),
            style="Bad.TLabel" if problem else "Good.TLabel" if ok else "Soft.TLabel")

    def example(self):
        name = "resume_tag.example.docx" if self.w.advanced else "resume.example.docx"
        webbrowser.open((setup.HERE / "docs" / name).as_uri())

    def choose(self):
        cmd = system_picker()
        if not cmd:
            return self.chosen(filedialog.askopenfilename(
                title="Your resume", filetypes=[("Resume", "*.docx *.txt *.md"),
                                                ("All files", "*")]))
        self.w.work(lambda: subprocess.run(cmd, capture_output=True, text=True)
                    .stdout.strip(), lambda got, err: self.chosen(got))

    def chosen(self, got):
        if got:
            bad = setup.save_resume(Path(got), self.w.advanced)
            self.bad = bad[:1].upper() + bad[1:]
            self.tell()

    def leave(self):
        if self.have().exists():
            return ""
        if self.w.advanced and (setup.MARKER in self.bad or
                                not self.bad and setup.RESUME.exists()):
            return (f"Your resume has no {setup.MARKER} in it. Type \"{setup.MARKER},\" in its "
                    "skills section, save it, and choose it again.")
        return self.bad or "Choose your resume first."


class Discord(Page):
    short = "Discord Bot"
    title = "Your Discord Bot"
    yours = "The bot is yours alone: it runs on this computer and messages only you."
    intro = (yours + " Making one is free and takes about ten minutes. Do the steps in "
             "order; a ✓ shows what works.")

    def wanted(self):
        return self.w.advanced

    def build(self, f):
        env = setup._env()
        self.marks, self.channel, self.bot = {}, env.get("DISCORD_CHANNEL_ID", ""), {}
        self.again, self.looks = None, 0
        # the saved token, the last one Discord answered about, and why it refused it
        self.saved, self.asked, self.refused = env.get("DISCORD_BOT_TOKEN", ""), "", ""
        extras = {"token": self.ask_token, "invite": self.ask_invite,
                  "id": self.ask_id, "test": self.ask_test,
                  "review": self.ask_review}
        # a bot you made before: only what you may want to change, and locked
        self.have, self.changing, self.how = bool(env.get("DISCORD_BOT_TOKEN")), set(), {}
        self.parts = {}
        for n, (key, title, todo, links) in enumerate(setup.discord_steps(), 1):
            part = ttk.Frame(f)
            line = tk.Frame(part, height=1, bg=DIVIDER)
            head = ttk.Frame(part)
            head.pack(anchor="w")
            name = label(head, bold=True)
            name.pack(side="left")
            self.marks[key] = label(head)
            self.marks[key].pack(side="left", padx=12)
            body = ttk.Frame(part)
            body.pack(anchor="w", padx=(22, 0))
            words, box = ttk.Frame(body), ttk.Frame(body)
            box.pack(anchor="w")
            for x in todo:
                label(words, x, wrap=740).pack(anchor="w", pady=(4, 0))
            if links:
                row = ttk.Frame(words)
                row.pack(anchor="w", pady=(4, 0))
                for text, url in links:
                    x = link(row, text, url)
                    x.pack(side="left", padx=(0, 24))
                    if url == setup.BOT_PAGE:   # once the bot is known: its own page
                        x.bind("<Button-1>", lambda e: webbrowser.open(self.bot_page()))
            if key in extras:
                extras[key](box, env)
            self.parts[key] = (part, line, head, name, f"{n}.  {title}", words, box)
        self.more = ttk.Button(f, text="Show every step of making a bot",
                               command=lambda: self.arrange(True))
        self.arrange(not self.have)

    # what can be changed on a bot you have: its step, and what that is called then
    MINE = {"token": "Your Bot's Token", "id": "Who the Bot Writes To", "test": "Try It",
            "review": "Review (Optional)"}

    def arrange(self, every):
        """Every step of making a bot, or only what can be changed on yours."""
        self.every, first = every, True
        self.w.views[self.w.PAGES.index(Discord)].intro.configure(
            text=self.intro if every else self.yours)
        self.more.pack_forget()
        for key, (part, line, head, name, title, words, box) in self.parts.items():
            part.pack_forget()
            if not every and key not in self.MINE:
                continue
            part.pack(fill="x", anchor="w")
            name.configure(text=title if every else self.MINE[key])
            if first:
                line.pack_forget()
            else:
                line.pack(fill="x", pady=(12, 10), before=head)
            if every or key in ("test", "review"):
                words.pack(anchor="w", before=box)
            else:
                words.pack_forget()
            first = False
        if not every:
            self.more.pack(anchor="w", pady=(22, 0))

    def lock(self, f, key, field, what, how, url=""):
        """A saved token or ID can't be changed by accident: a button opens its box."""
        saved = field.get()
        if not self.have or not saved:
            return
        field.box.state(["disabled"])
        button = ttk.Button(f, text=f"Change the {what}")
        button.pack(side="left", padx=(0, 8))
        self.how[key] = ttk.Frame(f.master)
        label(self.how[key], how, wrap=740).pack(anchor="w", pady=(8, 0))
        if url:
            x = link(self.how[key], "Open your bot's page", url)
            x.bind("<Button-1>", lambda e: webbrowser.open(self.bot_page()))
            x.pack(anchor="w", pady=(4, 0))

        def press():
            now = key not in self.changing
            (self.changing.add if now else self.changing.discard)(key)
            field.box.state(["!disabled" if now else "disabled"])
            field.var.set("" if now else saved)
            button.configure(text="Keep the old one" if now else f"Change the {what}")
            if now:
                self.how[key].pack(anchor="w")
                field.box.focus_set()
            else:
                self.how[key].pack_forget()
            if key == "token":
                self.said.configure(text="")
                if not now:
                    self.check()
        button.configure(command=press)

    def ask_review(self, f, env):
        self.grade = tk.BooleanVar(value=self.w.review)
        ttk.Checkbutton(f, text="Turn on the review", variable=self.grade).pack(
            anchor="w", pady=(8, 0))

    def shown(self):
        if self.token.get():
            self.check()

    def ask_token(self, f, env):
        row = ttk.Frame(f)
        row.pack(anchor="w", pady=(8, 0))
        self.token = Field(row, "Token", env.get("DISCORD_BOT_TOKEN", ""), width=70,
                           show="•")
        buttons = ttk.Frame(row)
        buttons.pack(anchor="w")
        self.lock(buttons, "token", self.token, "token",
                  "On your bot's page click Bot, then Reset Token. Copy the new token and "
                  "paste it here. The old one stops working right away.", setup.BOT_PAGE)
        ttk.Button(buttons, text="Check the token", command=self.check).pack(side="left")
        self.said = label(f, "", soft=True)
        self.said.pack(anchor="w", pady=(6, 0))
        self.token.var.trace_add("write", lambda *_: self.pasted())

    def ask_invite(self, f, env):
        self.invite = ttk.Button(f, text="Open the invite", state="disabled",
                                 command=self.add_bot)
        self.invite.pack(anchor="w", pady=(8, 0))
        self.first = label(f, f"Paste the token first (step {setup.STEP['token']}).",
                           soft=True)
        self.first.pack(anchor="w", pady=(4, 0))

    def ask_id(self, f, env):
        row = ttk.Frame(f)
        row.pack(anchor="w", pady=(8, 0))
        self.uid = Field(row, "Your User ID", env.get("DISCORD_USER_ID", ""),
                         "Your lists and resumes go to this ID, and the bot only listens to "
                         "it. That is why it is locked." if self.have else "", width=21)
        buttons = ttk.Frame(row)
        buttons.pack(anchor="w")
        steps = {key: todo for key, _, todo, _ in setup.discord_steps()}
        self.lock(buttons, "id", self.uid, "ID", "\n".join(steps["id"]))

    def ask_test(self, f, env):
        ttk.Button(f, text="Send me a test message", command=self.ping).pack(
            anchor="w", pady=(8, 0))
        self.pinged = label(f, "", soft=True)
        self.pinged.pack(anchor="w", pady=(6, 0))

    def mark(self, key, ok, yes, no):
        """Say beside a step's title whether it is done. ok None = can't tell."""
        self.marks[key].configure(
            text="" if ok is None else f"✓ {yes}" if ok else f"✗ {no}",
            style="Good.TLabel" if ok else "Bad.TLabel")

    def pasted(self):
        """A whole token in the box is checked without a click."""
        now = self.token.get()
        if re.fullmatch(r"[\w-]{18,}\.[\w-]{5,}\.[\w-]{25,}", now):
            self.w.root.after(300, lambda: self.token.get() == now and self.check())

    def check(self):
        self.said.configure(text="Asking Discord...", style="Soft.TLabel")
        self.looks = 0
        self.look(self.token.get())

    def look(self, token, then=None):
        """Ask Discord how the bot is doing, and mark the steps with it."""
        def done(result, err):
            if token != self.token.get():           # changed since
                return
            self.bot, bad = result or ({}, str(err))
            # no internet is no reason to stay on this page; a wrong token is
            self.asked, self.refused = token, bad if re.search(r"\bstep \d", bad) else ""
            self.said.configure(
                text=bad or f"✓ It works. Your bot is called {self.bot['name']}.",
                style="Bad.TLabel" if bad else "Good.TLabel")
            self.mark("intent", self.bot.get("intent"), "on",
                      "Message Content Intent is still off")
            servers = self.bot.get("servers")
            self.mark("invite", None if servers is None else bool(servers),
                      "in " + ", ".join((servers or [])[:3]), "not in a server yet")
            self.invite.configure(state="normal" if self.bot else "disabled")
            self.w.stop("")                 # "Paste the token" is done
            if self.bot:
                self.first.pack_forget()
            if then:
                then()
            if self.missing() or self.refused:
                self.arrange(True)          # it names a step, so show them
            self.watch()
        self.w.work(lambda: setup.bot_check(token), done)

    def missing(self) -> str:
        """What Discord says still has to be done, or ''. Without these two the bot
        can't start, or can't reach you."""
        if self.bot.get("intent") is False:
            return ("Message Content Intent is still off (step "
                    f"{setup.STEP['intent']}). The bot can't start without it.")
        if self.bot.get("servers") == []:
            return ("The bot isn't in a server yet (step "
                    f"{setup.STEP['invite']}), so it can't message you.")
        return ""

    def watch(self):
        """While something is missing, look again every few seconds: the ✓ shows up
        by itself once you did it in Discord."""
        if self.again:
            self.w.root.after_cancel(self.again)
            self.again = None
        if self.missing() and self.looks < 200 and self.w.pages[self.w.at] is self:
            self.looks += 1
            self.again = self.w.root.after(4000, lambda: self.look(self.token.get()))

    def bot_page(self) -> str:
        bot = self.bot.get("id")
        return f"{setup.BOT_PAGE}/{bot}/bot" if bot else setup.BOT_PAGE

    def add_bot(self):
        webbrowser.open(self.bot["invite"])
        self.looks = 0
        self.watch()

    def ping(self):
        self.pinged.configure(text="Sending...", style="Soft.TLabel")
        token, uid = self.token.get(), self.uid.get()
        missing = self.unfilled()
        if not missing and uid == self.bot.get("id"):
            missing = (f"That is the bot's ID. Copy your own (step {setup.STEP['id']}).")
        if missing:
            return self.pinged.configure(text=missing, style="Bad.TLabel")

        def done(problem, err):
            problem = str(err) if err else problem
            if re.search(r"\bstep \d", problem):
                self.arrange(True)
            off = self.bot.get("intent") is False
            self.pinged.configure(
                text=problem or "✓ Sent. Look at your Discord messages." + (
                    " But the bot can't read your answers yet: turn on Message "
                    f"Content Intent (step {setup.STEP['intent']})." if off else ""),
                style="Bad.TLabel" if problem or off else "Good.TLabel")
        self.look(token, lambda: self.w.work(lambda: setup.hello(
            token, uid, self.channel, "typing `automatch` in your terminal"), done))

    def unfilled(self) -> str:
        if self.changing and not all(x.get() for x in (self.token, self.uid)):
            return ("Paste the new one, or click Keep the old one.")
        if not self.token.get():
            return f"Paste the bot's token (step {setup.STEP['token']})."
        if not self.uid.get().isdigit() and not self.channel:
            return (f"Paste your user ID (step {setup.STEP['id']}). It is a long "
                    "number, not your name.")
        return ""

    def leave(self):
        bad = self.unfilled()
        if bad:
            return bad
        if self.token.get() not in (self.asked, self.saved):
            self.said.configure(text="Asking Discord...", style="Soft.TLabel")
            self.looks = 0
            self.look(self.token.get(), lambda: self.w.pages[self.w.at] is self
                      and self.w.forward())     # it goes on by itself, or says why not
            return "Checking the token with Discord..."
        self.w.review = self.grade.get()
        self.w.discord = {"DISCORD_BOT_TOKEN": self.token.get(),
                          "DISCORD_USER_ID": self.uid.get(),
                          "DISCORD_CHANNEL_ID": self.channel}
        return self.refused or self.missing()


class Config(Page):
    """Only when changing a setup you have: what works as it comes, so nobody is
    asked for it at first."""
    short = title = "Config"
    intro = ("These work fine as they are. Change one when you want something to work "
             "differently.")

    def wanted(self):
        return self.w.editing

    def build(self, f):
        c = self.w.config
        label(f, "Where to Search", bold=True).pack(anchor="w")
        self.on = {}
        for key, name in setup.BOARDS:
            self.on[key] = tk.BooleanVar(value=key in c["sites"])
            ttk.Checkbutton(f, text=name, variable=self.on[key]).pack(anchor="w")
        label(f, "Work at a Startup is on the Job Search page, under Prefer startups.",
              soft=True).pack(
            anchor="w", pady=(0, 8))
        self.postdocs = tk.BooleanVar(value=c["postdocs"])
        ttk.Checkbutton(f, text="Include postdoctoral positions",
                        variable=self.postdocs).pack(anchor="w")
        label(f, "They need a PhD. Off: they are skipped before grading. If one of your job "
              "titles says postdoc, they are always included.", soft=True).pack(
            anchor="w", padx=(24, 0), pady=(0, 13))
        self.days = Field(f, "Hide a Job You Were Shown For", c["days"],
                          "So the same jobs don't come back every run, also when they are "
                          "posted again. 0 = don't hide them.", DIGITS, after="Days")
        divider(f)
        self.match = Field(
            f, "How Much Your Resume's Cosine Similarity Counts", c["match"],
            "Cosine similarity says how alike your resume and a job description are. Ollama "
            "turns both texts into numbers and compares them: 1 = identical, and most jobs "
            "get 0.55 to 0.75.\n"
            "What you pick here is its weight in the scores of your main list, next to the "
            "weights of your questions: 1 = the same as a question with weight 1, 0 = not "
            "used.", 4,
            choices=sorted({"0", "0.5", "1", "1.5", "2", "3", c["match"]}, key=float))
        divider(f)
        label(f, "Boost Values", bold=True).pack(anchor="w")
        label(f, "A job's score runs from 0 to 1. When a line below is true for a job, the "
              "number in front of it is added to that job's score. A minus takes points off, "
              "0 changes nothing.", soft=True).pack(anchor="w")
        table = ttk.Frame(f)
        table.pack(anchor="w", pady=(10, 0))
        table.columnconfigure(1, minsize=600)
        self.boosts, self.lines, at = {}, {}, 0
        self.lists = {}
        for group, _, _, _, rows in setup.boost_rows(self.a, c["boosts"]):
            if at:                          # a line between the groups
                tk.Frame(table, height=1, bg=DIVIDER).grid(
                    row=at, column=0, columnspan=2, sticky="ew", pady=12)
            head = ttk.Frame(table)
            head.grid(row=at + 1, column=0, columnspan=2, sticky="w")
            label(head, group, bold=True).pack(side="left")
            self.lists[group] = label(head, "", soft=True)
            self.lists[group].pack(side="left", padx=(14, 0))
            self.lines[group] = label(table, "", soft=True, wrap=680)
            self.lines[group].grid(row=at + 2, column=0, columnspan=2, sticky="w", pady=(0, 4))
            at += 3
            for key, _ in rows:
                self.boosts[key] = tk.StringVar(value=profile.score_change(c["boosts"][key]))
                self.boosts[key].trace_add("write", lambda *_: self.explain())
                ttk.Entry(table, textvariable=self.boosts[key], width=6).grid(
                    row=at, column=0, sticky="nw", pady=2)
                self.lines[key] = label(table, "", wrap=600)
                self.lines[key].grid(row=at, column=1, sticky="w", padx=(12, 0), pady=2)
                at += 1
        ttk.Button(f, text="Back to the start values", command=self.reset).pack(
            anchor="w", pady=(8, 8))
        self.full = ttk.Frame(f)            # what only the Full version uses
        divider(self.full)
        self.wait = Field(self.full, "Wait for Your Answer in Discord For", c["wait"],
                          "When the bot asks which skills you have. After that the run stops "
                          "there, and !build goes on from it.", DIGITS, after="Minutes")
        self.many = Field(self.full, "Skills to Suggest Per Job", c["skills"],
                          "How many skills the bot offers for each job, from 1 to 10. Counts "
                          "for jobs graded from now on.", DIGITS)
        self.limit = Field(
            self.full, "Skill Length Limit", c["limit"],
            "The longest skill the bot may put on your resume, spaces included. A longer one "
            "starts a new line in your skills section, which can push your resume onto a "
            "second page.\n"
            "To find your limit: open your resume in Word, delete <tag> and type normal words "
            "in its place until the line breaks. Count the characters that fit before it "
            "did, spaces included. That is your limit.", DIGITS, after="Characters")
        self.gone = []                      # (list, skill) removed since it opened
        label(self.full, "Your Stored Skills", bold=True).pack(anchor="w")
        label(self.full, "The skills you said yes to in Discord. The bot adds them to later "
              "resumes by itself, without asking again. Add one below, or click Remove next "
              "to one to take it off. A change counts right away.",
              soft=True).pack(anchor="w")
        self.bank = ttk.Frame(self.full)
        self.bank.pack(anchor="w", pady=(6, 0))
        row = ttk.Frame(self.full)
        row.pack(anchor="w", pady=(8, 0))
        self.new = tk.StringVar()
        box = ttk.Entry(row, textvariable=self.new, width=tailor.max_tag_chars())
        box.pack(side="left")
        box.bind("<Return>", lambda e: self.add_skill())
        ttk.Button(row, text="Add a skill", command=self.add_skill).pack(
            side="left", padx=8)
        self.said = label(self.full, "")
        self.said.pack(anchor="w", pady=(4, 0))
        divider(self.full)
        label(self.full, "Application Notes", bold=True).pack(anchor="w")
        self.note = tk.BooleanVar(value=c["note"])
        ttk.Checkbutton(self.full, text="Write a short note for each Work at a Startup job",
                        variable=self.note, command=self.show_note).pack(anchor="w")
        label(self.full, "That site asks why you want to work there. The bot sends the note "
              "together with your resume, ready to copy.", soft=True).pack(
            anchor="w", padx=(24, 0))
        self.note_area = ttk.Frame(self.full)
        self.about = tk.BooleanVar(value=c["note_company"])
        ttk.Checkbutton(self.note_area, text="Say what the company does",
                        variable=self.about).pack(anchor="w", pady=(6, 0))
        label(self.note_area, "Ollama reads the company's own description and writes where "
              "the note says <WHAT THEY DO>. Everything else is your wording, so it can't "
              "make up things about you. Read it before you send it.", soft=True).pack(
            anchor="w", padx=(24, 0), pady=(0, 8))
        self.text = textbox(self.note_area, 70, 6, c["note_text"])
        self.text.pack(anchor="w")
        label(self.note_area, "<COMPANY>, <ROLE TITLE> and <NAME> are filled in for each job. "
              "If nothing is known about a company, the sentence with <WHAT THEY DO> is left "
              "out. <CLEARANCE> only adds something if you write a clearance_line in "
              "config.yaml.", soft=True).pack(anchor="w", pady=(4, 0))
        self.show_note()

    def show_note(self):
        if self.note.get():
            self.note_area.pack(anchor="w", padx=(24, 0))
        else:
            self.note_area.pack_forget()

    def explain(self):
        """What each boost value means, with your answers and the numbers in the boxes."""
        now = {}
        for key, var in self.boosts.items():
            typed = setup.read_boost(var.get())     # half typed: the last good one
            now[key] = self.w.config["boosts"][key] if typed is None else typed
        for group, lists, about, on, rows in setup.boost_rows(self.a, now):
            self.lists[group].configure(text=lists if self.a["bridges"] else "")
            self.lines[group].configure(text=about if on else setup.BOOST_OFF)
            for key, says in rows:
                self.lines[key].configure(text=says, style="TLabel" if on else "Soft.TLabel")

    def shown(self):
        self.explain()
        if self.w.advanced:
            self.full.pack(fill="x", anchor="w")
            self.list_skills()
        else:
            self.full.pack_forget()

    def reset(self):
        for key, var in self.boosts.items():
            var.set(profile.score_change(profile.BOOSTS[key]))

    def list_skills(self):
        for x in self.bank.winfo_children():
            x.destroy()
        files = [paths.APPROVED, *sorted(paths.CONFIG_DIR.glob("approvedskills_*.txt"))]
        limit = self.most()
        have = {f: [(s, False) for s in tailor.approved_raw(f)]
                + [(s, True) for g, s in self.gone if g == f] for f in files}
        at = -1
        for f, skills in have.items():
            if skills and sum(map(bool, have.values())) > 1:
                at += 1
                name = f.stem.partition("_")[2].replace("_", " ").title() or "Main List"
                label(self.bank, name, bold=True).grid(
                    row=at, column=0, columnspan=4, sticky="w", pady=(6, 0))
            for i, (skill, out) in enumerate(skills):       # two beside each other
                at += not i % 2
                note = " (removed)" if out else "" if tailor.fits_tag(skill, limit) else \
                    " (too long, not used)"
                label(self.bank, skill + note, soft=bool(note)).grid(
                    row=at, column=i % 2 * 2, sticky="w", padx=(0, 10), pady=2)
                ttk.Button(self.bank, text="Put it back" if out else "Remove", width=0,
                           style="Small.TButton", command=lambda f=f, s=skill, out=out:
                           self.put_back(f, s) if out else self.remove(f, s)).grid(
                    row=at, column=i % 2 * 2 + 1, sticky="w", padx=(0, 36), pady=2)
        if at < 0:
            label(self.bank, "None yet. Each stored skill shows up here with a Remove "
                  "button.",
                  soft=True).grid(row=0, column=0)

    def remove(self, f, skill):
        tailor.approved_remove(skill, f)
        self.gone.append((f, skill))
        self.list_skills()

    def put_back(self, f, skill):
        tailor.approved_add(skill, f)
        self.gone.remove((f, skill))
        self.list_skills()

    def most(self) -> int:
        """The skill length limit in the box, also before it is saved."""
        typed = self.limit.get()
        return int(typed) if typed.isdigit() and int(typed) else tailor.max_tag_chars()

    def add_skill(self):
        skill = self.new.get().strip()
        ok = bool(skill) and tailor.approved_add(skill, most=self.most())
        self.said.configure(
            text="" if ok else "Type a skill first." if not skill else
            f"Too long: your skill length limit is {self.most()} characters.",
            style="Bad.TLabel")
        if ok:
            self.new.set("")
            self.gone = [x for x in self.gone if x[1].lower() != skill.lower()]
            self.list_skills()

    def leave(self):
        sites = [k for k, v in self.on.items() if v.get()]
        if not sites and not self.w.waas:
            return "Leave at least one job site on."
        note = self.text.get("1.0", "end").strip()
        if self.w.advanced and self.note.get():
            if not note:
                return "Write your application note, or turn the notes off."
            if self.about.get() and "<WHAT THEY DO>" not in note:
                return ("Your application note has no <WHAT THEY DO>. Put it where the note "
                        "should say what the company does, or turn that off.")
        new = {"sites": sites, "match": self.match.get(), "postdocs": self.postdocs.get(),
               "note": self.note.get(), "note_company": self.about.get(),
               "note_text": note or self.w.config["note_text"]}
        for key, field, least, most, what in (
                ("days", self.days, 0, 999, "days a job stays hidden"),
                ("wait", self.wait, 1, 999, "minutes the bot waits"),
                ("skills", self.many, 1, 10, "skills to suggest"),
                ("limit", self.limit, 5, 80, "skill length limit")):
            typed = field.get()
            if not typed.isdigit() or not least <= int(typed) <= most:
                return f"Use a whole number from {least} to {most} for the {what}."
            new[key] = int(typed)
        new["boosts"] = {}
        for group, _, _, _, rows in setup.boost_rows(self.a, self.w.config["boosts"]):
            for key, _ in rows:
                typed = self.boosts[key].get()
                n = new["boosts"][key] = setup.read_boost(typed)
                if n is None:
                    return (f"Boost Values, {group}: \"{typed}\" doesn't work there. Use a "
                            "number from -1 to 1, like 0.1.")
        if new["boosts"] != self.w.config["boosts"]:
            self.w.config.update(new)
            self.w.rebuild(Search)          # its texts say these numbers
        self.w.config.update(new)
        return ""


class Finish(Page):
    short = "Finish"
    title = "Ready to Save"

    def build(self, f):
        self.box = ttk.Frame(f)
        self.box.pack(fill="x")
        label(f, "Spelling", bold=True).pack(anchor="w", pady=(20, 2))
        self.said = label(f, "", soft=True)
        self.said.pack(anchor="w")
        self.found = ttk.Frame(f)
        self.found.pack(anchor="w")
        label(f, "Desktop Icon", bold=True).pack(anchor="w", pady=(20, 2))
        # offered at the first setup; after that it says whether you have one
        if self.w.icon is None:
            self.w.icon = not self.w.editing or desktop_icon.there()
        self.icon = tk.BooleanVar(value=self.w.icon)
        ttk.Checkbutton(f, text="Put an Automatch icon on my desktop", variable=self.icon,
                        command=self.keep).pack(anchor="w")
        self.does = label(f, "", soft=True)
        self.does.pack(anchor="w", padx=(24, 0))
        tk.Frame(f, height=1, bg=DIVIDER).pack(fill="x", pady=(24, 14))
        label(f, setup.SUPPORT[0]).pack(anchor="w")
        link(f, setup.DONATE.partition("//")[2], setup.DONATE).pack(anchor="w", pady=4)
        label(f, setup.SUPPORT[1]).pack(anchor="w")
        self.asked, self.busy, self.waited, self.ticks = None, False, None, {}

    def keep(self):
        self.w.icon = self.icon.get()

    def shown(self):
        for x in self.box.winfo_children():
            x.destroy()
        a = self.a
        self.does.configure(text=setup.ICON[self.w.advanced])
        skipped = self.w.unfinished()
        rows = [("Main List", ", ".join(a["terms"]) or "no job titles yet"),
                ("Where", f"{a['loc'] or 'no city yet'}, {a['country']}, within "
                          f"{a['radius']} miles"),
                ("Questions", ", ".join(m["name"].replace("_", " ")
                                        for m in a["metrics"]) or "none yet")]
        rows += [("Not Considered", a["avoid"])] * bool(a["avoid"])
        if a["places"]:
            rows.insert(2, ("Workplace", ", ".join(
                name for key, name, _ in setup.WORKPLACES if key in a["places"])))
        if a["job_types"]:
            rows.insert(2, ("Job Type", ", ".join(
                name for key, name in setup.JOB_TYPES if key in a["job_types"])))
        likes = [a["studied"]] * bool(a["prefer_my_field"]) + ["startups"] * bool(
            a["prefer_startups"]) + ["jobs close to you"] * bool(
            a["distance_boost"]) + a["boost_words"]
        rows += [("Moves Up", ", ".join(likes))] * bool(likes)
        less = a["lower_words"] + ["only asks for a degree in " + ", ".join(
            a["avoid_degrees"])] * bool(a["avoid_degrees"])
        rows += [("Moves Down", ", ".join(less))] * bool(less)
        rows += [("Bridge List", f"{b['name'].replace('_', ' ')}: "
                  + ", ".join(b["terms"])) for b in a["bridges"]] or \
            [("Bridge Lists", "none")]
        rows += [("Jobs Each Run", " + ".join(
            [f"{a['top_n']} main"] + ["1 wild card"] * bool(a["wildcard"])
            + [f"{b['top_n']} {b['name'].replace('_', ' ')}" for b in a["bridges"]])),
            ("Max Jobs Scraped", f"{a['cap']} a run" if a["cap"] else "no limit"),
            ("Work at a Startup", "on" if self.w.waas else "off"),
                 ("Ollama Model", self.w.judge)]
        for i, (k, v) in enumerate(rows):
            label(self.box, k, bold=True).grid(row=i, column=0, sticky="nw", pady=3)
            label(self.box, v, wrap=560).grid(row=i, column=1, sticky="w", padx=16)
        if skipped:
            label(self.box, "Not Finished Yet (Click One to Go There)", bold=True).grid(
                row=50, column=0, columnspan=2, sticky="w", pady=(18, 2))
        for n, (i, bad) in enumerate(skipped, 51):
            x = ttk.Label(self.box, text=f"✗  {self.w.pages[i].short}: {bad}",
                          style="Bad.TLabel", cursor="hand2")
            x.grid(row=n, column=0, columnspan=2, sticky="w")
            x.bind("<Button-1>", lambda e, i=i: self.w.jump(i))
        if self.w.checks is None:           # came straight here from a saved draft
            self.w.next.configure(state="disabled")
            wait = "One moment, checking Docker and Ollama..."
            self.w.say(wait)

            def checked(result, err):
                self.w.checks, self.w.have = result or ([], None)
                self.w.next.configure(state="normal")
                if self.w.problem["text"] == wait:
                    self.w.say("")
                if self.w.pages[self.w.at] is self:
                    self.shown()
            self.w.work(lambda: (setup.system_checks(), setup._ollama_models()),
                        checked)
            return
        todo = self.w.unready()
        if todo:
            label(self.box, "Still Needed Before the First Run", bold=True).grid(
                row=99, column=0, columnspan=2, sticky="w", pady=(18, 2))
            for i, t in enumerate(todo):
                ttk.Label(self.box, text=f"✗  {t}", style="Bad.TLabel").grid(
                    row=100 + i, column=0, columnspan=2, sticky="w")
        self.check()

    def check(self):
        """Look for typos, by itself and once for every version of the answers. A
        typo in a job title finds no jobs at all, and nothing would say why."""
        if self.w.have is None or not setup._model_present(self.w.judge, self.w.have):
            self.said.configure(text="Checked here once the Ollama model is downloaded.")
            return
        now = json.dumps(self.a, default=str)
        if now == self.asked:
            return
        self.asked, self.busy, self.waited, self.ticks = now, True, None, {}
        for x in self.found.winfo_children():
            x.destroy()
        self.said.configure(text="Checking your job titles and questions...")

        def done(fixes, err):
            if now != self.asked:           # edited since; a newer check is on
                return
            self.busy = False
            waited, self.waited = self.waited, None
            if waited:                      # Save was clicked while this was going on
                self.w.stop("")
            self.said.configure(text=f"The check failed: {err}" if err else
                                "✓ No typos found." if not fixes else
                                "Did you mean these? The ticked ones are corrected "
                                "when you save.")
            for typed, right in (fixes or {}).items():
                self.ticks[typed, right] = tick = tk.BooleanVar(value=True)
                ttk.Checkbutton(self.found, text=f"{typed}  →  {right}",
                                variable=tick).pack(anchor="w", pady=2)
            if waited and self.w.pages[self.w.at] is self:
                if fixes:
                    self.w.stop("Look at the corrections above, then save.")
                else:
                    self.w.finish(*waited)
        answers, model = deepcopy(self.a), self.w.judge
        self.w.work(lambda: setup.find_typos(answers, model, self.w.saved), done)

    def fixes(self) -> dict:
        return {typed: right for (typed, right), tick in self.ticks.items() if tick.get()}

    def wait(self, run) -> str:
        """Why saving should wait, said once. It saves by itself when the check is done
        and found nothing; a second click goes ahead without it."""
        if not self.busy or self.waited:
            return ""
        self.waited = (run,)
        return ("Still checking your spelling. It saves by itself when that is done, or "
                "click again to save without it.")


# --------------------------------------------------------------- helpers ----
def system_picker() -> list:
    """Linux: the desktop's own file picker, which looks like the rest of it
    (tk's is white and old). [] = use tk's, native on Windows and Mac."""
    if sys.platform.startswith("linux"):
        if shutil.which("zenity"):
            # dark like the wizard, whatever the desktop uses (old + new zenity)
            return ["env", "GTK_THEME=Adwaita:dark",
                    "ADW_DEBUG_COLOR_SCHEME=prefer-dark", "zenity", "--file-selection",
                    "--title=Your resume",
                    "--file-filter=Resume | *.docx *.txt *.md", "--file-filter=All | *"]
        if shutil.which("kdialog"):
            return ["kdialog", "--getopenfilename", str(Path.home()),
                    "Resume (*.docx *.txt *.md)"]
    return []


def run_command(cmd: str, admin: bool) -> str:
    """Run an install command; '' when it worked, else why not. Its output goes
    to output/logs/setup.log."""
    note = ""
    if os.name == "nt":            # its own console shows winget's progress
        r = subprocess.run(cmd, shell=True,
                           creationflags=subprocess.CREATE_NEW_CONSOLE)
        out = ""
    else:
        argv = ["sh", "-c", cmd]
        if admin and shutil.which("pkexec"):
            argv = ["pkexec"] + argv
        elif admin:
            note = " (it asked for your password in the terminal)"
            argv = ["sudo"] + argv
        r = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           text=True)
        out = r.stdout or ""
    try:
        paths.LOGS.mkdir(parents=True, exist_ok=True)
        with (paths.LOGS / "setup.log").open("a", encoding="utf-8") as f:
            f.write(f"\n{time.strftime('%Y-%m-%d %H:%M:%S')} {cmd}\n{out}\n"
                    f"exit {r.returncode}\n")
    except OSError:
        pass
    if r.returncode == 0:
        return ""
    if r.returncode in (126, 127) and admin:
        return "The password window was closed, so nothing was changed."
    last = [x for x in out.strip().splitlines() if x.strip()][-1:]
    return (f"The command stopped with an error{note}"
            + (f":\n{last[0]}" if last else "."))


def blank_answers() -> dict:
    a = profile.answers("")
    a.update(terms=[], metrics=[deepcopy(profile.INTERVIEW_ODDS)])
    return a


# ----------------------------------------------------------------- window ----
class Wizard:
    PAGES = (Welcome, Installs, Search, Rubric, Resume, Bridges, Discord, Config, Finish)

    def __init__(self, root, bot_on=False):
        self.root, self.code = root, CANCELLED
        self.bot_on = bot_on                # opened by the bot's !edit
        self.editing = setup.PROFILE.exists()       # not the first setup
        self.config = setup.read_config()
        self.icon = None                    # until the Finish page asks
        self.q = queue.Queue()
        self.a = blank_answers()
        if not setup.PROFILE.exists():
            self.a["cap"] = setup.recommended_jobs() or ""
        self.warning, start = "", 0
        self.advanced = setup.RESUME_TEMPLATE.exists() and \
            setup._env().get("AUTOMATCH_BOT") != "off"
        self.judge = setup.judge_model() if setup.PROFILE.exists() else ""
        self.waas, self.review = setup.source_on("waas"), setup.source_on("review")
        self.discord, self.checks, self.have = {}, None, None
        self.downloading, self.saved = False, set()
        self.slow_ok = setup.PROFILE.exists()   # no graphics card, and going on anyway
        if setup.PROFILE.exists():
            try:
                self.a = profile.answers(setup.PROFILE.read_text(encoding="utf-8"))
                self.saved = setup.saved_texts(self.a)
            except (OSError, ValueError) as e:
                self.warning = (f"Your config/profile.yaml can't be read ({e}), so this "
                                "starts fresh. The old file is kept as "
                                "profile.yaml.bak when you save.")
        try:
            d = json.loads(DRAFT.read_text(encoding="utf-8"))
            self.a, start = {**self.a, **d["answers"]}, int(d["page"])
            self.advanced, self.judge = bool(d["advanced"]), d["judge"]
            self.config.update(d.get("config") or {})
            self.warning = "Picked up where you left off."
        except (OSError, ValueError, KeyError, TypeError):
            pass
        # chosen here, not on the Setup page: that one can be skipped
        self.judge = self.judge or JUDGE_TIERS[setup._recommended_tier()][0]
        self.look()
        self.pages = [P(self) for P in self.PAGES]
        self.views, self.at, self.asking, self.front = {}, 0, None, None
        self.seen = set()                   # the pages you have been on
        self.go(min(start, len(self.pages) - 1))
        if self.warning:
            self.say(self.warning)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.report_callback_exception = self.broke
        # what "No, don't save" goes back to
        self.before = DRAFT.read_bytes() if DRAFT.exists() else None
        self.kept = self.snapshot()
        self.pump()

    def look(self):
        r = self.root
        r.title("Automatch Setup")
        r.configure(bg=BG)
        w, h = min(1180, r.winfo_screenwidth() - 60), min(780, r.winfo_screenheight() - 110)
        r.geometry(f"{w}x{h}")
        r.minsize(960, 560)
        r.bind_class("TLabel", "<Configure>", self.wrap)
        s = ttk.Style(r)
        s.theme_use("clam")
        # the parts tk draws itself: menus, dropdown lists, the file picker
        for what, color in (("background", BOX), ("foreground", INK),
                            ("selectBackground", MAIN),
                            ("selectForeground", "#ffffff"),
                            ("activeBackground", MAIN),
                            ("activeForeground", "#ffffff"),
                            ("highlightBackground", LINE)):
            for kind in ("Menu", "Listbox", "Canvas"):
                if kind != "Canvas" or what.endswith("ackground"):
                    r.option_add(f"*{kind}.{what}", color)
        s.configure(".", troughcolor=SIDE, selectbackground=MAIN,
                    selectforeground="#ffffff", insertcolor=INK,
                    fieldbackground=BOX, arrowcolor=INK, indicatorbackground=BOX,
                    indicatorforeground=BLUE, upperbordercolor=LINE,
                    lowerbordercolor=LINE)
        s.configure(".", background=BG, foreground=INK, bordercolor=LINE,
                    lightcolor=LINE, darkcolor=LINE, focuscolor=BLUE)
        s.configure("Soft.TLabel", foreground=SOFT)
        s.configure("Good.TLabel", foreground=GREEN)
        s.configure("Bad.TLabel", foreground=RED)
        s.configure("Link.TLabel", foreground=BLUE)
        base = font.nametofont("TkDefaultFont")
        family, size = base.actual("family"), abs(base.actual("size")) or 10
        s.configure("Bold.TLabel", font=(family, size, "bold"))
        s.configure("Title.TLabel", font=(family, size + 8, "bold"))
        s.configure("Side.TFrame", background=SIDE)
        s.configure("Foot.TFrame", background=SIDE)
        s.configure("FootBad.TLabel", background=SIDE, foreground=RED)
        s.configure("FootSoft.TLabel", background=SIDE, foreground=SOFT)
        for name, color, weight in (("Now", BLUE, "bold"), ("Past", INK, "normal"),
                                    ("Next", SOFT, "normal")):
            s.configure(f"{name}.TLabel", background=SIDE, foreground=color,
                        font=(family, size, weight))
        s.configure("TButton", background=BUTTON, padding=(12, 6), relief="flat")
        s.map("TButton", background=[("disabled", SIDE), ("active", HOVER)],
              foreground=[("disabled", FADED)])
        s.configure("Small.TButton", padding=(6, 1))
        s.configure("Main.TButton", background=MAIN, foreground="#ffffff")
        s.map("Main.TButton", background=[("disabled", "#2a3a5f"), ("active", "#4274e8")],
              foreground=[("disabled", FADED)])
        s.configure("TMenubutton", background=BUTTON, padding=(12, 6), relief="flat")
        s.map("TMenubutton", background=[("disabled", SIDE), ("active", HOVER)],
              foreground=[("disabled", FADED)])
        s.configure("TEntry", padding=5)
        s.map("TEntry", fieldbackground=[("disabled", BG)],
              foreground=[("disabled", SOFT)], bordercolor=[("focus", BLUE)],
              lightcolor=[("focus", BLUE)])
        s.configure("TCombobox", padding=4, background=BUTTON)
        s.map("TCombobox", fieldbackground=[("readonly", BOX)],
              foreground=[("readonly", INK)], background=[("active", HOVER)],
              selectbackground=[("readonly", BOX)], selectforeground=[("readonly", INK)])
        s.configure("TNotebook", background=BG)
        s.configure("TNotebook.Tab", background=SIDE, foreground=SOFT, padding=(12, 6),
                    lightcolor=LINE, bordercolor=LINE)
        s.map("TNotebook.Tab", background=[("selected", BUTTON)],
              foreground=[("selected", INK)], lightcolor=[("selected", LINE)])
        s.configure("TScrollbar", background=BUTTON)
        s.map("TScrollbar", background=[("disabled", SIDE), ("active", HOVER)],
              arrowcolor=[("disabled", SIDE)])
        s.configure("Horizontal.TProgressbar", background=MAIN)
        # this theme marks a ticked box with an x; use the filled dot instead
        s.layout("TCheckbutton", s.layout("TRadiobutton"))
        for w_ in ("TRadiobutton", "TCheckbutton"):
            s.configure(w_, indicatorbackground=BOX, indicatorforeground=BLUE,
                        upperbordercolor=FADED, lowerbordercolor=FADED)
            s.map(w_, background=[("active", BG)],
                  indicatorbackground=[("active", HOVER)])

        foot = ttk.Frame(r, style="Foot.TFrame", padding=(20, 12))
        foot.pack(side="bottom", fill="x")
        self.problem = ttk.Label(foot, style="FootBad.TLabel", justify="left")
        foot.bind("<Configure>", lambda e: self.problem.configure(
            wraplength=e.width - 40))
        foot = self.buttons = ttk.Frame(foot, style="Foot.TFrame")
        foot.pack(side="bottom", fill="x")
        self.next = ttk.Button(foot, text="Next", style="Main.TButton",
                               command=self.forward)
        self.next.pack(side="right")
        self.later_btn = ttk.Button(foot, text="Save and close",
                                    command=lambda: self.finish(False))
        self.back_btn = ttk.Button(foot, text="Back",
                                   command=lambda: self.move(-1))
        self.back_btn.pack(side="right", padx=8)
        side = ttk.Frame(r, style="Side.TFrame", padding=(20, 24), width=190)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        self.steps = ttk.Frame(side, style="Side.TFrame")
        self.steps.pack(anchor="w", fill="x")
        self.note = ttk.Label(side, style="FootSoft.TLabel", wraplength=150)
        self.note.pack(side="bottom", anchor="w")
        self.main = ttk.Frame(r)
        self.main.pack(side="left", fill="both", expand=True)
        # a closed dropdown under the mouse would change its choice while scrolling
        for turn in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            r.unbind_class("TCombobox", turn)
        r.bind_all("<MouseWheel>", lambda e: self.wheel(e, -1 if e.delta > 0 else 1))
        r.bind_all("<Button-4>", lambda e: self.wheel(e, -1))
        r.bind_all("<Button-5>", lambda e: self.wheel(e, 1))

    def wheel(self, e, way):
        # a full text box scrolls itself; everything else scrolls the page
        if isinstance(e.widget, tk.Text) and e.widget.yview() != (0.0, 1.0):
            return
        # so does an open dropdown, also at its first and last line
        if ".popdown" in str(e.widget) or isinstance(e.widget, tk.Menu):
            return
        view = self.views.get(self.at)
        if view and str(e.widget).startswith(str(view)):
            view.wheel(way * 3)

    # --- background work: threads never touch the window, they queue a call
    def later(self, fn):
        self.q.put(fn)

    def work(self, fn, done):
        def go():
            try:
                result, err = fn(), None
            except Exception as e:
                result, err = None, e
            self.later(lambda: done(result, err))
        threading.Thread(target=go, daemon=True).start()

    def pump(self):
        try:
            while True:
                fn = self.q.get_nowait()
                try:
                    fn()
                except Exception:
                    self.broke(*sys.exc_info())
        except queue.Empty:
            pass
        self.watch_dropdowns()
        self.asked()
        self.timer = self.root.after(80, self.pump)

    def wrap(self, event):
        """A text just got its place: see that it fits."""
        view = event.widget
        while view is not None and not isinstance(view, Scroll):
            view = view.master
        if view is not None:
            view.wrap(event.widget)

    def asked(self):
        """The bot's !edit: come to the front, on the page it names."""
        if not self.bot_on or not ASKED.exists():
            return
        try:
            word = ASKED.read_text(encoding="utf-8")
            ASKED.unlink()
        except OSError:
            return
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        page = {"metric": Rubric, "metrics": Rubric, "search": Search,
                "resume": Resume, "discord": Discord, "config": Config}.get(word)
        if page and not self.asking and self.pages[self.PAGES.index(page)].wanted():
            same = self.snapshot() == self.kept
            self.jump(self.PAGES.index(page))
            if same:                        # moving there is no change of yours
                self.kept = self.snapshot()

    def watch_dropdowns(self):
        """Close an open dropdown when another window comes to the front, or it
        would lie on top of that one."""
        tcl = self.root.tk
        held = [str(w) for w in tcl.splitlist(tcl.call("grab", "current"))]
        if not any(w.endswith(".popdown") or tcl.call("winfo", "class", w) == "Menu"
                   for w in held):
            self.front = None                   # no dropdown is open
            return
        now = keyboard_window() if tcl.call("tk", "windowingsystem") == "x11" \
            else str(tcl.call("focus", "-displayof", ".")) != ""
        if self.front is None:
            self.front = now
        elif now != self.front:
            self.shut_dropdowns()

    def shut_dropdowns(self):
        tcl, todo = self.root.tk, [self.root]
        while todo:
            w = todo.pop()
            todo += w.winfo_children()
            if isinstance(w, tk.Menu) and w.winfo_ismapped():
                tcl.call("tk::MenuUnpost", w)
            elif isinstance(w, ttk.Combobox):
                tcl.call("ttk::combobox::Unpost", w)

    def end(self):
        self.root.after_cancel(self.timer)
        self.root.destroy()

    # --- moving around
    def draw_steps(self):
        for x in self.steps.winfo_children():
            x.destroy()
        for i, p in enumerate(self.pages):
            if p.wanted():
                kind = "Now" if i == self.at else "Past" if i in self.seen else "Next"
                w = ttk.Label(self.steps, text=p.short, style=f"{kind}.TLabel")
                w.pack(fill="x", pady=5)
                if i != self.at:
                    w.configure(cursor="hand2")
                    w.bind("<Button-1>", lambda e, i=i: self.jump(i))
                    w.bind("<Enter>", lambda e: e.widget.configure(foreground=BLUE))
                    w.bind("<Leave>", lambda e: e.widget.configure(foreground=""))

    def view(self, i):
        """The page's widgets, made the first time they are needed."""
        page = self.pages[i]
        if i not in self.views:
            view = self.views[i] = Scroll(self.main)
            view.title = ttk.Label(view.inner, text=page.title, style="Title.TLabel",
                                   wraplength=760)
            view.title.pack(anchor="w")
            if page.intro:
                view.intro = label(view.inner, page.intro)
                view.intro.pack(anchor="w", pady=(6, 8 if page.points else 18))
            if page.points:
                bullets(view.inner, page.points).pack(anchor="w", pady=(0, 18))
            elif not page.intro:
                ttk.Frame(view.inner, height=14).pack()
            body = ttk.Frame(view.inner)
            body.pack(fill="both", expand=True)
            try:
                page.build(body)
            except Exception:               # half a page is no page
                self.views.pop(i).destroy()
                raise
        return self.views[i]

    def go(self, i):
        self.shut_dropdowns()
        view = self.view(i)                 # if that fails you stay where you are
        if self.at in self.views:
            self.views[self.at].pack_forget()
        self.at = i
        self.seen.add(i)
        view.pack(fill="both", expand=True)
        self.next.configure(state="normal")
        self.say("")
        self.pages[i].shown()
        last = i == len(self.pages) - 1
        self.next.configure(text="Next" if not last else "Save" if self.bot_on else
                            "Save and start the bot" if self.advanced else
                            "Save and run now")
        self.later_btn.pack(side="right", padx=(0, 8), before=self.back_btn) \
            if (not self.bot_on if last else self.editing) else \
            self.later_btn.pack_forget()
        self.back_btn.configure(state="normal" if i else "disabled")
        self.draw_steps()

    def rebuild(self, *kinds):
        """Forget these pages' widgets, so they are drawn from the answers."""
        for i, p in enumerate(self.pages):
            if isinstance(p, kinds) and i in self.views and i != self.at:
                self.views.pop(i).destroy()

    def say(self, text, style="FootSoft.TLabel"):
        """A line right above the buttons. "" takes it away."""
        self.problem.configure(text=text, style=style)
        if text:
            self.problem.pack(side="top", anchor="e", pady=(0, 10), before=self.buttons)
        else:
            self.problem.pack_forget()

    def stop(self, why):
        """In red: why you can't go on."""
        self.say(why, "FootBad.TLabel")

    def broke(self, kind, e, trace):
        """An error nobody expected is said too, or a button just seems dead."""
        full = "".join(traceback.format_exception(kind, e, trace))
        print(full, file=sys.stderr)
        try:
            paths.LOGS.mkdir(parents=True, exist_ok=True)
            with (paths.LOGS / "setup.log").open("a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {full}\n")
        except OSError:
            pass
        try:
            self.stop(f"That didn't work: {e or kind.__name__}. Close this window and "
                      "open it again. If it keeps happening, the details are in "
                      f"{paths.LOGS / 'setup.log'}.")
        except tk.TclError:
            pass                            # the window is already closed

    def move(self, way):
        i = self.at + way
        while not self.pages[i].wanted():
            i += way
        self.jump(i)

    def jump(self, i):
        """To any page: an unfinished one is kept as it is, and saving checks them
        all. Only what hold() names has to be right first."""
        bad = self.pages[self.at].hold()
        if bad:
            return self.stop(bad)
        self.pages[self.at].keep()
        self.go(i)
        self.save_draft()

    def forward(self):
        bad = self.pages[self.at].leave()
        if bad:
            return self.stop(bad)
        if self.at == len(self.pages) - 1:
            return self.finish(True)
        self.move(1)

    def save_draft(self):
        try:
            tmp = DRAFT.with_suffix(".tmp")
            tmp.write_text(json.dumps({
                "answers": self.a, "page": self.at, "advanced": self.advanced,
                "judge": self.judge, "config": self.config}), encoding="utf-8")
            os.replace(tmp, DRAFT)
        except OSError:
            pass

    # --- the end
    def unready(self) -> list:
        """What the install page still says is missing."""
        if self.checks is None:
            return []
        out = [f"{c['label']}: {c['say']}" for c in self.checks if not c["ok"]]
        gone = [m for m in ("nomic-embed-text", self.judge)
                if not setup._model_present(m, self.have or [])]
        if self.downloading:
            out.append("the Ollama model is still downloading")
        elif gone and self.have is not None:
            out.append(f"the Ollama model ({', '.join(gone)}) isn't downloaded")
        return out

    def unfinished(self) -> list:
        """(page number, what is wrong) for every page that still needs something,
        also the ones that were skipped."""
        out = []
        for i, p in enumerate(self.pages[:-1]):
            if not p.wanted():
                continue
            if isinstance(p, (Search, Rubric, Bridges, Resume)):
                self.view(i)
            bad = p.leave() if i in self.views else ""
            if isinstance(p, Discord) and i not in self.views and not self.discord \
                    and not setup._env().get("DISCORD_BOT_TOKEN"):
                bad = "Set up the bot."
            if bad:
                out.append((i, bad))
        return out

    def finish(self, run):
        for i, bad in self.unfinished():
            self.go(i)
            return self.stop(bad)
        why = self.pages[-1].wait(run) if len(self.pages) - 1 in self.views else ""
        if why:
            return self.stop(why)
        if self.downloading and not messagebox.askyesno(
                "Automatch", "The Ollama model is still downloading. Closing now stops it; "
                "it goes on from there next time. Save and close anyway?"):
            return
        login = setup.login()
        try:
            self.write()
        except (OSError, ValueError) as e:
            return self.stop(f"Couldn't save: {e}")
        if self.bot_on and setup.login() != login:
            messagebox.showinfo("Automatch", "Saved. Your Discord login changed, so "
                                "stop Automatch and start it again.")
        self.code = (NOT_READY if self.unready() else
                     LATER if self.bot_on or not run else
                     BOT if self.advanced else RUN)
        self.end()

    def write(self):
        fixes = self.pages[-1].fixes() if len(self.pages) - 1 in self.views else {}
        text = profile.render(setup.use_fixes(self.a, fixes))
        if setup.PROFILE.exists() and \
                setup.PROFILE.read_text(encoding="utf-8", errors="ignore") != text:
            shutil.copy(setup.PROFILE, setup.PROFILE.with_name("profile.yaml.bak"))
        profile.save(setup.PROFILE, text)
        if self.judge and self.judge != setup.judge_model():
            setup._set_judge(self.judge)
        if self.waas != setup.source_on("waas"):
            setup.set_source("waas", self.waas)
        setup.write_config(self.config)
        if self.advanced and self.review != setup.source_on("review"):
            setup.set_source("review", self.review)
        if self.advanced and self.discord:
            setup._write_env(self.discord)
            other = setup.other_install()
            if not other or messagebox.askyesno(
                    "Automatch", "The `automatch` command already starts another copy "
                    f"of Automatch, in\n{other}\n\nMake it start this one instead?",
                    default="no"):
                setup._install_cli()
        setup.set_bot(self.advanced)
        DRAFT.unlink(missing_ok=True)
        bad = self.icon is not None and desktop_icon.put(self.icon, lambda folder: messagebox.askyesno(
            "Automatch", "The Automatch icon on your desktop already starts another copy, "
                         f"in\n{folder}\n\nMake it start this one instead?", default="no"))
        if bad:
            messagebox.showinfo("Automatch", "Your answers are saved, but the desktop icon "
                                             f"couldn't be made: {bad}.")

    def snapshot(self) -> str:
        return json.dumps([self.a, self.at, self.advanced, self.judge, self.config])

    def close(self):
        if self.asking:
            return self.asking.lift()
        answers = deepcopy(self.a)
        for i, p in enumerate(self.pages):
            if i in self.views:
                p.keep()
        save = self.snapshot() != self.kept and self.ask_save()
        if save is None:                        # back to the setup
            self.a.clear()
            self.a.update(answers)
            return
        if save:
            self.save_draft()
        elif self.before is None:
            DRAFT.unlink(missing_ok=True)
        else:
            DRAFT.write_bytes(self.before)
        self.end()

    def ask_save(self):
        """True, False, or None when the question itself is closed."""
        box = self.asking = tk.Toplevel(self.root, bg=BG, highlightthickness=2,
                                        highlightbackground=DIVIDER,
                                        highlightcolor=DIVIDER)
        box.withdraw()
        box.title("Close setup?")
        box.resizable(False, False)
        box.transient(self.root)
        said = []

        def answer(value):
            said.append(value)
            box.destroy()
        f = ttk.Frame(box, padding=(28, 22))
        f.pack()
        label(f, "Would You Like to Save Your Work?", bold=True).pack(anchor="w")
        label(f, "Yes: setup goes on from here next time.\n"
              "No: what you typed this time is not kept."
              + ("\nThe Ollama model is still downloading. It goes on from there next time."
                 if self.downloading else ""), soft=True).pack(anchor="w", pady=(8, 18))
        row = ttk.Frame(f)
        row.pack(anchor="e")
        box.yes = ttk.Button(row, text="Yes", style="Main.TButton",
                             command=lambda: answer(True))
        box.yes.pack(side="left", padx=(0, 8))
        box.no = ttk.Button(row, text="No", command=lambda: answer(False))
        box.no.pack(side="left")
        box.protocol("WM_DELETE_WINDOW", box.destroy)
        box.bind("<Escape>", lambda e: box.destroy())
        for b in (box.yes, box.no):
            b.bind("<Return>", lambda e: e.widget.invoke())
        box.update_idletasks()
        r = self.root
        box.geometry(f"+{r.winfo_rootx() + (r.winfo_width() - box.winfo_reqwidth()) // 2}"
                     f"+{r.winfo_rooty() + (r.winfo_height() - box.winfo_reqheight()) // 3}")
        box.deiconify()
        box.wait_visibility()
        box.grab_set()
        box.yes.focus_set()
        r.wait_window(box)
        self.asking = None
        return said[0] if said else None


def main() -> int:
    why = "python3-tk is not installed" if tk is None else ""
    if not why:
        try:
            if os.name == "nt":            # sharp text on high-resolution screens
                import ctypes
                ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
        try:
            root = tk.Tk()
        except tk.TclError as e:
            why = str(e)
    bot_on = "--bot-on" in sys.argv
    if why and bot_on:
        return CANCELLED                    # the bot says what to do instead
    if why:
        print(f"(no setup window: {why}; asking here instead)\n")
        return subprocess.run([sys.executable, str(setup.HERE / "setup.py")]).returncode
    (setup.HERE / "output").mkdir(exist_ok=True)
    if not setup.ENV.exists():             # compose looks for one
        setup.ENV.write_text("", encoding="utf-8")
    w = Wizard(root, bot_on)
    root.mainloop()
    if not bot_on and w.code in (NOT_READY, LATER):
        print(f"saved. to run automatch:  {setup.PY} start.py")
    return w.code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(CANCELLED)
