# Automatch

Automatch is open source software that scrapes and grades large amounts of job
descriptions, based on metrics you define. It uses a program called
[Ollama](https://ollama.com), which lets your computer run an AI locally on your GPU/CPU,
so it needs no API key. That keeps your data safe: everything is read and graded on your
own computer, never by an AI company, and you get to choose which companies receive your
resume.

**[Get started](#get-started)** on Windows or Linux.

**The result.** Your best matches, ranked, each with a link to apply and a column for
every question you wrote:

![The job list: 15 ranked jobs with their score, company, place, level, salary, and how each did on interview odds, ADHD friendly and low stress](automatch/project_files/docs/images/job-list.png)

> <sub>Real scores of real postings, for a made-up person. Company names and some details are changed for this example. The score here is the average of the last four columns, with no extra boost from level or any other source. The absolute values of the scores don't matter, but the scores relative to other jobs do: 0.8 interview odds doesn't mean you are 80% likely to receive a call.</sub>

**What it does, in order:** scrapes jobs from **LinkedIn**, **Indeed**, **Built In** and
**Work at a Startup** (WAAS), using [JobSpy](https://github.com/speedyapply/JobSpy) for
LinkedIn and Indeed → Ollama scores each one against a rubric you define (your questions,
your 0-to-1 examples) → ranks them → opens the results in your browser, or sends them
through the Discord bot if you choose the Full setup.

- **The browser page** (`output/matches.html`) lists your top jobs and links to each job
  application, with its scores, salary, level and location.
- **The Discord bot** lets you customize a resume for each job. During the evaluation,
  Ollama searches the job description for skills they are seeking in a candidate that
  aren't on your resume yet. The bot then asks you in Discord if you have them. You can
  then pick one, and it's added to that job's resume.

This saves you time by giving you the best postings that match your preferences. It does
not automatically apply for you.

## One download, two versions

Both are free and in the same download. The setup asks which one you want, and you can
switch later by opening the setup again.

| | Simple (less setup) | Full (more setup) |
|---|:---:|:---:|
| Your best jobs, ranked | opens in your browser | sent to your Discord |
| Your own questions | ✓ | ✓ |
| Bridge lists, like jobs to pay the bills | ✓ | ✓ |
| A resume for each job, with a skill it asks for | | ✓ |
| Each resume as Word and PDF | | ✓ |
| Discord account | not needed | needed, free |
| Extra setup time | none | about 15 minutes |

---

## Simple version

Everything here is in the Full version too.

**The setup.** You write what makes a job good for you, and every job is scored on it.
Interview odds is there from the start. The rest can be anything you can describe, like
"Would this job keep my ADHD brain interested?", or something more mission driven, like
"Am I making the world a better place?":

![The setup window: a made-up person's own questions, like "Would this job keep my ADHD brain interested?", with a description for each score from 0 to 1](automatch/project_files/docs/images/setup.png)

**Adjusting the scores:**

- **Weight:** you can make some questions count more than others by adjusting the weight.
- **Boosts:** give the job score a bump (you can pick how big in the config), depending on
  if the job:
  - is at your level
  - is within a certain distance
  - asks for your degree specifically
  - is at a startup
  - has keywords you picked
- **Remove from search:** you can also remove jobs that have certain keywords in the job
  title, company name or industry. Use companies, tasks, software, or anything else you
  don't want to see.

**Bridge lists (in both versions):** next to your main list you can have extra ones, each with its
own searches and its own questions. A job to pay the bills while you look, or
another field you would also take. Each can have its own lowest pay, maximum distance
and resume. Add as many as you like, or none.

**Countries:** you pick one of the 62 that Indeed can be searched in. LinkedIn searches
the same country, and Built In is searched in the USA only.

<details>
<summary>See all 62 countries</summary>

USA, Canada, UK, Argentina, Australia, Austria, Bahrain, Belgium, Brazil, Chile, China,
Colombia, Costa Rica, Czech Republic, Denmark, Ecuador, Egypt, Finland, France, Germany,
Greece, Hong Kong, Hungary, India, Indonesia, Ireland, Israel, Italy, Japan, Kuwait,
Luxembourg, Malaysia, Mexico, Morocco, Netherlands, New Zealand, Nigeria, Norway, Oman,
Pakistan, Panama, Peru, Philippines, Poland, Portugal, Qatar, Romania, Saudi Arabia,
Singapore, South Africa, South Korea, Spain, Sweden, Switzerland, Taiwan, Thailand,
Turkey, Ukraine, United Arab Emirates, Uruguay, Venezuela, Vietnam

</details>

---

## Full version

Everything in Simple, plus a Discord bot that builds your resumes. You make the bot
yourself, for free, and the setup walks you through it.

**The Discord bot.** Send it `!match` to start a run. It sends you the list, then offers
skills each job asks for that aren't on your resume. You pick one you really have, and it
builds a resume for that job (the same example, redrawn):

![The bot's messages: the top 15 jobs, then a question about the first one with a button for each skill](automatch/project_files/docs/images/discord-bot.png)

**The one change to your resume:** type `<tag>,` between two
skills in your skills section. The skill you pick goes there, in a new copy for each job:

![A made-up business resume with its skills section enlarged: "Microsoft Excel, <tag>, Google Sheets"](automatch/project_files/docs/images/resume-tag.png)

**The skills you say yes to are kept,** so the bot doesn't ask twice. Add or remove them
any time with `!config` (made-up skills here):

![The Config page: a made-up person's stored skills, each with a Remove button, and a box to add one](automatch/project_files/docs/images/stored-skills.png)

**A bridge list in Discord,** here one for kitchen jobs. It comes after your main list, with one
resume for all of it:

![A bridge list called kitchen: six jobs with pay and health coverage, and the resume to apply with](automatch/project_files/docs/images/bridge-list.png)

---

## Customizable features

Setup asks for most of this, and you can change it later.

**In both versions:**

- **Your metrics:** your own questions, each with its own weight.
- **Your search:** job titles, city and how far you would go, on site, hybrid or fully
  remote, and full time, part time or contract.
- **Your ranking:** lowest pay, your level, and words that move a job up, down or off the
  list.
- **Degree match:** jobs that list your degree move up. Name similar-sounding degrees you
  don't want, and those jobs move down.
- **Prefer startups:** small companies move up, and you can add Work at a Startup to the
  search (it needs a free account).
- **Fresh grad:** only entry level jobs, with internships if you want them.
- **Disqualifying conditions:** a question where yes takes the job off your list, like
  "Will I be working nights?"
- **Wild card:** one extra job each run that you would normally miss.
- **No repeats:** a job that was on your list stays hidden for 45 days.
- **Health coverage:** a bridge list can show whether a job offers it.

**Only in Full:**

- **PDF copies:** the bot makes a PDF of every resume it builds.
- **Application notes:** the bot can write a short note for each Work at a Startup job.
- **Review:** grade jobs in Discord, and see how well the scores match your taste.

---

## Get started

### What you need

- Windows, or Linux with `apt` (Ubuntu and similar). It isn't made for Mac.
- Best with an NVIDIA graphics card with 8 GB or more: with a good one, 100 jobs take
  about 15 minutes. It works without one too, but then 100 jobs can take 2 hours or more.
- Disk space for Docker, Ollama and one Ollama model (5 to 20 GB).
- On Windows, a free Docker account.

### Download and start

Download it first: click the green **Code** button at the top of this page, then
**Download ZIP**. The start files are in its `automatch` folder.

> ### Warning: put automatch on a LOCAL drive first
>
> Do **not** run it from a cloud-synced folder (OneDrive, Google Drive,
> Dropbox). Move the downloaded zip to a normal local folder (your Desktop, or
> `C:\automatch` on Windows, `~/automatch` on Linux), unzip it there, and run
> everything from that folder. Cloud sync fights with Docker, the multi-GB
> Ollama models, and automatch's file locks, and will hang setup or corrupt `output/`.

To start, open the file for your OS. It installs what it needs, then opens the
setup wizard in a window, which walks you through the rest (Docker, Ollama and its
model, your search, your questions) and installs only what you click. It finds your
graphics card and picks the model that fits it:

![The setup page on a new computer: Docker and Ollama each with an Install button, the graphics card it found, and the model that fits it](automatch/project_files/docs/images/setup-computer.png)

- Windows: double-click `WINDOWS_START_HERE.cmd`. It checks for Python and
  installs it (via winget) if missing, then starts the wizard.
- Linux: right-click `LINUX_START_HERE.sh` and pick "Run as a Program" (or run
  `sh LINUX_START_HERE.sh` in the folder). It installs `python3`,
  `python3-tk` and `curl` if they're missing (it asks for your password), then
  starts the wizard.

**Downloaded content is saved: you're safe to close and reopen the start file, and it keeps your progress**

<details>
<summary>Windows, step by step</summary>

1. Double-click `WINDOWS_START_HERE.cmd`. It checks for Python.
   - Already have Python? It goes straight into the setup wizard.
   - If not, it installs Python, then asks you to close the window and open
     `WINDOWS_START_HERE.cmd` again. Reopening drops you straight into the
     wizard. (This is not a reboot: Windows only shows newly installed programs
     to fresh terminals.)
2. Click Install next to Docker. It brings WSL along, which usually needs one
   restart: the wizard tells you when. Restart your computer, then open
   `WINDOWS_START_HERE.cmd` again to go on where you were.
3. The wizard installs Ollama, downloads its models (several GB, no
   reboot), scores your first batch of jobs, and opens the results. From here
   there are no more restarts.

WSL is **not** installed by the start file; on Windows, Docker Desktop pulls it
in during step 2. Whenever a step hands control back, just reopen the start
file; it always continues where it left off.

</details>

<details>
<summary>Linux, step by step</summary>

1. Open `LINUX_START_HERE.sh` (right-click it and pick "Run as a Program", because
   a double-click may only show it as text; or run `sh LINUX_START_HERE.sh`
   in a terminal). It installs `python3` and `curl` if missing, then the wizard
   installs Docker and adds you to the `docker` group. For that to take effect,
   **log out of your computer and back in once** (the Linux version of the
   Windows reboot). Already in the `docker` group? It just keeps going.
2. Open `LINUX_START_HERE.sh` again to finish: it installs Ollama, downloads
   its models (several GB), scores your first batch of jobs, and opens the
   results.

</details>

> ### Docker Desktop (Windows) asks you to sign in
>
> The first time Docker Desktop opens it makes you sign in. Create a free Docker
> account, or just click "Continue with Google." It's free and quick. automatch
> won't run until Docker is signed in and running.

### What gets installed

<details>
<summary>See the full list</summary>

automatch installs only what's missing, and the wizard asks before each one. On
your computer:

- Python 3.12, to run the launcher and wizard. Windows: winget
  (`Python.Python.3.12`). Linux: apt (`python3`, and `python3-tk` for the
  window). Skipped if you already have
  Python 3.10 or newer.
- `curl`, used to download Ollama. Already built in on Windows; Linux installs
  it via apt.
- Docker runs automatch in a container.
  - Windows: Docker Desktop (via winget). It uses WSL2, which may need a
    one-time reboot to turn on.
  - Linux: `docker.io` plus the `docker-compose` plugin (via apt). You're added
    to the `docker` group so Docker works without `sudo`; log out of your
    computer and back in once for that to take effect.
- Ollama, to score the jobs on your machine. Windows: winget (`Ollama.Ollama`).
  Linux: the official script (`ollama.com/install.sh`).

The Ollama models (several GB, one time): `nomic-embed-text` for
match similarity, plus one scoring model you choose: `llama3.1:8b` (~4.9 GB),
`mistral-nemo` (~7 GB), `qwen2.5:14b` (~9 GB), or `qwen2.5:32b` (~20 GB). Only
the one you pick is downloaded.

Inside Docker (bundled in the container image, not installed on your machine
directly): the Python libraries automatch uses, namely `python-jobspy`,
`pandas`, `pyyaml`, `requests`, plus `discord.py` for the optional Discord bot.

</details>

---

## Starting it again

Tick "Put an Automatch icon on my desktop" at the end of the setup. A double-click then
opens a terminal and starts your Discord bot, or a run if you don't use the bot. On
Linux it is in the apps menu too. Untick it to take the icon away.

You can also open the start file again, or type `automatch` in a terminal once the bot
is set up. The bot is on for as long as that terminal is open.

Once the Discord bot is running, message it `!match` to start a run, or `!commands` for
the full command list. `!now` tells you how far along a run is and about how long is left.

## Changing things later

With the Discord bot on, send it `!edit`: the setup window opens on your computer
with your answers in it. `!search`, `!metric`, `!resume`, `!discord` and `!config`
open it on that page.

Without the bot, run this in the `automatch` folder:
`python project_files/start.py --setup` (Windows) or
`python3 project_files/start.py --setup` (Linux). The wizard opens with your
answers already in it: change what you want and save. Prefer the terminal? Run
`edit.py` from the `project_files` folder.

Opened again, the setup has one more page, Config: which job sites to search, how much
your resume counts, every boost value, how long a job stays hidden after you saw it,
your stored skills and the application notes.

## What goes over the internet

- Your job titles, city and country, to the job sites it searches.
- The cities of job postings, to OpenStreetMap, to see how far away they are.
- It opens each employer's own website, to read what the company does.
- In Discord mode, your job list and tailored resumes, to your own Discord chat.

Your resume is only read by Ollama, on your computer, and your address never
leaves it.

## More to read

- [Setting it up by hand](automatch/project_files/docs/manual-setup.md), without the wizard
- [Getting sharper results](automatch/project_files/docs/tuning.md)
- [What every file is for](automatch/project_files/docs/appendix.md)

Already have Python 3.10 or newer? In the `automatch` folder,
`python project_files/start.py` (Windows) or `python3 project_files/start.py` (Linux)
does the same as the start file.

---

MIT licensed
