"""geo.py: miles from your home to the city a posting names.

A job farther than `radius_miles` is discarded (too_far), and the distance nudge
(config.yaml score.distance_adjust) moves closer ones up. Home is `home:` in profile.yaml, found by its
ZIP code on this computer (zips.py) and never sent anywhere; the center of a
posting's city comes from OpenStreetMap, free and with no key or account.

City centers are kept in output/geo.json, so re-ranking makes no network calls.
With no `home:` set nothing is looked up, discarded or nudged. US addresses
only for now.
"""
from __future__ import annotations

import json
import math
import time

import requests

from . import paths, workplace, zips

CACHE = paths.OUTPUT_DIR / "geo.json"
NOMINATIM = "https://nominatim.openstreetmap.org/search"   # city centers only
_UA = {"User-Agent": "automatch/2.0 (personal job search)"}
# "Ohio, United States" names a state, not a city: its center would be a false
# number, so a posting located like that gets no distance at all
_NOT_CITIES = {
    "united states", "usa", "us", "united states of america",
    "alabama", "alaska", "arizona", "arkansas", "california", "colorado",
    "connecticut", "delaware", "district of columbia", "florida", "georgia",
    "hawaii", "idaho", "illinois", "indiana", "iowa", "kansas", "kentucky",
    "louisiana", "maine", "maryland", "massachusetts", "michigan",
    "minnesota", "mississippi", "missouri", "montana", "nebraska", "nevada",
    "new hampshire", "new jersey", "new mexico", "new york",
    "north carolina", "north dakota", "ohio", "oklahoma", "oregon",
    "pennsylvania", "rhode island", "south carolina", "south dakota",
    "tennessee", "texas", "utah", "vermont", "virginia", "washington",
    "west virginia", "wisconsin", "wyoming"}


def miles(a, b) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = (math.sin((la2 - la1) / 2) ** 2
         + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2)
    return 3958.8 * 2 * math.asin(math.sqrt(h))


def too_far(away, most) -> bool:
    """Farther than you would go? Never for a distance nobody knows."""
    return away is not None and bool(most) and away > float(most)


def _load() -> dict:
    try:
        return json.loads(CACHE.read_text())
    except (OSError, ValueError):
        return {}


def _save(c: dict) -> None:
    paths.write_atomic(CACHE, json.dumps(c))


def city_center(city: str, cache: dict):
    """(lat, lon) of a city from OpenStreetMap, cached."""
    known = cache.setdefault("city", {})
    if city in known:
        return tuple(known[city]) if known[city] else None
    try:
        r = requests.get(NOMINATIM, params={"q": city, "format": "json",
                                            "limit": 1, "countrycodes": "us"},
                         headers=_UA, timeout=20).json()
        hit = (float(r[0]["lat"]), float(r[0]["lon"])) if r else None
    except (requests.RequestException, ValueError, KeyError, IndexError):
        return None
    time.sleep(1)                    # their usage policy: one request a second
    known[city] = list(hit) if hit else None
    return hit


class Locator:
    """One per rank: loads the cache once, saves it once (close()). With no
    home address it does nothing at all: no lookups, no warnings."""

    def __init__(self, home: str):
        home = str(home or "").strip()
        self.cache = _load() if home else {}
        self.dirty = bool(home)
        self.home = zips.find(home) if home else None
        if home and self.home is None:
            print("  ! no US ZIP code found in your address, so distances are "
                  "unknown this run (home: in profile.yaml, like 1 Main St, "
                  "Philadelphia, PA 19103)", flush=True)

    def city_miles(self, job: dict):
        """Miles from home to the center of the posting's city. None when it
        can't say: no home set, a fully remote job, or a location naming no city.
        Only the city, because an address in a posting is often the head
        office."""
        if self.home is None or workplace.of(job) == workplace.REMOTE:
            return None
        parts = [x.strip() for x in str(job.get("location") or "").split(",")]
        if len(parts) < 2 or not parts[0] or "remote" in parts[0].lower() \
                or parts[0].lower() in _NOT_CITIES:
            return None
        center = city_center(f"{parts[0]}, {parts[1]}", self.cache)
        return round(miles(self.home, center), 1) if center else None

    def close(self) -> None:
        if self.dirty:
            _save(self.cache)
