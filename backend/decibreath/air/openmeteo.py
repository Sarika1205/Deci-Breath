"""Batched client for the Open-Meteo Air Quality API (CAMS global, keyless).

Called only by the background refresher, never per user request.

Open-Meteo's free tier (https://open-meteo.com/en/terms, /en/pricing) is non-commercial and
limited per IP: 600 calls/minute, 5,000/hour, 10,000/day. A request is *weighted*: every
coordinate in a multi-location request counts as one call, and a location asking for more than
10 variables or more than 2 weeks of data counts as more than one. We ask for 6 variables over
4 days (``past_days=1`` + ``forecast_days=3``), so each location costs exactly 1 call and a full
refresh of ~1,200 points costs ~1,200 calls.

Render's free tier shares its outbound IP with other tenants, so the per-IP limits are partly used
by strangers. A full refresh used to send 100 locations every 12 s (500 calls/min) and got
``429 Too Many Requests`` from the fifth batch on. This client therefore

* paces by weighted calls (``calls_per_minute``, default 150: a quarter of the per-IP limit), in
  batches of 50;
* on 429 honours ``Retry-After`` (seconds or HTTP date), otherwise waits a minute for the
  "Minutely API request limit exceeded" reason or backs off exponentially, always with jitter;
* gives up on the whole refresh at once when the limit is hourly/daily, when a wait would exceed
  ``max_wait_s``, or when a batch is still rate limited after its retries: the remaining batches
  are reported as not attempted instead of hammering the API;
* stops within ``max_calls`` HTTP requests and ``time_budget_s`` seconds.

Every point that did not get a successful response is flagged in ``GridData.failed``, so the
caller can keep its previous series and retry just those points later.

Data: CAMS global atmospheric composition forecasts, ~0.4° (~45 km), updated every 12 hours.
Licence CC BY 4.0: credit Open-Meteo and the Copernicus Atmosphere Monitoring Service.
"""

import email.utils
import logging
import random
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import httpx
import numpy as np

from decibreath.air.naqi import FloatArray

log = logging.getLogger("decibreath.air.openmeteo")

URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
IST = timezone(timedelta(hours=5, minutes=30), "IST")
PAST_DAYS = 1
# forecast_days counts calendar days in Asia/Kolkata starting today, so 2 ended at 23:00 tomorrow:
# only ~25 h ahead late in the evening. 3 days always reaches 48 h past the current hour at fetch
# time, and still costs 1 weighted call per location (4 days, 6 variables).
FORECAST_DAYS = 3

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
    """The per-refresh request or time budget ran out."""


class RateLimitedError(RuntimeError):
    """Open-Meteo keeps refusing (HTTP 429); the rest of this refresh is abandoned."""


@dataclass
class GridData:
    times: list[datetime]  # hourly, IST
    values: dict[str, FloatArray]  # pollutant → (n_points, n_hours), Open-Meteo units
    ok: np.ndarray  # (n_points,) bool: the point returned any data
    calls: int = 0  # HTTP requests sent (retries included)
    errors: list[str] = field(default_factory=list)
    # (n_points,) bool: no successful response covered the point (HTTP error, rate limit, budget).
    # None means "every point not ok failed" (fake clients).
    failed: np.ndarray | None = None
    locations: int = 0  # weighted calls sent (coordinates per request, retries included)
    rate_limited: bool = False

    @property
    def ok_fraction(self) -> float:
        return float(self.ok.mean()) if self.ok.size else 0.0

    def failed_mask(self) -> np.ndarray:
        return ~self.ok if self.failed is None else self.failed


def _parse_time(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=IST)


def retry_after_s(value: str | None, now: datetime | None = None) -> float | None:
    """``Retry-After`` as seconds: either delta-seconds or an HTTP date. None if absent/invalid."""
    if not value:
        return None
    value = value.strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - (now or datetime.now(UTC))).total_seconds())


def _reason(r: httpx.Response) -> str:
    try:
        body = r.json()
    except ValueError:
        return r.text[:200]
    return str(body.get("reason", ""))[:200] if isinstance(body, dict) else ""


def _span(labels: Sequence[int], start: int, end: int) -> str:
    return f"points {labels[start]}-{labels[end]}"


