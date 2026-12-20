"""NoiseCapture (Noise-Planet) per-country exports → cleaned point table for one city.

Each feature is a 1-second LAeq sample from an Android phone with a GPS fix. We keep only
samples that are plausible as *outdoor ambient* measurements and drop the rest, recording why.
"""

import json
import zipfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from decibreath.cities import CityDef

EXPORT_URL = "https://data.noise-planet.org/dump/India.zip"

MAX_GPS_ACCURACY_M = 25.0
MAX_SPEED_MS = 7.0  # faster than ~25 km/h is almost always a phone inside a vehicle
MIN_DB, MAX_DB = 25.0, 115.0
MIN_TRACK_SAMPLES = 10


@dataclass
class CleanReport:
    raw: int
    kept: int
    dropped: dict[str, int]
    tracks: int


def read_city(zip_path: Path, city: CityDef) -> pd.DataFrame:
    west, south, east, north = city.bbox
    rows: list[dict[str, object]] = []
    with zipfile.ZipFile(zip_path) as z:
        names = set(z.namelist())
        for fname in city.noisecapture_files:
            if fname not in names:
                continue
            for f in json.loads(z.read(fname))["features"]:
                lon, lat = f["geometry"]["coordinates"][:2]
                if not (west <= lon <= east and south <= lat <= north):
                    continue
                p = f["properties"]
                rows.append(
                    {
                        "track": str(p["pk_track"]),
                        "time": p["time_ISO8601"],
                        "lat": round(lat, 6),
                        "lon": round(lon, 6),
                        "laeq": p["noise_level"],
                        "accuracy": p.get("accuracy"),
                        "speed": p.get("speed"),
                    }
                )
    return pd.DataFrame(rows)


def clean(df: pd.DataFrame) -> tuple[pd.DataFrame, CleanReport]:
    raw = len(df)
    dropped: Counter[str] = Counter()

    def drop(mask: "pd.Series[bool]", reason: str) -> pd.DataFrame:
        dropped[reason] += int(mask.sum())
        return df[~mask]

    df = df.drop_duplicates(subset=["track", "time"])
    dropped["duplicate"] = raw - len(df)
    df = drop(
        df["laeq"].isna() | (df["laeq"] < MIN_DB) | (df["laeq"] > MAX_DB), "implausible_level"
    )
    df = drop(df["accuracy"].isna() | (df["accuracy"] > MAX_GPS_ACCURACY_M), "poor_gps")
    df = drop(df["speed"].fillna(0) > MAX_SPEED_MS, "in_vehicle_speed")
    counts = df.groupby("track")["laeq"].transform("size")
    df = drop(counts < MIN_TRACK_SAMPLES, "short_track")
    df = df.sort_values(["track", "time"]).reset_index(drop=True)
    return df, CleanReport(raw, len(df), dict(dropped), df["track"].nunique())
