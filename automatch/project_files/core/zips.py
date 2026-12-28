"""zips.py: where a US address is, from its ZIP code alone.

us_zips.csv.gz is the US Census Bureau's public list of ZIP code areas (2024),
so an address is found on this computer and never sent anywhere. The middle of a
ZIP code is close enough: a posting only names its city.
"""
from __future__ import annotations

import functools
import gzip
import re
from pathlib import Path

TABLE = Path(__file__).with_name("us_zips.csv.gz")


@functools.lru_cache(maxsize=1)
def _table() -> dict:
    with gzip.open(TABLE, "rt", encoding="ascii") as f:
        return {z: (float(lat), float(lon))
                for z, lat, lon in (line.split(",") for line in f)}


def code(address: str) -> str:
    """'19103' from '1 Main St, Philadelphia, PA 19103-1234' or '19103'; '' when
    there is none. A house number at the start is not one."""
    s = str(address or "").strip()
    if re.fullmatch(r"\d{5}(-\d{4})?", s):
        return s[:5]
    found = re.findall(r"(?<=[\s,])(\d{5})(?:-\d{4})?(?![\d-])", s)
    return found[-1] if found else ""


def split(address: str) -> tuple[str, str]:
    """('1 Main St, Philadelphia, PA', '19103') from the whole address in one line."""
    s, z = str(address or "").strip(), code(address)
    if not z:
        return s, ""
    at = s.rindex(z)
    rest = s[:at].rstrip(" ,") + re.sub(r"^-\d{4}", "", s[at + 5:]).rstrip(" ,")
    return rest, z


def find(address: str):
    """(lat, lon) of the address's ZIP code, or None. One that only has PO boxes
    is not in the table: the nearest number of the same area (first 3) is used."""
    z, table = code(address), _table()
    if z in table:
        return table[z]
    near = [k for k in table if z and k[:3] == z[:3]]
    return table[min(near, key=lambda k: abs(int(k) - int(z)))] if near else None
