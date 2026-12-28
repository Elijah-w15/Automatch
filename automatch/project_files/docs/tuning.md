# Better-quality results: tuning guide

Everything here is optional; defaults work. These are the knobs that
sharpen the rankings, roughly in order of impact.

## How to change any of this

The easy way is the editor. Run `python3 edit.py` (or `python edit.py` on
Windows) for a menu:

- scoring metrics: add, remove, edit, or replace them (including each
  metric's weight)
- scoring settings: threshold, wildcard, and the judge model
- job search: titles, location, radius, workplace, job type, age, max jobs, level,
  salary, words that move a job up or down, blocks
- Discord login: token, user id
- bridge lists: add, change or remove an extra list
- resume: your tagged resume, and an optional matching/embedding resume
- config: job sites, boost values, how much the resume counts, stored skills, notes

Edits apply on your next run, and the Discord bot re-reads them automatically
(no restart). You can still hand-edit `config/profile.yaml` and
`config/config.yaml` if you prefer.

In the Discord bot, send `!commands` for the full list:

- `!match`: scrape + score + rank, then the per-job resume builder
- `!scrape`: scrape + score + rank only, posts the top list
- `!build`: resume builder on the jobs already scraped + rated
- `!rate`: grade the jobs you applied to (great / ok / bad, and why) plus a few
  from lower in the ranking; `!rate all` also covers earlier lists
- `!stats`: your grades against what the scorer did, so you can see which
  number to change
- `!now`: how much of the current run is done, and about how long is left
- `!lists`: post your bridge lists again
- `!model` / `!model 1-4`: show or switch the local judge model
- `!tag` / `!tag <skill>` / `!tag remove <skill>`: view, add, or forget an
  approved skill
- `!pause` (or `!stop`): stop the current run; progress is saved and `!scrape`
  resumes it
- `!edit`: opens the setup window on your computer, with your answers in it
  (`!metric`, `!search`, `!resume`, `!discord` and `!config` open it on that page)
- `!commands`: this list

Terminal commands: `python3 start.py` (first-time setup, then one run, or the
Discord bot if you set one up; `--once` = one run without the bot),
`python3 edit.py` (change config), `python3 setup.py` (redo the full setup
wizard), `automatch` (start the Discord bot, Full version).

## Where your settings live

For easy changes, use `edit.py`: it edits the right file for you, so you rarely
need to open these by hand. Two files hold everything:

- `config/profile.yaml` is your file: job search, scoring metrics, threshold,
  and wildcard. `edit.py` writes it for you, and its values override the
  matching defaults in config.yaml.
- `config/config.yaml` is system internals (shipped defaults; profile.yaml wins
  on the overlapping fields). You rarely touch it, but it holds a few advanced
  knobs worth knowing, edited by hand (plain YAML; changes apply next run):
  - `score.cosine_weight`: how hard resume↔description similarity steers the
    ranking (see Weights below).
  - `boosts`: how much every preference moves a job (your level, distance, degree,
    company size, boost words). The easy way to change them is the Config page of
    the setup window (`!config` in Discord). The numbers named below are the ones
    they start with.
  - `score.top_n`: how many jobs land in `matches.html`, when `top_n` is not in
    your profile (setup asks for it there).
  - `score.level_adjust`: how far each level moves a job. `auto` follows the
    `level` in your profile (+0.10 for yours, 0.05 less per level away); write
    your own numbers to replace it (re-rank only).
  - `score.level_filter`: keep ONLY the levels you list.
  - `score.distance_adjust`: how much a job moves for how far away it is. `auto`
    follows "Distance boost" in setup, in parts of the miles you would go: +0.10, +0.05,
    0 and -0.05. Anything farther is discarded, also without the boost. With your own
    rows here nothing is discarded for its distance.
  - `score.size_boost`: how much a job moves up for how few people work there.
    `auto` is +0.10 up to 50 employees and +0.05 up to 200 when you ticked "Prefer
    startups" in setup, else nothing. Bigger companies still show up, without a
    boost. The size comes from the posting or the company's LinkedIn page.
  - `score.startup_boost`: the boost when nobody says how big the company is but
    Ollama thinks it is a startup. `auto` is +0.05 with "Prefer startups", else 0.
  - `score.major_adjust`: how much a job moves for the degree it asks for. `auto`
    follows what you studied when you ticked "Prefer jobs that suit this field"
    (+0.1 for a job that names your field, nothing for one that doesn't), and
    gives -0.1 to a job that only asks for one of the degrees you said to avoid.
  - `score.posting_adjust`: words in a posting that move a job, each with its own
    number. The words you gave in setup count +0.1. Each further word a job has
    counts half as much as the one before: +0.10, +0.15, +0.175, never over +0.20.
    1 to 3 words tell jobs apart best; with dozens, every job gets the same boost.
  - `score.title_adjust`: words in a job's title that move it, each with its own
    number. The words you gave in setup under "Words That Lower a Job's Score" count
    -0.1 on every list; a number written here wins. Only the biggest one counts.
  - `score.history_days`: how many days the record of old scores goes back
    (`output/job_history.db`, see below). 0 keeps it forever. It has no say in
    which jobs show up; that is `score.shown_memory_days`.
  - `models.judge` / `models.embed` / `models.host`: which local models score
    and embed, and where Ollama lives. Change the judge in `edit.py` (scoring
    settings) or with `!model`; the rest rarely change.
  - `scrape.*`: which boards (`sites`), request delay, country, and other
    scraper plumbing.

## Jobs that are skipped before they are graded

A job you don't want is dropped as soon as its posting says so. It takes up no room in
`max_jobs` and no time from Ollama. All of it is on the Job Search page of the setup:

| In `profile.yaml` | What is skipped |
|---|---|
| `workplaces: [local, hybrid, remote]` | the places you leave out |
| `job_types: [full time, part time, contract]` | the types you leave out; a job that doesn't say is kept |
| `skip_senior: true` | for entry, level 1 and level 2: jobs asking for 6 years or more, or with a title like Senior, Lead or Manager. Words in your own job titles don't count |
| `hide_far_levels: true` | jobs more than one level away from yours |
| `entry_only: true` | everything above 2 years (Fresh grad) |

These are about your main list; a bridge list doesn't take them over.

**Remote and hybrid.** Job sites mark a job remote when the word is anywhere in the
posting, "remote sensing" included, so automatch reads what the posting says instead.
Only a fully remote job may be anywhere. A hybrid job has an office to go to, so it has
to be within your maximum job distance like any other. A job that says nothing counts
as on site.

**A shorter distance for a bridge list.** `max_miles` in the list, or the box on the
Bridge Lists page. Blank = the same as your main list.

## Looking up what a job scored

Every job that was ever ranked is kept in `output/job_history.db` with its score
and rank on its first day, long after it left your list. It is a SQLite file, so
any SQLite viewer opens it, or ask it from the `project_files` folder:

```bash
python3 -c "import sqlite3; [print(*r, sep=' | ') for r in sqlite3.connect('output/job_history.db').execute('SELECT date, rank, score, company, title FROM jobs WHERE company LIKE ? ORDER BY date', ['%acme%'])]"
```

## The review: grading jobs, and tuning with your grades

Off unless you tick "Turn on the review" on the Discord page of the setup
(`review.enabled` in `config.yaml`). It puts Great, OK and Bad under each job in
Discord, asks why when a job wasn't great, and at the end which up to 3 you liked
most. It only collects: no grade ever changes a score or a setting by itself.

1. Grade the jobs you get for about two weeks. Fewer than 50 grades say little.
2. Send `!stats`. It shows what you graded against what the scorer did.
3. Look for one clear pattern. Jobs you call Bad because they are too far, but that
   still rank high? Then `distance_adjust` is too weak.
4. Change ONE number, in `config.yaml` or in the setup.
5. Grade another two weeks and compare `!stats` with last time. Better: keep it.
   Not better: put the old number back.

## Disqualifying conditions

A question where yes = the job is not considered, for your main list or a bridge
list. Ollama has to quote the words in the posting that make it a yes, then checks
that quote once more on its own, so "occasional weekends" doesn't count as nights.
The run log lists every job dropped this way with its quote: look there once after
you add a question. One plain fact works best ("Do I need a security clearance?").
Each question is asked about every job, so it makes a run longer.

## 1. Anchors are the whole game

The judge scores each metric by matching the job's inferred day-to-day
against YOUR anchor descriptions. Vague anchors → middle-of-the-road
scores for everything. Two rules:

**Make low scores easy to give.** If nothing "looks like" your 0.0, the
judge never uses it.

```yaml
# BAD: too vague, everything scores 0.6:
0.0: "bad job"
0.6: "decent job"
1.0: "great job"

# GOOD: concrete, distinguishable situations:
0.0: "completely different field, zero overlapping skills"
0.2: "they require a degree or clearance I don't have"
0.4: "a stretch: a few overlapping skills"
0.6: "decent chance, several overlapping skills"
0.8: "strong fit for my experience and skillset"
1.0: "this job was made for me"
```

**Anchor the behavior, not the adjective.** "Pressing one button all
day" beats "boring". The judge reads job duties; give it duties to
match against.

## 2. The judge reasons before scoring

Each job gets a `day_to_day` inference first: what the role actually
involves, with marketing fluff ("dynamic", "fast-paced", "rockstar")
explicitly ignored. The metrics are scored against that reality.
You can read it: hover any job title in `matches.html`, or see it in
the bot's job cards. If a score looks wrong, read the day_to_day first;
it usually explains the judgment, and the fix is usually an anchor.

## 3. Threshold

The threshold is the minimum weighted-average score a job needs to appear
in matches. Setup doesn't ask for it: the list only holds your best matches anyway,
and every job is judged either way, so it saves no time. Start at 0 (see everything, ranked), look at where your real
matches separate from the noise, then set it (0.65–0.7 is typical). Set it
in `edit.py` under scoring settings, or by hand in profile.yaml. Changing it
never re-judges existing scores; the next run re-ranks them (plus scrapes
whatever's new).

## 4. Weights: what they do

Every metric has a `weight` that decides how much it counts toward a job's
final score. The final score is the weighted average of all your metrics plus
the resume-similarity (cosine) signal:

```
score = (cosine_weight * cosine + sum(weight * metric_score)) / total_weight
```

So 1 = normal, 0.5 = counts half as much, 2 = counts double. Every metric starts
at 1. Change it in the setup window (the Weight box under each question), in
`edit.py` under scoring metrics → edit a metric → weight, or by hand in
`config/profile.yaml`. There's also `cosine_weight` in config.yaml for
the resume-similarity signal.

Weight changes apply at rank time: instant, no re-judging. Note: cosine
(resume↔description similarity) spans only ~0.55–0.80 in practice, narrower
than your 0–1 metrics, so raise `cosine_weight` if you want resume-match to
steer harder.

## 5. The resume the embedding sees (and why it matters)

Part of every job's score is cosine similarity: automatch turns your resume
into a vector (an "embedding"), turns each job description into a vector, and
measures how closely they point the same way. The cleaner and more on-topic
your resume text, the better that signal separates real fits from noise, so
embedding quality directly moves your rankings.

Boilerplate hurts it. Names, contact lines, links, and objective statements
("a motivated, detail-oriented professional seeking a dynamic role") say
nothing about the work, so they dilute the vector. automatch auto-strips the
name header and contact lines before embedding, but a hand-trimmed version
does better.

Two resumes do two different jobs, so don't mix them up:

- **Your real resume** (`resume.txt`; in the Full version also
  `resume_template.txt`, the copy carrying the `<tag>` the bot tailors per
  job). The judge reads this to score jobs against your rubric. Keep it
  complete and human-readable.
- **The matching resume** (`resume_embed.txt`, optional) is used ONLY for the
  cosine similarity above. No `<tag>`, no name, no contact, no objective: just
  a dense list of your real skills, tools, duties, and outcomes.

```
# resume.txt / resume_template.txt - your full, human-facing resume:
Jane Doe
jane@email.com | 555-123-4567 | linkedin.com/in/janedoe
Objective: a motivated, detail-oriented professional seeking a dynamic role.
Skills: Microsoft Office, <tag>, Python, SQL, Excel
Experience: Data Analyst, 2021-2024 ...

# resume_embed.txt - skills-dense, no boilerplate, no <tag>:
Python, SQL, Excel, Tableau, pandas, ETL pipelines, data warehousing.
Automated weekly reporting (cut turnaround 40%), A/B testing, dashboard
design, sales and operations analysis, stakeholder presentations.
```

To add or change it, run `edit.py` and choose resume: it shows your
auto-stripped resume (what gets embedded today) so you can compare, then lets
you upload your own. When `resume_embed.txt` is present it's embedded instead
of the auto-strip, and changing it re-scores your jobs.

## 6. Re-scoring rules (what triggers what)

| You change | What happens next run |
|---|---|
| anchors / questions / metric names | full re-judge (automatic) |
| `resume.txt` | full re-judge (automatic) |
| custom matching resume (`resume_embed.txt`) | full re-judge (automatic) |
| judge model | full re-judge (automatic) |
| weights / cosine_weight | re-rank only: no re-judging |
| threshold / level / salary / exclude / terms / workplace / job type | re-rank only: no re-judging |
| boost values, words that move a job up or down | re-rank only: no re-judging |

## 7. Models

No GPU or slow scoring? Switch the judge in `edit.py` under scoring settings,
or send `!model 1-4` in the bot, or hand-edit config.yaml
(`judge: "llama3.2:3b"`, pull it first). Smaller = faster, slightly blunter
judgments; the anchored 0–1 rubric keeps small models usable.

## How much gets scraped

`scrape.results_per_term` in config.yaml is the most each board returns per search
term. Blank means 1000. It doesn't set how many jobs you get: `max_jobs` does.
`max_jobs` in profile.yaml ("Max Jobs Scraped Per Run" in the setup) stops the whole
run after that many new jobs. Blank means no limit. With a number, every search term
gets an even share of it, bridge lists included, and what one search leaves over goes
to the others. More jobs means more judging by Ollama, at roughly 12 seconds each on a
mid-range GPU. To save time:

- `score.skip_title_levels` skips main-list titles that can't reach the list.
- `score.trim_side_list_questions` drops questions side lists never use.
- `skip_senior` skips jobs that ask for much more experience than you have.
- Set or lower `max_jobs` to scrape fewer jobs.

## How levels are decided

Level words and year cutoffs have built-in defaults in `core/score.py`. To change
them, set `score.level_title_words` or `score.level_max_years` in config.yaml. No
rebuild is needed, and the next `rank-only` applies them.

