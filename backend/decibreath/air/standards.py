"""Air-quality standards and index tables for the Data page and ``/legal``.

* National Ambient Air Quality Standards (NAAQS), 2009: CPCB notification, Gazette of India
  G.S.R. 826(E), notified 16 Nov 2009. Limits for industrial, residential, rural and other areas; the two
  stricter annual limits for ecologically sensitive areas (SO2, NO2) are given separately.
* National Air Quality Index (NAQI), CPCB, 17 Oct 2014: the category bands, colours and health
  statements, and the concentration breakpoints we use (``decibreath.air.naqi``).

Nothing here is computed from data; it is the published tables, kept in one place.
"""

from itertools import pairwise
from typing import Any

from decibreath.air import naqi

NAAQS_INSTRUMENT = "National Ambient Air Quality Standards, 2009 (CPCB notification, G.S.R. 826(E))"
NAAQS_URL = "https://cpcb.nic.in/air-quality-standard/"
NAQI_INSTRUMENT = "National Air Quality Index, CPCB / MoEF&CC, 17 October 2014"
NAQI_URL = "https://ies.gov.in/arthapedia/concept/national-air-quality-index"

# (key, label, unit, annual, 24 h, 8 h, 1 h, annual in ecologically sensitive areas)
_NAAQS: tuple[
    tuple[str, str, str, float | None, float | None, float | None, float | None, float | None], ...
] = (
    ("pm25", "PM2.5", "µg/m³", 40, 60, None, None, None),
    ("pm10", "PM10", "µg/m³", 60, 100, None, None, None),
    ("no2", "NO2", "µg/m³", 40, 80, None, None, 30),
    ("so2", "SO2", "µg/m³", 50, 80, None, None, 20),
    ("o3", "O3", "µg/m³", None, None, 100, 180, None),
    ("co", "CO", "mg/m³", None, None, 2, 4, None),
    ("nh3", "NH3", "µg/m³", 100, 400, None, None, None),
    ("pb", "Lead (Pb)", "µg/m³", 0.5, 1.0, None, None, None),
    ("benzene", "Benzene (C6H6)", "µg/m³", 5, None, None, None, None),
    ("bap", "Benzo(a)pyrene (BaP), particulate phase", "ng/m³", 1, None, None, None, None),
    ("as", "Arsenic (As)", "ng/m³", 6, None, None, None, None),
    ("ni", "Nickel (Ni)", "ng/m³", 20, None, None, None, None),
)

# Pollutants the modelled layer reports (CAMS via Open-Meteo).
MODELLED = ("pm25", "pm10", "no2", "so2", "o3", "co")


def naaqs() -> dict[str, Any]:
    return {
        "instrument": NAAQS_INSTRUMENT,
        "url": NAAQS_URL,
        "area": "Industrial, residential, rural and other areas",
        "note": (
            "Annual: mean of at least 104 measurements a year (twice a week, 24-hourly). "
            "24-hour, 8-hour and 1-hour values must be met 98% of the time in a year. "
            "Ecologically sensitive areas (notified by the Central Government) have stricter "
            "annual limits for SO2 and NO2."
        ),
        "limits": [
            {
                "pollutant": key,
                "label": label,
                "unit": unit,
                "annual": annual,
                "day24": day,
                "hour8": h8,
                "hour1": h1,
                "annual_sensitive_area": sensitive,
                "modelled_here": key in MODELLED,
            }
            for key, label, unit, annual, day, h8, h1, sensitive in _NAAQS
        ],
    }


def _bands(edges: tuple[float, ...], step: float) -> list[str]:
    """CPCB table style ranges for the six categories (PM2.5: 0–30, 31–60, …, 121–250, 250+).

    The last edge in ``naqi.CONC_EDGES`` is our own extrapolation for Severe, so it is not shown.
    ``step`` is the table's resolution: 1 µg/m³, or 0.1 mg/m³ for CO."""
    out = [f"0–{edges[1]:g}"]
    for lo, hi in pairwise(edges[1:6]):
        out.append(f"{round(lo + step, 1):g}–{hi:g}")
    out.append(f"{edges[5]:g}+")
    return out


def naqi_table() -> dict[str, Any]:
    return {
        "instrument": NAQI_INSTRUMENT,
        "url": NAQI_URL,
        "method": (
            "Sub-index per pollutant from the averaged concentration (24 h; 8 h for O3 and CO); "
            "the AQI is the highest sub-index, if at least 3 pollutants including PM2.5 or PM10 "
            "are available. Our modelled AQI applies this table to model concentrations: it is "
            "not the official CPCB station AQI."
        ),
        "categories": [
            {
                "key": c.key,
                "label": c.label,
                "colour": c.colour,
                "lower": c.lower,
                "upper": c.upper,
                "health": c.health,
            }
            for c in naqi.CATEGORIES
        ],
        "breakpoints": {
            p: {
                "label": naqi.LABELS[p],
                "unit": "mg/m³" if p == "co" else "µg/m³",
                "averaging_hours": naqi.WINDOW_HOURS[p],
                "ranges": _bands(naqi.CONC_EDGES[p], 0.1 if p == "co" else 1),
            }
            for p in naqi.POLLUTANTS
        },
    }
