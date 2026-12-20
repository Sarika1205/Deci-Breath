"""Air-quality settings, read straight from the environment (``maunam.config`` is not touched).

=========================  =========  ===========================================================
variable                   default    meaning
=========================  =========  ===========================================================
AIR_REFRESH                "1"        "0" disables the background refresher (tests, e2e). It is
                                      also off when ENV=test unless AIR_REFRESH=1 is explicit.
AIR_REFRESH_MINUTES        60         how often the refresher wakes up
AIR_FETCH_HOURS            6          minimum age of the snapshot before Open-Meteo is called
                                      again (CAMS itself updates every 12 h)
AIR_STALE_HOURS            9          a snapshot older than this is flagged ``stale``
AIR_DAILY_LOCATION_BUDGET  8000       max location-requests sent to Open-Meteo per rolling 24 h
AIR_MAX_CALLS              40         max HTTP requests (retries included) per refresh
AIR_BATCH_SIZE             100        coordinates per Open-Meteo request
AIR_BATCH_PAUSE_S          12         pause between Open-Meteo requests (600/min/IP limit)
AIR_CACHE_DIR              unset      if set, the last good snapshot is kept here (warm restarts)
AIR_CACHE_DB               "1"        "0" stops keeping the last good snapshot in Postgres (table
                                      air_snapshot). Off when ENV=test unless AIR_CACHE_DB=1.
AIR_POINTS_FILE            unset      override for the sampling points JSON
DATAGOV_API_KEY            unset      enables the measured CPCB layer
=========================  =========  ===========================================================
"""

import os
from dataclasses import dataclass
from pathlib import Path


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw else default


def _float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    return float(raw) if raw else default


@dataclass(frozen=True)
class AirSettings:
    refresh_enabled: bool = False
    refresh_minutes: int = 60
    fetch_hours: float = 6.0
    stale_hours: float = 9.0
    daily_location_budget: int = 8000
    max_calls: int = 40
    batch_size: int = 100
    batch_pause_s: float = 12.0
    cache_dir: Path | None = None
    cache_db: bool = False
    datagov_api_key: str | None = None


def load_settings() -> AirSettings:
    flag = os.environ.get("AIR_REFRESH", "").strip()
    enabled = flag != "0" if flag else os.environ.get("ENV", "dev") != "test"
    db_flag = os.environ.get("AIR_CACHE_DB", "").strip()
    cache_db = db_flag != "0" if db_flag else os.environ.get("ENV", "dev") != "test"
    cache = os.environ.get("AIR_CACHE_DIR", "").strip()
    key = os.environ.get("DATAGOV_API_KEY", "").strip()
    return AirSettings(
        refresh_enabled=enabled,
        refresh_minutes=_int("AIR_REFRESH_MINUTES", 60),
        fetch_hours=_float("AIR_FETCH_HOURS", 6.0),
        stale_hours=_float("AIR_STALE_HOURS", 9.0),
        daily_location_budget=_int("AIR_DAILY_LOCATION_BUDGET", 8000),
        max_calls=_int("AIR_MAX_CALLS", 40),
        batch_size=min(100, max(1, _int("AIR_BATCH_SIZE", 100))),
        batch_pause_s=_float("AIR_BATCH_PAUSE_S", 12.0),
        cache_dir=Path(cache) if cache else None,
        cache_db=cache_db,
        datagov_api_key=key or None,
    )
