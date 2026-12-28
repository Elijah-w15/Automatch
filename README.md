# Automatch

Automatch is open source software that scrapes and grades large amounts of job
descriptions, based on metrics you define. It uses a program called
[Ollama](https://ollama.com), which lets your computer run an AI locally on your GPU/CPU,
so it needs no API key. That keeps your data safe: everything is read and graded on your
own computer, never by an AI company, and you get to choose which companies receive your
resume.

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

<details>
<summary><b>Countries:</b> Automatch is available in 62 countries, due to its dependencies on Indeed and LinkedIn, and that's what they support. <ins>See all 62 countries</ins></summary>

<br>

USA, Canada, UK, Argentina, Australia, Austria, Bahrain, Belgium, Brazil, Chile, China,
Colombia, Costa Rica, Czech Republic, Denmark, Ecuador, Egypt, Finland, France, Germany,
Greece, Hong Kong, Hungary, India, Indonesia, Ireland, Israel, Italy, Japan, Kuwait,
Luxembourg, Malaysia, Mexico, Morocco, Netherlands, New Zealand, Nigeria, Norway, Oman,
Pakistan, Panama, Peru, Philippines, Poland, Portugal, Qatar, Romania, Saudi Arabia,
Singapore, South Africa, South Korea, Spain, Sweden, Switzerland, Taiwan, Thailand,
Turkey, Ukraine, United Arab Emirates, Uruguay, Venezuela, Vietnam

Built In is searched in the USA only.

</details>

**Runs on:** Windows or Linux, best with an NVIDIA graphics card with 8 GB or more.
Ready to try it? Go to [Get started](#get-started).

## The setup

A setup wizard opens in a window, asks its questions one page at a time, and installs only
what you click. This part is the same in both versions.

**Your computer.** It finds your graphics card and picks the Ollama model that fits it:

![The setup page on a new computer: Docker and Ollama each with an Install button, the graphics card it found, and the model that fits it](automatch/project_files/docs/images/setup-computer.png)

**Your questions.** You write what makes a job good for you, and every job is scored on it.
Interview odds is there from the start. The rest can be anything you can describe, like
"Would this job keep my ADHD brain interested?", or something more mission driven, like
"Am I making the world a better place?":

![The setup window: a made-up person's own questions, like "Would this job keep my ADHD brain interested?", with a description for each score from 0 to 1](automatch/project_files/docs/images/setup.png)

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

**The result.** Your best matches, ranked, each with a link to apply and a column for
every question you wrote:

![The job list: 15 ranked jobs with their score, company, place, level, salary, and how each did on interview odds, ADHD friendly and low stress](automatch/project_files/docs/images/job-list.png)

> <sub>Real scores of real postings, for a made-up person. Company names and some details are changed for this example. The score here is the average of the last four columns, with no extra boost from level or any other source. The absolute values of the scores don't matter, but the scores relative to other jobs do: 0.8 interview odds doesn't mean you are 80% likely to receive a call.</sub>

**Run it again** any time: turn on the desktop icon under the Finish tab of the setup, or open the
start file again.

---

## Full version

Everything in Simple, plus a Discord bot that builds your resumes. You make the bot
yourself, for free, and the setup wizard walks you through it on first launch and makes
sure it works before you continue setup.

**The Discord bot.** Start it by turning on the desktop icon under the Finish tab of the
setup, or open a terminal and type `automatch`. It's on for as long as that terminal is open.

Once the bot is on, you can start the program by DMing the bot `!match` on Discord. It will
send you your best jobs, then offer skills each job asks for that aren't on your resume. You
pick one you really have, and it builds a resume for that job. To see all commands, send
`!commands`.

The same example in Discord, redrawn:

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

## Additional features

Setup asks for most of this, and you can change it later.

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

**In both versions:**

- **Your search:** job titles, city and how far you would go; on site, hybrid or fully
  remote; full time, part time or contract; and the lowest pay you'd take.
- **Degree match:** jobs that list your degree move up. Name similar-sounding degrees you
  don't want, and those jobs move down.
- **Prefer startups:** small companies move up, and you can add Work at a Startup to the
  search (it needs a free account).
- **Fresh grad:** only entry level jobs, with internships if you want them.
- **Disqualifying conditions:** a question where yes takes the job off your list, like
  "Will I be working nights?"
- **Words that lower a score:** the opposite of a boost, for things you'd rather avoid.
- **Wild card:** one extra job each run that you would normally miss.
- **No repeats:** a job that was on your list stays hidden for 45 days.
- **Health coverage:** a bridge list can show whether a job offers it.

**Only in Full:**

- **Progress:** send `!now` during a run to see how far along it is.
- **PDF copies:** the bot makes a PDF of every resume it builds.
- **Application notes:** the bot can write a short note for each Work at a Startup job.
- **Review:** grade jobs in Discord, and see how well the scores match your taste.

---

## Get started

**What you need**

- Windows, or Linux with `apt` (Ubuntu and similar). It isn't made for Mac.
- Best with an NVIDIA graphics card with 8 GB or more: with a good one, 100 jobs take
  about 15 minutes. It works without one too, but then 100 jobs can take 2 hours or more.
- Disk space for Docker, Ollama and one Ollama model (5 to 20 GB).
- On Windows, a free Docker account.

**1. Download it.** Click the green **Code** button at the top of this page, then
**Download ZIP**.

**2. Unzip it into a normal folder on your computer,** like your Desktop.

> **Not in OneDrive, Google Drive or Dropbox.** Syncing fights with Docker, the big
> Ollama models and Automatch's own files. Setup hangs, or your results get damaged.

**3. Open the start file for your system,** in the `automatch` folder:

- **Windows:** double-click `WINDOWS_START_HERE.cmd`.
- **Linux:** right-click `LINUX_START_HERE.sh` and pick "Run as a Program", or run
  `sh LINUX_START_HERE.sh` in the folder. It may ask for your password.

It installs Python if it's missing, then opens the setup wizard, which walks you through
the rest. At the end you can optionally add a desktop app that opens the terminal and
launches Automatch for you once it's set up.

**You can close it at any time.** Everything downloaded is saved. Open the start file again
and it goes on where you left off.

<details>
<summary><b>Windows, step by step</b></summary>

<br>

1. Double-click `WINDOWS_START_HERE.cmd`. If Python is missing, it installs it and asks you
   to close the window and open the file again. That isn't a restart: Windows only shows
   new programs to new windows.
2. In the wizard, click Install next to Docker. This also turns on WSL, which usually needs
   one restart of your computer. The wizard tells you when. Then open the start file again.
3. Docker Desktop asks you to sign in the first time it opens. Create a free Docker account,
   or click "Continue with Google". Automatch won't run until Docker is signed in and running.
4. The wizard installs Ollama, downloads its models (several GB), scores your first jobs and
   opens the results. No more restarts from here.

</details>

<details>
<summary><b>Linux, step by step</b></summary>

<br>

1. Open `LINUX_START_HERE.sh`: right-click it and pick "Run as a Program", because a
   double-click may only show it as text. It installs `python3`, `python3-tk` and `curl` if
   they're missing.
2. The wizard installs Docker and adds you to the `docker` group. For that to work, **log out
   of your computer and back in once**. Already in the group? It just keeps going.
3. Open the start file again. It installs Ollama, downloads its models (several GB), scores
   your first jobs and opens the results.

</details>

<details>
<summary><b>Everything it installs</b></summary>

<br>

Automatch installs only what's missing, and the wizard asks before each one.

| | Windows | Linux |
|---|---|---|
| **Python,** runs the launcher and the wizard | 3.12 through winget, skipped if you have 3.10 or newer | `python3` and `python3-tk` through apt |
| **curl,** downloads Ollama | already built in | through apt |
| **Docker,** runs Automatch in a container | Docker Desktop through winget, uses WSL2 | `docker.io` and `docker-compose-v2` through apt |
| **Ollama,** scores the jobs | through winget (`Ollama.Ollama`) | the official script (`ollama.com/install.sh`) |

**Ollama models** (one time): `nomic-embed-text` for match similarity, plus the one scoring
model you pick: `llama3.1:8b` (4.9 GB), `mistral-nemo` (7 GB), `qwen2.5:14b` (9 GB) or
`qwen2.5:32b` (20 GB).

**Inside Docker,** not on your computer directly: the Python libraries `python-jobspy`,
`pandas`, `pyyaml` and `requests`, plus `discord.py` for the bot.

</details>

## Changing things later

- **With the bot:** send it `!edit`, and the setup window opens on your computer with your
  answers in it. `!search`, `!metric`, `!resume`, `!discord` and `!config` open it on that page.
- **Without the bot:** in the `automatch` folder, run
  `python project_files/start.py --setup` (Windows) or
  `python3 project_files/start.py --setup` (Linux). Prefer the terminal? Run `edit.py` from
  the `project_files` folder.

Opened again, the setup has one more page, **Config:** which job sites to search, how much
your resume counts, every boost value, how long a job stays hidden after you saw it, your
stored skills and the application notes.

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

---

I hope this software helps you find the position you were looking for. If it does and you
would like to support the person who made it, feel free to do so at:

[ko-fi.com/myuex](https://ko-fi.com/myuex)

Thanks in advance and good luck with your search!
