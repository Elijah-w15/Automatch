# Manual setup & details

Everything here is optional; `python3 start.py` and the wizard handle it
all interactively. This page is for people who prefer doing it by hand.

## Prerequisites

- **Python 3.10+** (runs `start.py`/`setup.py` on the host):
  `winget install Python.Python.3.12` (Windows) or
  `sudo apt install python3` (Linux). Then run `python3 start.py`.
  Windows gotcha: a bare "Python was not found" pointing at the Microsoft
  Store means `python3` is hitting the App-execution-alias stub, not a real
  Python; install with the command above, then use `python start.py`.
- **Docker**: Windows: Docker Desktop → https://docs.docker.com/desktop/
  Linux: `sudo apt install docker.io docker-compose-v2`, then
  `sudo usermod -aG docker $USER` and log out/in.
- **Ollama**: https://ollama.com/download. Then:
  `ollama pull nomic-embed-text` and `ollama pull mistral-nemo`

**No GPU?** Still works: Ollama falls back to CPU, just slower. Pull a
small judge model (`ollama pull llama3.2:3b`) and set `judge: llama3.2:3b`
in `config/config.yaml`, and set `max_jobs` in profile.yaml to something small
(like 50) until you know how fast your machine chews through them.

## Manual setup (instead of the wizard)

```bash
cp config/profile.example.yaml config/profile.yaml   # then edit it
# your resume as plain text -> config/resume.txt
mkdir -p output
env UID=$(id -u) GID=$(id -g) \
  docker compose run --rm automatch run -r 5         # small test run
```
(`start.py` and the `automatch` launcher set UID/GID automatically; the
`env` prefix only matters for hand-run compose commands on accounts whose
uid isn't 1000. Plain `export UID GID` doesn't work: bash never defines
GID.)

## Linux + Docker note

Ollama must listen on all interfaces or the container can't reach it
(`Connection refused`). One-time fix (the wizard offers to run this):
```bash
sudo mkdir -p /etc/systemd/system/ollama.service.d
printf '[Service]\nEnvironment="OLLAMA_HOST=0.0.0.0"\n' | sudo tee /etc/systemd/system/ollama.service.d/override.conf
sudo systemctl daemon-reload && sudo systemctl restart ollama
```
(Docker Desktop on Windows/Mac needs no change.)

## No Docker?

Runs as plain Python too:
```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python -m core run -r 5
```
(`AUTOMATCH_CONFIG` / `AUTOMATCH_OUTPUT` env vars relocate the data dirs.)

## Full version details

The Discord bot is a listener: message it `!match` and it scrapes fresh
postings, scores them against your rubric, ranks them, then walks your
top jobs one at a time (15 unless you chose another number). Keyword candidates are generated DURING scoring
(same model call: no extra cost): up to 3 ATS skills each job clearly
wants that aren't on your resume yet. Per job the bot asks
"do you have experience with:" and shows clickable buttons: click the
skill you have, or Skip. You are the honesty check. Confirmed skills are remembered in
`config/approvedskills.txt`: you're never asked about them again, and
they auto-apply when a future job wants them. The picked keyword is
swapped into your resume's `<tag>` and the per-job copy lands in
`output/resumes/J01/resume.docx`, J02 and so on (W1 for the wild card; a real
.docx with your formatting when you uploaded one; named plainly so it
uploads to applications as-is, with a job.txt identifying the posting).

A matching `resume.pdf` is written alongside it (a faithful copy of the
.docx, for the application sites that accept PDF only) and the file also
lands in the chat. Nothing is auto-submitted anywhere. At the end of
setup the bot DMs you "I'm alive" so you know exactly where that
conversation lives.

Bot commands: `!match` (full run + resume questions), `!scrape` (full run,
list only), `!now` (how far along the current run is and about how long is
left), `!build` (resume questions on existing matches), `!lists` (your bridge
lists), `!rate` (grade the jobs you applied to: great / ok / bad, and why),
`!tag` / `!tag <skill>` / `!tag remove <skill>` (view / add / forget approved
skills), `!commands` (help).

Data notes: `exclude` words match whole words only (`int` won't hide
"Maintenance") against title + company + industry; but Indeed rarely
fills the industry field, so company-type excludes work best by company
name. Listed salaries are sparse on LinkedIn; the salary floor only drops
jobs that LIST pay below it. Postings without a date age from the day
they were first scraped.

Needs: your resume with a `<tag>` marker in the skills line (sample:
`docs/resume_tag.example.docx`) and a free Discord bot's keys in
`.env`; the wizard steps through the developer portal one screen at a
time, including the required MESSAGE CONTENT intent and DM settings, and says
which step went wrong. Discord may ask for a code from an authenticator app
(Google Authenticator, free on Android and iPhone) before it lets you make a bot.

![Where <tag> goes: between two skills in the skills section](resume_tag.example.png)

