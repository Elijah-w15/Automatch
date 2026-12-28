"""All file locations in one place. config/ and output/ are the two volume
mounts when containerized; code never writes anywhere else."""
import json
import os
from pathlib import Path


def read_jsonl(path: Path):
    """Rows of a .jsonl file, skipping torn/partial lines."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            yield json.loads(line)
        except json.JSONDecodeError:
            continue


def write_atomic(path: Path, text: str) -> None:
    """Write text via a tmp file + fsync + atomic replace, so a crash, kill, or
    full disk mid-write can never leave a truncated/corrupt file that breaks the
    next run (e.g. seen.json, whose loss hard-fails every future scrape)."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


def load_seen(tag: str = "") -> set:
    """Urls already scraped. A crash mid-write can leave seen.json corrupt; start
    from empty rather than aborting the scrape (worst case a few known urls get
    re-scraped and dedupe collapses them)."""
    if SEEN.exists():
        try:
            return set(json.loads(SEEN.read_text(encoding="utf-8")))
        except (ValueError, OSError):
            print(f"{tag or ' '} ! seen.json unreadable; starting the seen-list "
                  "fresh", flush=True)
    return set()


def save_seen(seen: set) -> None:
    write_atomic(SEEN, json.dumps(sorted(seen)))


class PipelineLock:
    """One pipeline at a time across PROCESSES (the bot container and a
    manual start.py run share output/): prune rewrites jobs.jsonl and
    scores.jsonl, so a concurrent run's appends would land on a deleted
    file and vanish, with seen.json blocking any re-scrape."""

    def __init__(self):
        self._fd = None

    def try_acquire(self) -> bool:
        import fcntl                       # pipeline always runs on linux
        self._fd = os.open(LOCK, os.O_CREAT | os.O_RDWR, 0o666)
        try:
            fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def wait(self):
        import fcntl
        fcntl.flock(self._fd, fcntl.LOCK_EX)

    def acquire(self):
        if not self.try_acquire():
            print("another automatch run is in progress; waiting for it "
                  "to finish...", flush=True)
            self.wait()

    def release(self):
        if self._fd is not None:
            os.close(self._fd)             # closing the fd drops the lock
            self._fd = None


ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = Path(os.environ.get("AUTOMATCH_CONFIG", ROOT / "config"))
OUTPUT_DIR = Path(os.environ.get("AUTOMATCH_OUTPUT", ROOT / "output"))

CONFIG = CONFIG_DIR / "config.yaml"
PROFILE = CONFIG_DIR / "profile.yaml"
VECTORS = CONFIG_DIR / "vectors.yaml"
RESUME = CONFIG_DIR / "resume.txt"
# OPTIONAL hand-curated resume used ONLY for embedding/match similarity; when
# absent, score.py auto-strips RESUME (name + contact lines) instead.
RESUME_EMBED = CONFIG_DIR / "resume_embed.txt"
RESUME_TEMPLATE = CONFIG_DIR / "resume_template.txt"   # ADVANCED: has <tag>
# ADVANCED: the application-note wording, with <COMPANY> / <ROLE TITLE> /
# <CLEARANCE> markers. Mounted like everything else in config/, so editing
# the note text takes effect on the next build with no rebuild and no restart.
NOTE_TEMPLATE = CONFIG_DIR / "note_template.txt"
RESUME_TEMPLATE_DOCX = CONFIG_DIR / "resume_template.docx"  # original upload
APPROVED = CONFIG_DIR / "approvedskills.txt"   # skills you confirmed having

JOBS = OUTPUT_DIR / "jobs.jsonl"        # raw scraped postings, one per line
SCORES = OUTPUT_DIR / "scores.jsonl"    # scored postings, one per line
SEEN = OUTPUT_DIR / "seen.json"         # urls already scraped (dedupe)
SHOWN = OUTPUT_DIR / "shown.json"       # identities shown in a prior day's top list (cross-day dedupe)
OPEN_SETUP = OUTPUT_DIR / ".open-setup" # `!edit`: asks start.py for the setup window
FIX_LOGINS = OUTPUT_DIR / ".fix-logins"    # the bot asks start.py for a new site login
FIXING = OUTPUT_DIR / ".fixing-logins"     # ...and start.py is on it
LOCK = OUTPUT_DIR / ".lock"             # cross-process pipeline mutex
MATCHES_JSON = OUTPUT_DIR / "matches.json"   # the MAIN lane's list
MATCHES_HTML = OUTPUT_DIR / "matches.html"   # every lane, one page
RESUMES = OUTPUT_DIR / "resumes"        # ADVANCED: tailored resume per job
CHOICES = OUTPUT_DIR / "resume_choices.json"  # per-job keyword decisions
NOTES = OUTPUT_DIR / "notes.json"       # ADVANCED: application note per posting url
JOB_HISTORY = OUTPUT_DIR / "job_history.db"  # each job's first rank, total scraped, date, score (core/history.py)
JOB_HISTORY_OLD = OUTPUT_DIR / "job_history.json"  # the same from earlier versions, moved into it once
LOGS = OUTPUT_DIR / "logs"             # each run's full output with times (core/timing.py run_log)
# permanent: your own grades (core/review.py). Never pruned and never flushed,
# because a graded job is only useful while its full posting text still exists.
REVIEW_DIR = OUTPUT_DIR / "review"
REVIEW_OFFERS = REVIEW_DIR / "offers"          # <date>.json: jobs offered for grading, full text
REVIEW_LABELS = REVIEW_DIR / "labels.jsonl"    # one line per tap
REVIEW_RANKED = REVIEW_DIR / "ranked"          # <date>.json: the whole main ranking + settings that day (core/stats.py)


def lane_matches(name: str) -> Path:
    """A lane's ranked list as data (the main lane's is MATCHES_JSON)."""
    return OUTPUT_DIR / f"matches_{name}.json"


LANE_MATCHES_GLOB = "matches_*.json"    # every lane list, for !flush


OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