class OpenMeteoClient:
    def __init__(
        self,
        http: httpx.Client | None = None,
        *,
        batch_size: int = 50,
        retries: int = 3,
        backoff_s: float = 5.0,
        pause_s: float = 2.0,
        calls_per_minute: float = 150.0,
        max_calls: int = 60,
        max_wait_s: float = 120.0,
        time_budget_s: float = 1200.0,
        jitter: float = 0.5,
        timeout_s: float = 30.0,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        rand: Callable[[], float] = random.random,
    ) -> None:
        self.http = http or httpx.Client(
            timeout=httpx.Timeout(timeout_s, connect=10.0),
            headers={"User-Agent": "deci-breath-air/1 (open air-quality map; non-commercial)"},
        )
        self.batch_size = max(1, min(100, batch_size))
        self.retries = retries
        self.backoff_s = backoff_s
        self.pause_s = pause_s
        self.calls_per_minute = calls_per_minute
        self.max_calls = max_calls
        self.max_wait_s = max_wait_s
        self.time_budget_s = time_budget_s
        self.jitter = jitter
        self.sleep = sleep
        self.monotonic = monotonic
        self.rand = rand

    # ------------------------------------------------------------------ one request

    def _wait(self, seconds: float, started: float) -> None:
        if self.monotonic() - started + seconds > self.time_budget_s:
            raise BudgetExceededError(f"time budget of {self.time_budget_s:g} s used up")
        if seconds > 0:
            self.sleep(seconds)

    def _jittered(self, seconds: float) -> float:
        return seconds * (1.0 + self.jitter * self.rand())

    def _get(self, params: dict[str, Any], n: int, used: list[int], started: float) -> Any:
        """GET with retries. ``used`` is [requests, weighted calls] for the whole refresh."""
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            if used[0] >= self.max_calls:
                raise BudgetExceededError(f"call budget of {self.max_calls} used up")
            used[0] += 1
            used[1] += n  # counted even when refused: we cannot know how upstream counts it
            wait: float | None = None
            try:
                r = self.http.get(URL, params=params)
                if r.status_code == 200:
                    return r.json()
                if r.status_code == 429:
                    reason = _reason(r)
                    if "hourly" in reason.lower() or "daily" in reason.lower():
                        raise RateLimitedError(f"HTTP 429: {reason}")
                    hint = retry_after_s(r.headers.get("Retry-After"))
                    if hint is None and "minutely" in reason.lower():
                        hint = 60.0
                    if hint is not None and hint > self.max_wait_s:
                        raise RateLimitedError(f"HTTP 429: retry after {hint:.0f} s")
                    wait = hint
                    last = RateLimitedError("HTTP 429 (rate limited)")
                elif r.status_code in (500, 502, 503, 504):
                    last = httpx.HTTPStatusError(
                        f"HTTP {r.status_code}", request=r.request, response=r
                    )
                else:  # any other 4xx will not improve by retrying
                    raise httpx.HTTPStatusError(
                        f"HTTP {r.status_code}: {r.text[:200]}", request=r.request, response=r
                    )
            except httpx.TransportError as e:
                last = e
            if attempt < self.retries:
                base = wait if wait is not None else self.backoff_s * (2**attempt)
                self._wait(min(self.max_wait_s, self._jittered(base)), started)
        assert last is not None
        raise last

    # ------------------------------------------------------------------ a whole refresh

    def fetch(
        self,
        points: Sequence[tuple[float, float]],
        past_days: int = PAST_DAYS,
        forecast_days: int = FORECAST_DAYS,
        *,
        labels: Sequence[int] | None = None,
    ) -> GridData:
        """Fetch ``points`` in batches. ``labels`` (e.g. the points' global indices) are used only
        to name failed batches in ``errors``."""
        n = len(points)
        labels = list(labels) if labels is not None else list(range(n))
        used = [0, 0]
        started = self.monotonic()
        times: list[datetime] | None = None
        index: dict[datetime, int] = {}
        values: dict[str, FloatArray] = {}
        ok = np.zeros(n, dtype=bool)
        failed = np.zeros(n, dtype=bool)
        errors: list[str] = []
        rate_limited = False
        for start in range(0, n, self.batch_size):
            batch = points[start : start + self.batch_size]
            end = start + len(batch) - 1
            try:
                if start:
                    pace = len(batch) * 60.0 / self.calls_per_minute if self.calls_per_minute else 0
                    self._wait(max(self.pause_s, pace), started)
                params = {
                    "latitude": ",".join(f"{lat:.2f}" for lat, _ in batch),
                    "longitude": ",".join(f"{lon:.2f}" for _, lon in batch),
                    "hourly": ",".join(VARIABLES),
                    "past_days": past_days,
                    "forecast_days": forecast_days,
                    "timezone": "Asia/Kolkata",
                }
                body = self._get(params, len(batch), used, started)
            except (BudgetExceededError, RateLimitedError) as e:
                # Stop here: the rest of the points are not attempted in this refresh.
                failed[start:] = True
                rate_limited = rate_limited or isinstance(e, RateLimitedError)
                tail = "" if end == n - 1 else f"; points {labels[end + 1]}-{labels[-1]} not tried"
                errors.append(f"{_span(labels, start, end)}: {e}{tail}")
                break
            except (httpx.HTTPError, ValueError) as e:
                failed[start : end + 1] = True
                errors.append(f"{_span(labels, start, end)}: {e}")
                continue
            items = body if isinstance(body, list) else [body]
            if len(items) != len(batch):
                failed[start : end + 1] = True
                errors.append(
                    f"{_span(labels, start, end)}: expected {len(batch)} results, got {len(items)}"
                )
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
            "open-meteo refresh: %d points, %d requests (%d weighted calls), %d ok, %d errors",
            n,
            used[0],
            used[1],
            int(ok.sum()),
            len(errors),
        )
        return GridData(
            times=times or [],
            values=values,
            ok=ok,
            calls=used[0],
            errors=errors,
            failed=failed,
            locations=used[1],
            rate_limited=rate_limited,
        )
