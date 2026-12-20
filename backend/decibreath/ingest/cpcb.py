"""CPCB National Ambient Noise Monitoring Network tables from data.gov.in.

The tables arrive as Rajya Sabha answers: station names carry the zone as a suffix "(C)",
column names change between years, and spellings drift ("Banglore", "Dolmur"). This module
normalises all of that into one tidy long table:  city, station, zone, year, period, leq.
"""

import json
import re
import time
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from decibreath.config import get_settings
from decibreath.ingest.http import get_json
from decibreath.legal import CPCB_ZONE_CODES, ZoneClass

# data.gov.in publishes this sample key in its own API docs; it is capped at 10 rows/request.
PUBLIC_SAMPLE_KEY = "579b464db66ec23bdd000001cdd3946e44ce4aad7209ff7b23ac571b"

RESOURCES = {
    "cpcb-nanmn-2019-2020": "6f0c1237-5e31-4545-8909-78504949da97",
    "cpcb-nanmn-2015": "bbf2cfaf-d4d6-4ee4-86f1-d64b78964448",
    "cpcb-nanmn-2011-2014": "f9842649-5023-4423-88f2-5ec22162e112",
}

CITY_ALIASES = {"banglore": "Bengaluru", "bangalore": "Bengaluru", "bengaluru": "Bengaluru"}
_YEAR_COL = re.compile(r"_?(?P<year>20\d\d)_+(?P<period>day|night)")
_ZONE = re.compile(r"\(\s*([ICRS])\s*\)\s*$", re.IGNORECASE)


@dataclass
class StationRow:
    city: str
    name: str
    zone: ZoneClass
    limit_day: float
    limit_night: float
    values: dict[tuple[int, str], float] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return normalise_name(self.name)


def fetch_resource(
    resource_id: str, api_key: str | None = None, page: int = 10
) -> list[dict[str, Any]]:
    """Paginate a data.gov.in resource. The public key returns at most 10 rows per call."""
    key = api_key or PUBLIC_SAMPLE_KEY
    url = f"https://api.data.gov.in/resource/{resource_id}"
    records: list[dict[str, Any]] = []
    offset = 0
    while True:
        data = get_json(url, {"api-key": key, "format": "json", "limit": page, "offset": offset})
        batch = data.get("records", [])
        records.extend(batch)
        total = int(data.get("total", 0))
        offset += page
        if not batch or offset >= total:
            return records
        time.sleep(1.5)


def fetch_all(raw_dir: Path) -> dict[str, Path]:
    settings = get_settings()
    key = settings.datagov_api_key.get_secret_value() if settings.datagov_api_key else None
    out: dict[str, Path] = {}
    for source_id, resource_id in RESOURCES.items():
        dest = raw_dir / "cpcb" / f"{source_id}.json"
        out[source_id] = dest
        if dest.exists() and time.time() - dest.stat().st_mtime < 24 * 3600:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(fetch_resource(resource_id, key), indent=1), encoding="utf-8")
    return out


def normalise_city(raw: str) -> str:
    raw = raw.strip()
    return CITY_ALIASES.get(raw.lower(), raw)


def normalise_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _strip_city_prefix(location: str, city: str) -> str:
    # 2011–2015 tables write "Banglore, ParisarBhawan(C)" or "Navi Mumbai, Vashi Hospital (S)".
    if "," in location:
        head, tail = location.split(",", 1)
        if normalise_city(head) == city or city.lower() in head.lower():
            return tail.strip()
    return location.strip()


def parse_records(
    records: list[dict[str, Any]], *, single_year: int | None = None
) -> list[StationRow]:
    rows: list[StationRow] = []
    for rec in records:
        city = normalise_city(str(rec["stations_name_with_zone___city"]))
        location = _strip_city_prefix(str(rec["stations_name_with_zone___location"]), city)
        m = _ZONE.search(location)
        if not m:
            raise ValueError(f"No zone code in station name {location!r}")
        name = re.sub(
            rf"^{re.escape(city)}\s+", "", location[: m.start()].strip(), flags=re.IGNORECASE
        )
        limit_day = limit_night = None
        values: dict[tuple[int, str], float] = {}
        for col, val in rec.items():
            if val in (None, "", "NA", "-"):
                continue
            if col.startswith("limit_"):
                if "night" in col:
                    limit_night = float(val)
                else:
                    limit_day = float(val)
                continue
            ym = _YEAR_COL.search(col)
            if ym:
                values[(int(ym["year"]), ym["period"])] = float(val)
            elif single_year and col.startswith(("day", "night")):
                values[(single_year, "day" if col.startswith("day") else "night")] = float(val)
        if limit_day is None or limit_night is None:
            raise ValueError(f"Missing limits for {city}/{name}")
        rows.append(
            StationRow(city, name, CPCB_ZONE_CODES[m[1].upper()], limit_day, limit_night, values)
        )
    return rows


def merge_years(
    base: list[StationRow], older: list[StationRow], threshold: float = 0.72
) -> list[str]:
    """Attach readings from older tables to the canonical (2019–20) station list.

    Matching is within the same city and zone, by normalised-name similarity. Returns the
    names that could not be matched so they can be reported rather than silently dropped.
    """
    unmatched: list[str] = []
    for old in older:
        candidates = [b for b in base if b.city == old.city and b.zone == old.zone]
        scored = sorted(
            ((SequenceMatcher(None, old.key, b.key).ratio(), b) for b in candidates),
            key=lambda t: t[0],
            reverse=True,
        )
        if scored and scored[0][0] >= threshold:
            for k, v in old.values.items():
                scored[0][1].values.setdefault(k, v)
        else:
            unmatched.append(f"{old.city}/{old.name}")
    return unmatched