Start it:

```bash
python3 start.py --bot
```

The Simple version never sees any of this: the bot has its own image stage
(`discord.py` is installed only in that stage) behind a compose
profile.

## Bridge lists

A bridge list is a second top list, ranked apart from your main one: a job to
pay the bills while you look, or another field you would also take. The setup
wizard asks if you want one, and `python3 edit.py` adds, changes or removes
them later. You can have as many as you like, named what you like.

In `config/profile.yaml` they sit under `lanes:`. A full example is at the end
of `config/profile.example.yaml`.

- `search_terms`: searched beside your main job titles.
- `tag_words`: a job goes to this list instead of the main one when its TITLE has
  one of the `search_terms` or one of these words. One or many is the same: Line
  Cook also finds Line Cooks. A job goes to one list only.
  - `auto` (what the setup writes): the main word of each job title, like cook from
    Line Cook. Words that say too little (associate, manager, engineer) are left
    out, and so is any word in your main list's job titles.
  - Your own instead: `[cook, chef, kitchen]`. `[]` = the job titles alone.
- `vectors`: this list's own questions. The wizard starts you with two, how
  fast you would be hired and how well it pays. Change them or add your own.
- `labels: [healthcare]`: shows whether the posting offers health coverage
  (yes, no or not listed). It is shown, not scored.
- `salary_min`, `salary_only`, `top_n`, `level`: as in the main list, for this
  list only. Pay can be a year (`30000`) or an hour (`18/hr`).
  `level: any` = level makes no difference here.
- `avoid`: disqualifying conditions. Questions where yes means the job is not
  considered for this list, like `nights: Will I be working nights?`.
- `builder: true`: the Discord bot asks skill questions and builds a resume for
  each job on this list too, in `output/resumes/<Name>01/` and so on. Off unless
  you ask for it.
- `cosine_weight: 0`: don't compare the job with your resume, which makes
  sense when the work has nothing to do with it.
- `tag`: one skill, like `Food Safety`, that goes where your resume says `<tag>`,
  on the one resume for all of this list's jobs. Leave it out for your usual resume.

Each list gets its own table in `matches.html`, its own
`output/matches_<name>.json`, and one copy of your resume in
`output/resumes/x<Name>/`. In Discord, `!lists` posts them any time.

## Sites that need a login

Work at a Startup only shows jobs to people with an account, so it is off
until you turn it on in the setup (Job Search, under "Prefer startups") or run:

```bash
python3 get_cookies.py --setup
```

A browser window opens. Sign in on the site's own page and the window closes
by itself. automatch never sees your password, and never reads your everyday
browser: it uses its own window and its own profile, in `.browser/`.

After that, each run checks the login first and signs in again by itself when
the old one stopped working: in the background, through the account page you signed
in on. With the bot on, your computer does the same when you send `!match` or
`!scrape`. Only when the site wants to see you is a window needed; the bot then has a
button that opens it on your computer. If it can't, a message says which site, what failed
and why, and the run goes on without that site. Details go to
`output/logs/logins.log`. If you use Claude Code, open it in `project_files`,
paste the message and ask it to find the cause.

## Files

```
start.py              THE entry point: wizard on first run, daily driver after.
                      `--setup` opens the wizard again; `--cookies` only
                      checks and repairs the saved site logins
setup.py              interview-style setup wizard: writes profile.yaml,
                      places your resume, checks docker/ollama/models
config/profile.yaml   THE user file: titles, location, level, salary floor,
                      exclusions + YOUR metrics (question + anchors + weight)
config/config.yaml    system internals: weights, model names, scraper plumbing
config/resume.txt     the resume jobs are matched against
config/resume_template.txt  FULL VERSION: resume with <tag> in the skills line
get_cookies.py        keeps the login of a site that needs one working (see
                      "Sites that need a login" above)
config/sessions.env   those logins, one line per site. Gitignored.
.browser/             automatch's own browser profile for them. Gitignored.
docs/resume_tag.example.docx  sample resume showing the format
.env / .env.example   discord keys for the Full version (compose env_file);
                      .env is gitignored; secrets never enter the image
output/jobs.jsonl     raw scraped postings (append-only, deduped by seen.json)
output/scores.jsonl   per-job scores (cosine + each vector + final)
output/job_history.db  every job's first rank, total scraped, date and score (SQLite),
                      kept forever unless you set `history_days` in config.yaml
output/matches.html   the ranked, clickable result (main list, then each bridge list)
output/matches_<name>.json  a bridge list as data; output/resumes/x<Name>/ its one resume
```

## Nonstandard Ollama (remote host / different port)

Set `OLLAMA_HOST` in two places: export it before running `setup.py`
(the wizard's checks and its spell check honor it), and add an
`OLLAMA_HOST=http://your-host:port` line to `.env` so the container
picks it up. The default assumes Ollama on this machine at 11434.
