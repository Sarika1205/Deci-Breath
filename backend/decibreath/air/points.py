"""All-India sampling points: a ~0.5° grid over India's land area plus major city centres.

The committed list lives in ``data/air/points.json``. It is built once, offline, with::

    python -m decibreath.air.points build <india-adm0.geojson> <sha256> <source-url> data/air/points.json

The outline (geoBoundaries IND ADM0, from DataMeet, CC BY 2.5 IN) is only used to choose which
grid points fall on land; it is never displayed or shipped.
"""

import json
import os
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

# India bounds used for request validation (also the extent of the grid).
LAT_MIN, LAT_MAX, LON_MIN, LON_MAX = 6.0, 38.0, 68.0, 98.0
GRID_STEP = 0.5

# State and UT capitals plus the larger metros. Coordinates are approximate city centres
# (two decimals, ~1 km); CAMS itself is ~45 km, so this precision is more than enough.
CITIES: tuple[tuple[str, float, float], ...] = (
    # state capitals
    ("Amaravati", 16.51, 80.52),
    ("Itanagar", 27.08, 93.61),
    ("Dispur", 26.14, 91.79),
    ("Patna", 25.59, 85.14),
    ("Raipur", 21.25, 81.63),
    ("Panaji", 15.50, 73.83),
    ("Gandhinagar", 23.22, 72.65),
    ("Chandigarh", 30.73, 76.78),
    ("Shimla", 31.10, 77.17),
    ("Ranchi", 23.34, 85.31),
    ("Bengaluru", 12.97, 77.59),
    ("Thiruvananthapuram", 8.52, 76.94),
    ("Bhopal", 23.26, 77.41),
    ("Mumbai", 19.08, 72.88),
    ("Imphal", 24.82, 93.94),
    ("Shillong", 25.58, 91.89),
    ("Aizawl", 23.73, 92.72),
    ("Kohima", 25.67, 94.11),
    ("Bhubaneswar", 20.30, 85.82),
    ("Jaipur", 26.91, 75.79),
    ("Gangtok", 27.33, 88.61),
    ("Chennai", 13.08, 80.27),
    ("Hyderabad", 17.39, 78.49),
    ("Agartala", 23.83, 91.29),
    ("Lucknow", 26.85, 80.95),
    ("Dehradun", 30.32, 78.03),
    ("Kolkata", 22.57, 88.36),
    # union territory capitals
    ("New Delhi", 28.61, 77.21),
    ("Srinagar", 34.08, 74.80),
    ("Jammu", 32.73, 74.86),
    ("Leh", 34.15, 77.58),
    ("Puducherry", 11.94, 79.81),
    ("Port Blair", 11.62, 92.73),
    ("Kavaratti", 10.57, 72.64),
    ("Daman", 20.40, 72.83),
    # other large cities
    ("Ahmedabad", 23.02, 72.57),
    ("Pune", 18.52, 73.86),
    ("Surat", 21.17, 72.83),
    ("Thane", 19.22, 72.98),
    ("Navi Mumbai", 19.03, 73.03),
    ("Nagpur", 21.15, 79.09),
    ("Nashik", 20.00, 73.79),
    ("Kanpur", 26.45, 80.33),
    ("Agra", 27.18, 78.01),
    ("Varanasi", 25.32, 82.97),
    ("Prayagraj", 25.44, 81.85),
    ("Meerut", 28.98, 77.71),
    ("Ghaziabad", 28.67, 77.45),
    ("Noida", 28.54, 77.39),
    ("Gurugram", 28.46, 77.03),
    ("Faridabad", 28.41, 77.32),
    ("Ludhiana", 30.90, 75.86),
    ("Amritsar", 31.63, 74.87),
    ("Jodhpur", 26.24, 73.02),
    ("Indore", 22.72, 75.86),
    ("Gwalior", 26.22, 78.18),
    ("Vadodara", 22.31, 73.18),
    ("Rajkot", 22.30, 70.80),
    ("Howrah", 22.59, 88.31),
    ("Jamshedpur", 22.80, 86.20),
    ("Dhanbad", 23.80, 86.43),
    ("Visakhapatnam", 17.69, 83.22),
    ("Vijayawada", 16.51, 80.65),
    ("Coimbatore", 11.02, 76.96),
    ("Madurai", 9.93, 78.12),
    ("Kochi", 9.93, 76.27),
    ("Mysuru", 12.30, 76.64),
)


