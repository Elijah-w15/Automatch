"""settings.py: read live values out of config/config.yaml.

config/ is a mounted volume, so anything read through here can be changed and
picked up on the next run with NO docker rebuild, and the long-running bot sees
an edit without a restart. The file is parsed once per mtime, so a scoring loop
asking for a value per job costs one stat() and nothing else.

WHAT BELONGS HERE: values that are a property of the user's setup, the kind of
thing someone would reasonably want to change. How many resumes to build, how
long to wait for a click, which models to offer, how long to let a model think.

WHAT DOES NOT: values that are a property of a model or a platform. nomic's
input cap, Discord's 2000-char message limit, the page-chrome detector's
audit-tuned thresholds. Those are not preferences, nobody should tune them, and
putting them in config would just invite someone to break scoring.

Each module keeps its own named accessor and its own default next to the code
that depends on it (tailor.max_tag_chars, bot._top_n, ...), so a default can
never drift away from its use site.
"""
from __future__ import annotations

import re

from . import paths

_cache: tuple = (None, {})


def _parse_without_yaml(text: str) -> dict:
    """For a host that has no pyyaml (the container always does). Enough for
    `section:` / `  key: value` / `  key: [a, b]`; anything longer falls back to
    the caller's default."""
    out, section = {}, None
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line[:1].isspace():
            section = line.split(":", 1)[0].strip()
            out.setdefault(section, {})
            continue
        m = re.match(r"\s+([A-Za-z_][\w]*)\s*:\s*(.*?)\s*(?:#.*)?$", line)
        if m and section:
            val = m.group(2).strip("'\"")
            if re.fullmatch(r"\[[^\[\]{}]*\]", val):
                out[section][m.group(1)] = [x.strip().strip("'\"") for x in
                                            val[1:-1].split(",") if x.strip()]
            elif val and not val.startswith(("[", "{")):
                out[section][m.group(1)] = val
    return out


def config() -> dict:
    """config.yaml as a dict, reparsed only when the file changes on disk."""
    global _cache
    try:
        stamp = paths.CONFIG.stat().st_mtime
    except OSError:
        return {}
    if stamp == _cache[0]:
        return _cache[1]
    try:
        text = paths.CONFIG.read_text(encoding="utf-8")
    except OSError:
        return {}
    try:
        import yaml
        data = yaml.safe_load(text) or {}
    except ImportError:
        data = _parse_without_yaml(text)
    except Exception:               # malformed yaml: fall back to defaults
        data = {}
    if not isinstance(data, dict):
        data = {}
    _cache = (stamp, data)
    return data


def _value(section: str, key: str):
    sec = config().get(section)
    return sec.get(key) if isinstance(sec, dict) else None


def get_int(section: str, key: str, default: int, minimum: int = 1) -> int:
    """A whole number from config, or `default` if it is missing, unparseable,
    or below `minimum`. Never raises: a typo in config must not kill a run."""
    try:
        n = int(_value(section, key))
    except (TypeError, ValueError):
        return default
    return n if n >= minimum else default


def get_bool(section: str, key: str, default: bool) -> bool:
    """A yes/no from config, or `default` when missing or unrecognisable.
    The no-pyyaml fallback parser hands back strings, so both forms count."""
    v = _value(section, key)
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        s = v.strip().lower()
        if s in ("true", "yes", "on", "1"):
            return True
        if s in ("false", "no", "off", "0"):
            return False
    return default


def build_top_n() -> int:
    """How many of the main list's jobs you get resumes for and apply to: `top_n`
    in profile.yaml (asked in setup), else score.build_top_n here. THE one reader
    of both: the bot's walkthrough and the shown-job memory use it, so changing
    the number moves them together."""
    try:
        mine = re.search(r"(?m)^top_n:[ \t]*(\d+)",
                         paths.PROFILE.read_text(encoding="utf-8"))
    except OSError:
        mine = None
    return int(mine.group(1)) if mine and int(mine.group(1)) else \
        get_int("score", "build_top_n", 15)


def get_typed(section: str, key: str, default):
    """A value read as whatever type its default is (bool, whole number, or
    as-is), for a source's own config section."""
    if isinstance(default, bool):
        return get_bool(section, key, default)
    if isinstance(default, int):
        return get_int(section, key, default, minimum=0)
    return (config().get(section) or {}).get(key, default)


def get_list(section: str, key: str, default: list) -> list:
    """A non-empty list of strings from config, else `default`."""
    v = _value(section, key)
    if isinstance(v, (list, tuple)) and v:
        return [str(x) for x in v]
    return default
