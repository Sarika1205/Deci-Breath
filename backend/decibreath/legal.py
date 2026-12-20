"""Noise Pollution (Regulation and Control) Rules, 2000 — Schedule (Rule 3(1) and 4(1)).

Limits are Leq in dB(A). Day is 06:00–22:00, night is 22:00–06:00 (local time).
Silence zone: "an area comprising not less than 100 metres around hospitals,
educational institutions, courts, religious places or any other area which is
declared as such by the competent authority".
"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Literal

Period = Literal["day", "night"]

SILENCE_BUFFER_M = 100.0
DAY_START_HOUR = 6
NIGHT_START_HOUR = 22


class ZoneClass(StrEnum):
    industrial = "industrial"
    commercial = "commercial"
    residential = "residential"
    silence = "silence"


@dataclass(frozen=True)
class Limit:
    day: float
    night: float

    def for_period(self, period: Period) -> float:
        return self.day if period == "day" else self.night


LIMITS: dict[ZoneClass, Limit] = {
    ZoneClass.industrial: Limit(day=75, night=70),
    ZoneClass.commercial: Limit(day=65, night=55),
    ZoneClass.residential: Limit(day=55, night=45),
    ZoneClass.silence: Limit(day=50, night=40),
}

# CPCB station names carry the zone as a suffix letter, e.g. "T.Nagar(C)".
CPCB_ZONE_CODES: dict[str, ZoneClass] = {
    "I": ZoneClass.industrial,
    "C": ZoneClass.commercial,
    "R": ZoneClass.residential,
    "S": ZoneClass.silence,
}


def period_of(ts: datetime) -> Period:
    """Classify a timezone-aware local timestamp into the legal day/night period."""
    return "day" if DAY_START_HOUR <= ts.hour < NIGHT_START_HOUR else "night"


def exceedance(level_db: float, zone: ZoneClass, period: Period) -> float:
    """Positive dB above the legal limit; zero or negative means compliant."""
    return round(level_db - LIMITS[zone].for_period(period), 1)
