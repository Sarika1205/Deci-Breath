"""Air-quality settings, read straight from the environment (``decibreath.config`` is not touched).

=========================  =========  ===========================================================
variable                   default    meaning
=========================  =========  ===========================================================
AIR_REFRESH                "1"        "0" disables the background refresher (tests, e2e). It is
                                      also off when ENV=test unless AIR_REFRESH=1 is explicit.
AIR_REFRESH_MINUTES        60         how often the refresher wakes up
AIR_FETCH_HOURS            6          time between full Open-Meteo refreshes (CAMS itself updates
                                      every 12 h)
AIR_RETRY_MINUTES          30         points whose batch failed are retried after this long,
                                      doubling after each further failed attempt (at most
                                      AIR_FETCH_HOURS), instead of waiting for the next full refresh
AIR_STALE_HOURS            9          a point whose data is older than this is flagged ``stale``
AIR_DAILY_LOCATION_BUDGET  8000       max weighted calls (locations, retries included) sent to
                                      Open-Meteo per rolling 24 h; persisted with the snapshot
AIR_MAX_CALLS              60         max HTTP requests (retries included) per refresh
AIR_BATCH_SIZE             50         coordinates per Open-Meteo request (at most 100)
AIR_CALLS_PER_MINUTE       150        pacing in weighted calls per minute (limit: 600/min per IP,
                                      and Render's outbound IP is shared with other tenants)
AIR_BATCH_PAUSE_S          2          minimum pause between Open-Meteo requests
AIR_TIME_BUDGET_S          1200       a refresh stops after this many seconds (waits included)
AIR_CACHE_DIR              unset      if set, the last good snapshot and the refresh state are kept
                                      here (warm restarts)
AIR_CACHE_DB               "1"        "0" stops keeping the last good snapshot and the refresh state
                                      (call budget, failed points) in Postgres (tables air_snapshot,
                                      air_refresh_state). Off when ENV=test unless AIR_CACHE_DB=1.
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


# The snapshot GitHub Actions publishes every 3 h (.github/workflows/air-mirror.yml). Free APIs limit
# by IP and Render shares its outbound IP with other tenants, so the server reads this copy first.
DEFAULT_MIRROR_URL = (
    "https://raw.githubusercontent.com/Sarika1205/Deci-Breath/air-data/air_snapshot.npz"
)


@dataclass(frozen=True)
class AirSettings:
    refresh_enabled: bool = False
    refresh_minutes: int = 60
    fetch_hours: float = 6.0
    retry_minutes: float = 30.0
    stale_hours: float = 9.0
    daily_location_budget: int = 8000
    max_calls: int = 60
    batch_size: int = 50
    calls_per_minute: float = 150.0
    batch_pause_s: float = 2.0
    time_budget_s: float = 1200.0
    cache_dir: Path | None = None
    cache_db: bool = False
    datagov_api_key: str | None = None
    mirror_url: str | None = None


def load_settings() -> AirSettings:
    flag = os.environ.get("AIR_REFRESH", "").strip()
    enabled = flag != "0" if flag else os.environ.get("ENV", "dev") != "test"
    db_flag = os.environ.get("AIR_CACHE_DB", "").strip()
    cache_db = db_flag != "0" if db_flag else os.environ.get("ENV", "dev") != "test"
    cache = os.environ.get("AIR_CACHE_DIR", "").strip()
    key = os.environ.get("DATAGOV_API_KEY", "").strip()
    # Unset or empty: the published copy (off in tests). "off" (or "0") turns it off.
    mirror = os.environ.get("AIR_MIRROR_URL", "").strip()
    if mirror.lower() in ("off", "0", "none"):
        mirror = ""
    elif not mirror:
        mirror = "" if os.environ.get("ENV", "dev") == "test" else DEFAULT_MIRROR_URL
    return AirSettings(
        refresh_enabled=enabled,
        refresh_minutes=_int("AIR_REFRESH_MINUTES", 60),
        fetch_hours=_float("AIR_FETCH_HOURS", 6.0),
        retry_minutes=max(1.0, _float("AIR_RETRY_MINUTES", 30.0)),
        stale_hours=_float("AIR_STALE_HOURS", 9.0),
        daily_location_budget=_int("AIR_DAILY_LOCATION_BUDGET", 8000),
        max_calls=_int("AIR_MAX_CALLS", 60),
        batch_size=min(100, max(1, _int("AIR_BATCH_SIZE", 50))),
        calls_per_minute=max(1.0, _float("AIR_CALLS_PER_MINUTE", 150.0)),
        batch_pause_s=_float("AIR_BATCH_PAUSE_S", 2.0),
        time_budget_s=_float("AIR_TIME_BUDGET_S", 1200.0),
        cache_dir=Path(cache) if cache else None,
        cache_db=cache_db,
        datagov_api_key=key or None,
        mirror_url=mirror.strip() or None,
    )
