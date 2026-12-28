"""common.py: the small helpers more than one job source needs."""
from __future__ import annotations

import re

from bs4 import BeautifulSoup

# the browser the logged-in sources present as; defined with the saved logins
# (session_store.py) because get_cookies.py on the host needs it too
from ..session_store import BROWSER_UA  # noqa: F401  (re-exported)


US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas",
    "CA": "California", "CO": "Colorado", "CT": "Connecticut",
    "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida",
    "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois",
    "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky",
    "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
    "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska",
    "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey",
    "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon",
    "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina",
    "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah",
    "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming"}


def us_state(location: str | None) -> str:
    """'Philadelphia, PA' -> 'Pennsylvania'. Also takes the full name
    ('Austin, Texas'). '' when the location names no US state."""
    last = str(location or "").split(",")[-1].strip()
    if last.upper() in US_STATES:
        return US_STATES[last.upper()]
    by_name = {v.lower(): v for v in US_STATES.values()}
    return by_name.get(last.lower(), "")


def html_to_text(html: str | None) -> str:
    """Descriptions arrive as HTML; score.py embeds them as prose."""
    txt = BeautifulSoup(html or "", "html.parser").get_text("\n")
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", txt)).strip()


def positive_number(v) -> float | None:
    """A pay figure as a float; missing, zero or junk placeholders are None."""
    try:
        f = float(v)
        return f if f > 0 else None
    except (TypeError, ValueError):
        return None
