# Appendix: every file and what it does

The layout you get after extracting and what each file is for. The start files
do everything for you; this is just a map for the curious.

```
automatch/
├── README.md                      what automatch is and how to start
├── WINDOWS_START_HERE.cmd          Windows: double-click to install + launch
├── LINUX_START_HERE.sh             Linux: run to install + launch
└── project_files/
    ├── start.py                    entry point: first run opens the setup wizard, after that it runs the matcher, or your Discord bot
    ├── setup_window.py             the setup wizard, in a window
    ├── setup.py                    the same wizard in the terminal, for computers that can't show a window
    ├── edit.py                     change settings later (questions, bridge lists, scoring, search, Discord, resume)
    ├── edit_metrics.py             the add / remove / edit / replace questions editor (used by edit.py)
    ├── desktop_icon.py             puts the Automatch icon on your desktop, or takes it away
    ├── icons/                      the picture of that icon
    ├── get_cookies.py              keeps the login of a site that needs one working, in automatch's own browser window
    ├── Dockerfile                  builds the app's container image (base stage, plus an advanced stage)
    ├── docker-compose.yml          defines the automatch and bot services and their volumes
    ├── .dockerignore               keeps secrets and junk out of the image build
    ├── .gitignore                  keeps secrets and personal data out of git
    ├── requirements.txt            Python packages for the image (the bot stage adds discord.py)
    ├── LICENSE                     MIT license
    ├── core/                       the application itself (runs inside the container)
    │   ├── __main__.py             makes `python -m core` run the app
    │   ├── main.py                 command line + loads profile.yaml/config.yaml, runs the pipeline
    │   ├── scrape.py               scrapes job boards (via JobSpy)
    │   ├── pipeline.py             runs every job source once (shared by the terminal and the bot)
    │   ├── score.py                embeds resume + each job for matching (strips markup; skips postings that scraped only a site menu), then Ollama judges each job vs your rubric on a granular 0-100 scale
    │   ├── rank.py                 weighted-average ranking, threshold, writes matches.html / matches.json (one table per list)
    │   ├── history.py              keeps what every job scored, in output/job_history.db
    │   ├── lanes.py                bridge lists: title words route a job to a list with its own searches and questions
    │   ├── geo.py                  miles from your home address to a posting's city (off unless you give one)
    │   ├── workplace.py            on site, hybrid or fully remote, read from what the posting says
    │   ├── zips.py                 finds your address by its ZIP code, on your computer (us_zips.csv.gz)
    │   ├── sources/lever.py        one company's own job board on Lever, for a list that names companies
    │   ├── sources/builtin.py      Built In (US tech and startup jobs)
    │   ├── sources/waas.py         Work at a Startup (needs a login; off by default)
    │   ├── sources/linkedin.py     reads every LinkedIn result page, and only downloads postings not seen before
    │   ├── sources/common.py       small helpers shared by the job sources
    │   ├── bot.py                  the Discord bot and its commands (Full version)
    │   ├── review.py               your own grade on each job (great / ok / bad + why), kept in output/review/
    │   ├── profile.py              reads and writes config/profile.yaml for the wizard and the editors
    │   ├── progress.py             how far along a run is, for `!now`
    │   ├── session_store.py        the saved site logins (config/sessions.env)
    │   ├── sessions.py             asks each of those sites whether the saved login still works
    │   ├── company.py              what a company does and how many people work there, from its own website or page
    │   ├── shown.py                remembers which jobs already reached your list, so a repost isn't shown again
    │   ├── timing.py               the [time] lines in the run log: where a run's time went
    │   ├── degree.py               which majors a posting's degree lines name, read from its own words (without Ollama), and which of them suit what you studied
    │   ├── stats.py                saves each day's whole ranking with every score's parts (output/review/ranked/), and builds the `!stats` report: your grades against what the scorer did, for changing a number by hand
    │   ├── tailor.py               builds the per-job resume by swapping the <tag> with each job's keyword
    │   ├── outreach.py             writes a Work at a Startup job's short "why I want to work here" note from config/note_template.txt; Ollama adds what the company does (Full version)
    │   ├── paths.py                one place that defines every file path, plus the run lock
    │   ├── settings.py             reads live values out of config.yaml, so an edit applies with no rebuild
    │   ├── text.py                 resume text cleanup shared by the app and the terminal tools
    │   ├── models.py               the judge models on offer
    │   └── __init__.py             marks the folder as a Python package
    ├── tests/                      checks on made-up sample data: `sh tests/run.sh`
    ├── config/
    │   ├── config.yaml             system defaults: models, weights, scraper settings (profile.yaml overrides these)
    │   ├── note_template.txt       the wording of the application notes (Full version)
    │   └── profile.example.yaml    sample of YOUR file: job search + scoring metrics
    └── docs/
        ├── manual-setup.md         set things up by hand instead of using the wizard
        ├── tuning.md               get sharper rankings (anchors, weights, threshold, models)
        ├── appendix.md             this file
        ├── images/                 the pictures in the README
        ├── resume.example.docx     sample resume (the John Doe sample)
        ├── resume_tag.example.docx   the same resume with a <tag> in the skills line (Full version)
        └── resume_embed.example.docx   the same resume stripped to dense skills, for matching (optional)
```

## Created when you run it (not shipped, and gitignored)

The wizard and the app write these from your input and results:

```
project_files/
├── config/
│   ├── profile.yaml            YOUR job search + scoring rubric (wizard / edit.py)
│   ├── resume.txt              your resume, scored and matched against jobs
│   ├── resume_template.txt     your <tag> resume (Full version; the bot tailors from it)
│   ├── resume_embed.txt        optional hand-trimmed resume used only for matching (edit.py)
│   └── approvedskills.txt      skills you confirmed in the bot, auto-applied later
├── .env                        your Discord credentials (Full version)
├── .browser/                   automatch's own browser profile, for sites that need a login
└── output/
    ├── jobs.jsonl              raw scraped postings
    ├── scores.jsonl            per-job scores (cosine + each metric + final)
    ├── matches.html            the ranked, clickable results you open
    ├── matches.json            the same results as data (the main list)
    ├── matches_<name>.json     a bridge list as data
    ├── seen.json               which postings were already scraped (dedupe)
    ├── job_history.db          what every job scored and where it ranked on its first day (SQLite)
    ├── resumes/                per-job tailored resumes + note.txt application notes (Full version);
    │                           resumes/x<Name>/ holds a bridge list's one resume
    ├── resume_choices.json     your per-job keyword decisions (Full version)
    ├── review/                 your grades, kept for good (never pruned, never flushed):
    │   ├── offers/<date>.json  the jobs offered for grading that day, with full posting text + scores
    │   └── labels.jsonl        one line per tap (grade, reason, best-of-the-day picks)
    └── notes.json              generated application notes, one per posting (Full version)
```