@dataclass(frozen=True)
class Point:
    lat: float
    lon: float
    name: str | None = None


def in_india_bounds(lat: float, lon: float) -> bool:
    return LAT_MIN <= lat <= LAT_MAX and LON_MIN <= lon <= LON_MAX


def build_points(outline: dict[str, Any]) -> list[Point]:
    """Grid points inside the outline, then the named cities (always included)."""
    import shapely
    from shapely.geometry import shape
    from shapely.ops import unary_union

    land = unary_union([shape(f["geometry"]) for f in outline["features"]])
    shapely.prepare(land)
    out: list[Point] = []
    n_lat = round((LAT_MAX - LAT_MIN) / GRID_STEP)
    n_lon = round((LON_MAX - LON_MIN) / GRID_STEP)
    for i in range(n_lat + 1):
        lat = LAT_MIN + i * GRID_STEP
        for j in range(n_lon + 1):
            lon = LON_MIN + j * GRID_STEP
            if land.contains(shapely.Point(lon, lat)):
                out.append(Point(lat, lon))
    out.extend(Point(lat, lon, name) for name, lat, lon in CITIES)
    return out


def default_points_file() -> Path | None:
    """First existing points file: $AIR_POINTS_FILE, $DATA_DIR/air/points.json, repo data/."""
    candidates = []
    if env := os.environ.get("AIR_POINTS_FILE"):
        candidates.append(Path(env))
    if data_dir := os.environ.get("DATA_DIR"):
        candidates.append(Path(data_dir) / "air" / "points.json")
    candidates.append(Path(__file__).resolve().parents[3] / "data" / "air" / "points.json")
    for c in candidates:
        if c.is_file():
            return c
    return None


def load_points(path: Path) -> list[Point]:
    doc = json.loads(path.read_text(encoding="utf-8"))
    return [Point(float(p[0]), float(p[1]), p[2]) for p in doc["points"]]


@lru_cache(maxsize=1)
def bundled_points() -> tuple[Point, ...]:
    path = default_points_file()
    if path is None:
        raise FileNotFoundError("data/air/points.json not found (set AIR_POINTS_FILE)")
    return tuple(load_points(path))


def write_points(points: list[Point], provenance: dict[str, str], out: Path) -> None:
    n_grid = sum(1 for p in points if p.name is None)
    doc = {
        "_provenance": {
            **provenance,
            "grid_step_deg": GRID_STEP,
            "grid_points": n_grid,
            "city_points": len(points) - n_grid,
            "note": "The outline was used only to select land points; it is not redistributed.",
        },
        "points": [[p.lat, p.lon, p.name] for p in points],
    }
    text = json.dumps(doc, ensure_ascii=False, indent=None, separators=(",", ":"))
    # one point per line keeps diffs readable
    text = text.replace(',"points":[', ',\n"points":[\n').replace("],[", "],\n[")
    out.write_text(text + "\n", encoding="utf-8")


def main(argv: list[str]) -> int:  # pragma: no cover - offline build tool
    if len(argv) != 6 or argv[1] != "build":
        print(__doc__)
        return 2
    _, _, src, sha256, url, out = argv
    outline = json.loads(Path(src).read_text(encoding="utf-8"))
    points = build_points(outline)
    write_points(
        points,
        {
            "outline_source": url,
            "outline_dataset": "geoBoundaries IND ADM0 (gbOpen), sourced from DataMeet India",
            "outline_licence": "CC BY 2.5 IN (Creative Commons Attribution 2.5 India)",
            "outline_sha256": sha256,
            "cities": "State/UT capitals and large cities; approximate centres, two decimals",
        },
        Path(out),
    )
    print(f"wrote {len(points)} points to {out}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main(sys.argv))
