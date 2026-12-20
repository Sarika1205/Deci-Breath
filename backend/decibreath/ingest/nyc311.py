"""NYC 311 noise complaints — a real, large complaint stream used only to validate the
complaint de-duplication / case-clustering logic. It never appears on the India map."""

import csv
import gzip
from pathlib import Path
from typing import Any

from decibreath.ingest.http import get_json

URL = "https://data.cityofnewyork.us/resource/erm2-nwe9.json"
WINDOW = ("2025-06-01T00:00:00", "2025-06-15T00:00:00")
BOROUGH = "MANHATTAN"
FIELDS = [
    "unique_key",
    "created_date",
    "complaint_type",
    "descriptor",
    "incident_address",
    "latitude",
    "longitude",
]


def fetch_sample(page: int = 50_000) -> list[dict[str, Any]]:
    where = (
        f"complaint_type like 'Noise%' AND borough='{BOROUGH}' "
        f"AND created_date between '{WINDOW[0]}' and '{WINDOW[1]}' AND latitude IS NOT NULL"
    )
    rows: list[dict[str, Any]] = []
    offset = 0
    while True:
        batch = get_json(
            URL,
            {
                "$select": ",".join(FIELDS),
                "$where": where,
                "$order": "unique_key",
                "$limit": page,
                "$offset": offset,
            },
        )
        rows.extend(batch)
        if len(batch) < page:
            return rows
        offset += page


def write(rows: list[dict[str, Any]], dest: Path) -> None:
    with gzip.open(dest, "wt", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
