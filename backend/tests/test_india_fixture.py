"""Synthetic NoiseCapture-style export for the India registry and API tests.

Every point here is invented test data. It mimics the export's file names and properties
so the builder runs end to end, and it never reaches a committed artifact."""

import json
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

IST = "+05:30"

RULES: dict[str, Any] = {
    "bbox_pad_m": 1000,
    "bbox_percentiles": [1, 99],
    "cell_m": 150,
    "tiers": [
        {"name": "modelled", "min_tracks": 6, "min_publishable_cells": 20},
        {"name": "measured", "min_tracks": 2, "min_publishable_cells": 5},
        {"name": "sparse", "min_tracks": 1, "min_publishable_cells": 0},
    ],
}

OVERRIDES: dict[str, Any] = {
    "states": {"Testland": "Test State"},
    "merges": [
        {
            "id": "metro",
            "name": "Metropolis",
            "name_local": "மெட்ரோ",
            "state": "Test State",
            "aliases": ["Old Metro"],
            "districts": ["Testland_Beta", "Testland_Gamma", "Testland_Missing"],
        }
    ],
    "places": {"Testland_Alpha": {"name": "Álpha Town", "aliases": ["Bengaluru-ish"]}},
}


def track(
    pk: int,
    lon0: float,
    lat0: float,
    start: str,
    n: int = 12,
    step_deg: float = 0.0004,
    level: float = 60.0,
    accuracy: float = 5.0,
    speed: float | None = 1.0,
) -> list[dict[str, Any]]:
    """A walk eastwards: one sample per second, ~44 m apart at step_deg=0.0004."""
    t0 = datetime.fromisoformat(start)
    out = []
    for k in range(n):
        out.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [lon0 + k * step_deg, lat0, 10]},
                "properties": {
                    "pk_track": pk,
                    "time_ISO8601": (t0 + timedelta(seconds=k)).isoformat() + IST,
                    "noise_level": level + (k % 3),
                    "speed": speed,
                    "accuracy": accuracy,
                },
            }
        )
    return out


def features() -> dict[str, list[dict[str, Any]]]:
    alpha: list[dict[str, Any]] = []
    # 8 day tracks spread over 8 rows of cells (rows ~ 220 m apart), each crossing ~4 cells.
    for t in range(8):
        alpha += track(100 + t, 80.20, 13.00 + 0.002 * t, f"2024-01-0{1 + t}T10:00:00")
    # 2 night tracks over the first row, 10 dB louder
    for t in range(2):
        alpha += track(200 + t, 80.20, 13.00, "2024-02-01T23:30:00", level=70.0)
    # dropped by cleaning: poor GPS, vehicle speed, short track, duplicate time, bad time,
    # no geometry
    alpha += track(300, 80.21, 13.01, "2024-03-01T10:00:00", accuracy=80.0)
    alpha += track(301, 80.21, 13.01, "2024-03-01T11:00:00", speed=20.0)
    alpha += track(302, 80.21, 13.01, "2024-03-01T12:00:00", n=4)
    alpha.append(alpha[0])
    bad_time = track(303, 80.21, 13.01, "2024-03-01T13:00:00", n=1)[0]
    bad_time["properties"]["time_ISO8601"] = "not a time"
    alpha.append(bad_time)
    alpha.append({"type": "Feature", "geometry": None, "properties": {"pk_track": 304}})

    beta = track(400, 77.60, 12.97, "2024-04-01T09:00:00") + track(
        401, 77.60, 12.972, "2024-04-01T22:30:00", level=55.0
    )
    gamma = track(402, 77.62, 12.98, "2024-04-02T09:00:00") + track(
        403, 77.62, 12.982, "2024-04-02T09:30:00"
    )
    other_alpha = track(500, 88.35, 22.57, "2023-05-01T07:00:00", step_deg=0.00001)
    junk = track(600, 75.0, 20.0, "2023-05-01T07:00:00", accuracy=99.0)
    return {
        "Testland_Alpha": alpha,
        "Testland_Beta": beta,
        "Testland_Gamma": gamma,
        "Otherland_Alpha": other_alpha,
        "Testland_Junk": junk,
    }


def _entry(name: str) -> zipfile.ZipInfo:
    # Fixed timestamp: writestr(name, ...) stamps the current time, so two builds a second apart
    # would hash differently (seen as a flaky determinism test in CI).
    info = zipfile.ZipInfo(name, date_time=(2025, 7, 14, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    return info


def make_zip(path: Path) -> Path:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for key, feats in features().items():
            doc = {"type": "FeatureCollection", "features": feats}
            z.writestr(_entry(f"India_{key}.points.geojson"), json.dumps(doc))
            z.writestr(
                _entry(f"India_{key}.tracks.geojson"), '{"type":"FeatureCollection","features":[]}'
            )
        z.writestr(_entry("README.html"), "<html>synthetic</html>")
    return path


def build_fixture(tmp: Path) -> Path:
    """Build a tiny data/india directory from the synthetic export; returns its path."""
    from decibreath.india.build import write_artifacts

    tmp.mkdir(parents=True, exist_ok=True)
    out = tmp / "india"
    write_artifacts(
        make_zip(tmp / "India.zip"),
        out,
        last_modified="Mon, 14 Jul 2025 11:26:20 GMT",
        retrieved_at="2026-01-01T00:00:00+00:00",
        code_sha="test",
        rules=RULES,
        overrides=OVERRIDES,
    )
    return out


def test_fixture_zip_has_expected_members(tmp_path: Path) -> None:
    with zipfile.ZipFile(make_zip(tmp_path / "x.zip")) as z:
        names = z.namelist()
    assert sum(n.endswith(".points.geojson") for n in names) == 5
