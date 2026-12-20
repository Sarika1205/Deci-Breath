"""Indian National Air Quality Index (NAQI), computed from concentrations.

Source of the breakpoints, averaging periods, minimum-data rule and health statements:
CPCB National Air Quality Index, launched 17 Oct 2014 (PIB press release of MoEF&CC, 17 Oct 2014;
CPCB "National Air Quality Index" report and AQI calculator; reproduced on the Government of
India Arthapedia page https://ies.gov.in/arthapedia/concept/national-air-quality-index).

Units: µg/m³ for every pollutant except CO, which is mg/m³ (as in the CPCB table).

Method choices that are ours, not CPCB's (documented in docs/air-quality.md):

* Continuous piecewise-linear interpolation between band edges. The CPCB table is written with
  integer gaps (PM2.5 "0–30" then "31–60"); we join the bands at the edge (30 → 50) so that every
  concentration has exactly one index and there are no holes.
* The Severe band has no upper concentration in the table. We continue the Very poor slope for
  one more band width (PM2.5 250 → 380 maps to 400 → 500) and cap the index at 500.
* 8-hour means for O3/CO need at least 6 of 8 hourly values (the same two-thirds ratio as the
  CPCB 16-of-24 rule for 24-hour means).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np
import numpy.typing as npt

FloatArray = npt.NDArray[np.float64]
IntArray = npt.NDArray[np.int64]

# Tie-break order for the prominent pollutant is this order.
POLLUTANTS: tuple[str, ...] = ("pm25", "pm10", "no2", "o3", "co", "so2", "nh3")
PM = ("pm25", "pm10")

INDEX_EDGES: tuple[float, ...] = (0, 50, 100, 200, 300, 400, 500)

# Concentration edges for each index edge. The last edge is our extrapolation (see docstring).
CONC_EDGES: dict[str, tuple[float, ...]] = {
    "pm10": (0, 50, 100, 250, 350, 430, 510),
    "pm25": (0, 30, 60, 90, 120, 250, 380),
    "no2": (0, 40, 80, 180, 280, 400, 520),
    "o3": (0, 50, 100, 168, 208, 748, 1287),
    "co": (0, 1.0, 2.0, 10, 17, 34, 51),
    "so2": (0, 40, 80, 380, 800, 1600, 2400),
    "nh3": (0, 200, 400, 800, 1200, 1800, 2400),
}

# Averaging period in hours: 24 h for most pollutants, 8 h for O3 and CO.
WINDOW_HOURS: dict[str, int] = {
    "pm25": 24,
    "pm10": 24,
    "no2": 24,
    "so2": 24,
    "nh3": 24,
    "o3": 8,
    "co": 8,
}
MIN_HOURS: dict[int, int] = {24: 16, 8: 6}
MIN_POLLUTANTS = 3

LABELS: dict[str, str] = {
    "pm25": "PM2.5",
    "pm10": "PM10",
    "no2": "NO2",
    "o3": "O3",
    "co": "CO",
    "so2": "SO2",
    "nh3": "NH3",
}


@dataclass(frozen=True)
class Category:
    key: str
    label: str
    colour: str
    lower: int
    upper: int
    health: str  # CPCB "possible health impacts" statement for the category


CATEGORIES: tuple[Category, ...] = (
    Category("good", "Good", "#00B050", 0, 50, "Minimal impact."),
    Category(
        "satisfactory",
        "Satisfactory",
        "#92D050",
        51,
        100,
        "May cause minor breathing discomfort to sensitive people.",
    ),
    Category(
        "moderate",
        "Moderate",
        "#FFFF00",
        101,
        200,
        "May cause breathing discomfort to people with lung disease such as asthma, "
        "and discomfort to people with heart disease, children and older adults.",
    ),
    Category(
        "poor",
        "Poor",
        "#FF9900",
        201,
        300,
        "May cause breathing discomfort to people on prolonged exposure, "
        "and discomfort to people with heart disease.",
    ),
    Category(
        "very_poor",
        "Very poor",
        "#FF0000",
        301,
        400,
        "May cause respiratory illness to the people on prolonged exposure.",
    ),
    Category(
        "severe",
        "Severe",
        "#C00000",
        401,
        500,
        "May cause respiratory impact even on healthy people, "
        "and serious health impacts on people with lung/heart disease.",
    ),
)
CATEGORY_BY_KEY = {c.key: c for c in CATEGORIES}


def category(index: float) -> Category:
    """Category of a (rounded) index value."""
    value = round_index(index)
    for c in CATEGORIES:
        if value <= c.upper:
            return c
    return CATEGORIES[-1]


def round_index(index: float) -> int:
    """Round half up (50.5 → 51), as an integer index."""
    return int(np.floor(index + 0.5))


def ug_to_mg(value: Any) -> Any:
    """µg/m³ → mg/m³ (Open-Meteo reports CO in µg/m³; NAQI CO bands are mg/m³)."""
    return value / 1000.0


def sub_index_array(pollutant: str, conc: npt.ArrayLike) -> FloatArray:
    """Sub-index for an array of averaged concentrations. NaN stays NaN; capped at 500."""
    edges = CONC_EDGES[pollutant]
    x = np.asarray(conc, dtype=np.float64)
    out = np.interp(np.clip(x, 0.0, None), edges, INDEX_EDGES, right=INDEX_EDGES[-1])
    return np.where(np.isnan(x), np.nan, out)


def sub_index(pollutant: str, conc: float | None) -> float | None:
    """Sub-index for one averaged concentration, or None if missing."""
    if conc is None or np.isnan(conc):
        return None
    return float(sub_index_array(pollutant, conc))


@dataclass(frozen=True)
class Naqi:
    value: int
    category: Category
    prominent: str
    sub_indices: dict[str, float]


def overall(subs: Mapping[str, float | None]) -> Naqi | None:
    """Overall NAQI = max sub-index, if at least 3 pollutants and one of PM2.5/PM10 are present."""
    present = {k: float(v) for k, v in subs.items() if v is not None and not np.isnan(v)}
    if len(present) < MIN_POLLUTANTS or not any(p in present for p in PM):
        return None
    order = [p for p in POLLUTANTS if p in present]
    prominent = max(order, key=lambda p: (present[p], -order.index(p)))
    value = present[prominent]
    return Naqi(round_index(value), category(value), prominent, present)


# ------------------------------------------------------------------ hourly series (vectorised)


def _rolling_mean(x: FloatArray, window: int, min_count: int) -> FloatArray:
    """Mean of the `window` hours ending at each hour (inclusive), along the last axis."""
    valid = ~np.isnan(x)
    zeros = np.zeros((*x.shape[:-1], 1))
    csum = np.concatenate([zeros, np.cumsum(np.where(valid, x, 0.0), axis=-1)], axis=-1)
    ccnt = np.concatenate([zeros, np.cumsum(valid, axis=-1)], axis=-1)
    t = np.arange(x.shape[-1])
    start = np.maximum(0, t - window + 1)
    total = csum[..., t + 1] - csum[..., start]
    count = ccnt[..., t + 1] - ccnt[..., start]
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = total / count
    return np.where(count >= min_count, mean, np.nan)


def _rolling_max(x: FloatArray, window: int) -> FloatArray:
    """Max of the `window` values ending at each position (NaN ignored; all-NaN → NaN)."""
    filled = np.where(np.isnan(x), -np.inf, x)
    pad = np.full((*x.shape[:-1], window - 1), -np.inf)
    view = np.lib.stride_tricks.sliding_window_view(
        np.concatenate([pad, filled], axis=-1), window, axis=-1
    )
    out = view.max(axis=-1)
    return np.where(np.isneginf(out), np.nan, out)


def averaged(pollutant: str, hourly: npt.ArrayLike) -> FloatArray:
    """The NAQI averaging for one pollutant at every hour.

    24-h pollutants: mean of the last 24 hours, at least 16 valid. O3/CO: the maximum of the
    8-hour running means over the last 24 hours (each 8-hour mean needs at least 6 values)."""
    x = np.asarray(hourly, dtype=np.float64)
    window = WINDOW_HOURS[pollutant]
    mean = _rolling_mean(x, window, MIN_HOURS[window])
    if window == 8:
        return _rolling_max(mean, 24)
    return mean


@dataclass(frozen=True)
class RollingNaqi:
    naqi: FloatArray  # rounded index, NaN where not computable
    prominent: IntArray  # index into `pollutants`, -1 where not computable
    pollutants: tuple[str, ...]
    sub_indices: dict[str, FloatArray]


def rolling_naqi(series: Mapping[str, npt.ArrayLike]) -> RollingNaqi:
    """NAQI at every hour of hourly concentration series (shape (..., hours) per pollutant).

    Keys are pollutant names from POLLUTANTS; CO must already be in mg/m³."""
    pollutants = tuple(p for p in POLLUTANTS if p in series)
    if not pollutants:
        raise ValueError("no known pollutants in series")
    subs = {p: sub_index_array(p, averaged(p, series[p])) for p in pollutants}
    stack = np.stack([subs[p] for p in pollutants], axis=0)
    present = ~np.isnan(stack)
    n_present = present.sum(axis=0)
    pm_present = np.zeros(n_present.shape, dtype=bool)
    for i, p in enumerate(pollutants):
        if p in PM:
            pm_present |= present[i]
    ok = (n_present >= MIN_POLLUTANTS) & pm_present
    filled = np.where(present, stack, -np.inf)
    arg = np.argmax(filled, axis=0)  # first max wins: ties go to the earlier pollutant
    best = np.take_along_axis(filled, arg[None, ...], axis=0)[0]
    naqi = np.where(ok, np.floor(best + 0.5), np.nan)
    prominent = np.where(ok, arg, -1).astype(np.int64)
    return RollingNaqi(naqi=naqi, prominent=prominent, pollutants=pollutants, sub_indices=subs)
