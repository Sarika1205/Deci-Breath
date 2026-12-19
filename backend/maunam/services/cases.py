"""Complaint → case matching. Pure functions, so the same rule runs in the API and in the
NYC 311 validation replay.

A complaint joins an open case of the same category whose centre is within CASE_RADIUS_M and
whose last complaint is no older than CASE_WINDOW. Otherwise it opens a new case. A repeat
from the same person to the same case within DUPLICATE_WINDOW is a duplicate: kept for the
record, not counted twice.
"""

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta

CASE_RADIUS_M = 150.0
CASE_WINDOW = timedelta(days=7)
DUPLICATE_WINDOW = timedelta(hours=24)
EARTH_R = 6_371_008.8


def haversine_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_R * math.asin(math.sqrt(a))


@dataclass
class CaseState:
    id: int
    category: str
    lon: float
    lat: float
    last_at: datetime
    count: int = 1
    reporters: dict[str, datetime] = field(default_factory=dict)

    def absorb(self, lon: float, lat: float, at: datetime, reporter: str | None) -> bool:
        """Add a complaint; returns True if it is a duplicate of this reporter's earlier one."""
        if (
            reporter
            and reporter in self.reporters
            and at - self.reporters[reporter] <= DUPLICATE_WINDOW
        ):
            self.reporters[reporter] = at
            return True
        self.count += 1
        self.lon += (lon - self.lon) / self.count
        self.lat += (lat - self.lat) / self.count
        self.last_at = max(self.last_at, at)
        if reporter:
            self.reporters[reporter] = at
        return False


def match_case(
    lon: float, lat: float, category: str, at: datetime, open_cases: list[CaseState]
) -> CaseState | None:
    best: tuple[float, CaseState] | None = None
    for c in open_cases:
        if c.category != category or at - c.last_at > CASE_WINDOW or at < c.last_at - CASE_WINDOW:
            continue
        d = haversine_m(lon, lat, c.lon, c.lat)
        if d <= CASE_RADIUS_M and (best is None or d < best[0]):
            best = (d, c)
    return best[1] if best else None
