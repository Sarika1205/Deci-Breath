"""Batched client for the Open-Meteo Air Quality API (CAMS global, keyless).

Called only by the background refresher, never per user request. Open-Meteo's free tier is
non-commercial and limited per IP (10,000 calls/day, 5,000/hour, 600/minute); a request with many
coordinates is weighted by the number of locations, so a full refresh of ~1,200 points costs
roughly 1,200 calls. Requests are paced, retried with backoff, and capped per refresh.

Data: CAMS global atmospheric composition forecasts, ~0.4° (~45 km), updated every 12 hours.
Licence CC BY 4.0: credit Open-Meteo and the Copernicus Atmosphere Monitoring Service.
"""

import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import numpy as np

from maunam.air.naqi import FloatArray

log = logging.getLogger("maunam.air.openmeteo")

URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
IST = timezone(timedelta(hours=5, minutes=30), "IST")

# Open-Meteo variable → our pollutant key.
VARIABLES: dict[str, str] = {
    "pm2_5": "pm25",
    "pm10": "pm10",
    "nitrogen_dioxide": "no2",
    "ozone": "o3",
    "sulphur_dioxide": "so2",
    "carbon_monoxide": "co",  # µg/m³ from Open-Meteo
}
ATTRIBUTION = (
    "Modelled air quality: Copernicus Atmosphere Monitoring Service (CAMS) global forecasts, "
    "via Open-Meteo (open-meteo.com), CC BY 4.0."
)


class BudgetExceededError(RuntimeError):
    """The per-refresh request budget ran out."""


@dataclass
class GridData:
    times: list[datetime]  # hourly, IST
    values: dict[str, FloatArray]  # pollutant → (n_points, n_hours), Open-Meteo units
    ok: np.ndarray  # (n_points,) bool: the point returned any data
    calls: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def ok_fraction(self) -> float:
        return float(self.ok.mean()) if self.ok.size else 0.0


def _parse_time(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=IST)


class OpenMeteoClient:
    def __init__(
        self,
        http: httpx.Client | None = None,
        *,
        batch_size: int = 100,
        retries: int = 3,
        backoff_s: float = 2.0,
        pause_s: float = 12.0,
        max_calls: int = 40,
        timeout_s: float = 30.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.http = http or httpx.Client(
            timeout=httpx.Timeout(timeout_s, connect=10.0),
            headers={"User-Agent": "maunam-air/1"},
        )
        self.batch_size = max(1, min(100, batch_size))
        self.retries = retries
        self.backoff_s = backoff_s
        self.pause_s = pause_s
        self.max_calls = max_calls
        self.sleep = sleep

    def _get(self, params: dict[str, Any], budget: list[int]) -> Any:
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            if budget[0] >= self.max_calls:
                raise BudgetExceededError(f"call budget of {self.max_calls} used up")
            budget[0] += 1
            try:
                r = self.http.get(URL, params=params)
                if r.status_code == 200:
                    return r.json()
                if r.status_code not in (429, 500, 502, 503, 504):
                    # A 4xx other than 429 will not improve by retrying.
                    raise httpx.HTTPStatusError(
                        f"HTTP {r.status_code}: {r.text[:200]}", request=r.request, response=r
                    )
                last = httpx.HTTPStatusError(f"HTTP {r.status_code}", request=r.request, response=r)
            except httpx.TransportError as e:
                last = e
            if attempt < self.retries:
                self.sleep(self.backoff_s * (2**attempt))
        assert last is not None
        raise last

    def fetch(
        self, points: Sequence[tuple[float, float]], past_days: int = 1, forecast_days: int = 2
    ) -> GridData:
        n = len(points)
        budget = [0]
        times: list[datetime] | None = None
        index: dict[datetime, int] = {}
        values: dict[str, FloatArray] = {}
        ok = np.zeros(n, dtype=bool)
        errors: list[str] = []
        for start in range(0, n, self.batch_size):
            batch = points[start : start + self.batch_size]
            if start and self.pause_s:
                self.sleep(self.pause_s)
            params = {
                "latitude": ",".join(f"{lat:.2f}" for lat, _ in batch),
                "longitude": ",".join(f"{lon:.2f}" for _, lon in batch),
                "hourly": ",".join(VARIABLES),
                "past_days": past_days,
                "forecast_days": forecast_days,
                "timezone": "Asia/Kolkata",
            }
            try:
                body = self._get(params, budget)
            except BudgetExceededError as e:
                errors.append(f"points {start}-{start + len(batch) - 1}: {e}")
                break
            except (httpx.HTTPError, ValueError) as e:
                errors.append(f"points {start}-{start + len(batch) - 1}: {e}")
                continue
            items = body if isinstance(body, list) else [body]
            if len(items) != len(batch):
                errors.append(f"points {start}: expected {len(batch)} results, got {len(items)}")
                continue
            for k, item in enumerate(items):
                hourly = item.get("hourly") or {}
                raw_times = hourly.get("time") or []
                if times is None and raw_times:
                    times = [_parse_time(t) for t in raw_times]
                    index = {t: i for i, t in enumerate(times)}
                    values = {p: np.full((n, len(times)), np.nan) for p in VARIABLES.values()}
                if times is None:
                    continue
                cols = [index.get(_parse_time(t), -1) for t in raw_times]
                got = False
                for var, key in VARIABLES.items():
                    series = hourly.get(var) or []
                    for col, v in zip(cols, series, strict=False):
                        if col >= 0 and v is not None:
                            values[key][start + k, col] = float(v)
                            got = True
                ok[start + k] = got
        log.info(
            "open-meteo refresh: %d points, %d requests, %d ok, %d errors",
            n,
            budget[0],
            int(ok.sum()),
            len(errors),
        )
        return GridData(times=times or [], values=values, ok=ok, calls=budget[0], errors=errors)
