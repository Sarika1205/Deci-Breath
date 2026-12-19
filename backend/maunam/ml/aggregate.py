"""Point samples → per-cell acoustic features."""

import numpy as np
import pandas as pd

from maunam.legal import DAY_START_HOUR, NIGHT_START_HOUR
from maunam.ml.acoustics import leq, leq_of_groups, percentile_level
from maunam.ml.grid import MetricGrid

BANDS = [f"{h:02d}" for h in range(0, 24, 3)]  # 3-hour bands for the time slider
PERIODS = ("day", "night")


def prepare_points(df: pd.DataFrame, grid: MetricGrid) -> pd.DataFrame:
    """Add metric coordinates, cell index, legal period and 3-hour band.

    Expects columns: lon, lat, t (tz-aware local time), laeq, track.
    """
    out = df.copy()
    out["x"], out["y"] = grid.to_xy(out["lon"].to_numpy(), out["lat"].to_numpy())
    out["i"], out["j"] = grid.cell_index(out["x"].to_numpy(), out["y"].to_numpy())
    hour = out["t"].dt.hour
    out["period"] = np.where((hour >= DAY_START_HOUR) & (hour < NIGHT_START_HOUR), "day", "night")
    out["band"] = (hour // 3 * 3).map(lambda h: f"{h:02d}")
    out["date"] = out["t"].dt.date
    return out


def _track_leq(group: pd.DataFrame) -> float:
    return leq_of_groups(g["laeq"].to_numpy() for _, g in group.groupby("track"))


def aggregate_cells(points: pd.DataFrame, grid: MetricGrid) -> pd.DataFrame:
    """One row per occupied cell with day/night/band Leq (track-weighted) and variability."""
    rows: list[dict[str, object]] = []
    for (i, j), g in points.groupby(["i", "j"], sort=False):
        cx, cy = grid.cell_centre(int(i), int(j))
        row: dict[str, object] = {
            "i": int(i),
            "j": int(j),
            "cell_key": f"{int(i)}:{int(j)}",
            "x": cx,
            "y": cy,
            "n_samples": len(g),
            "n_tracks": g["track"].nunique(),
            # Maunam contributors appear as "c:<uuid>" tracks; public NoiseCapture tracks do not.
            "n_contributors": g.loc[g["track"].str.startswith("c:"), "track"].nunique(),
            "only_contributors": bool(g["track"].str.startswith("c:").all()),
            "n_days": g["date"].nunique(),
            "laeq_all": leq(g["laeq"]),
            "variability": (
                percentile_level(g["laeq"], 10) - percentile_level(g["laeq"], 90)
                if len(g) >= 5
                else np.nan
            ),
        }
        for period in PERIODS:
            sub = g[g["period"] == period]
            row[f"laeq_{period}"] = _track_leq(sub) if len(sub) else np.nan
            row[f"tracks_{period}"] = sub["track"].nunique()
        for band in BANDS:
            sub = g[g["band"] == band]
            row[f"band_{band}"] = _track_leq(sub) if len(sub) else np.nan
            row[f"btracks_{band}"] = sub["track"].nunique()
        rows.append(row)
    return pd.DataFrame(rows)
