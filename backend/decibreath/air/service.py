"""In-process air-quality cache: one snapshot of the all-India grid, refreshed in the background.

* ``refresh()`` is single-flight: a caller that arrives while a refresh runs waits for it and does
  not start another, so upstream is never called twice at once.
* Partial results are merged point by point: a point keeps its last good series, with its own
  fetch time, until a newer one arrives. The snapshot is replaced whenever *any* new data arrives;
  points older than ``stale_hours`` are flagged in the payloads.
* A full refresh runs every ``fetch_hours``. Points whose batch failed (rate limit, HTTP error,
  budget) are retried after ``retry_minutes``, doubling after each further failed attempt, so one
  bad run does not leave most of India hours out of date.
* Every Open-Meteo call counts against a rolling 24 h budget (``daily_location_budget``). The
  budget, the failed points and the retry schedule are persisted (Postgres ``air_refresh_state``
  and/or ``AIR_CACHE_DIR``), so a restart neither forgets the spend nor refetches everything.
* The last good snapshot is cached in Postgres (``air_snapshot``) and/or on disk for warm restarts.
"""

import io
import json
import logging
import math
import os
import threading
from collections import deque
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from decibreath.air import cpcb, db_store, naqi, openmeteo
from decibreath.air.naqi import FloatArray, IntArray
from decibreath.air.openmeteo import IST, GridData
from decibreath.air.points import Point, bundled_points
from decibreath.air.settings import AirSettings

log = logging.getLogger("decibreath.air")

MODEL = "CAMS global via Open-Meteo"
RESOLUTION_DEG = 0.4
MEASURED_RADIUS_KM = 25.0
FORECAST_HOURS = 48
KEEP_PAST_HOURS = 48  # hours of history kept when merging (the NAQI needs the last 24)
CACHE_FILE = "air_snapshot.npz"
STATE_FILE = "air_refresh_state.json"
UNITS = {
    "pm25": "µg/m³",
    "pm10": "µg/m³",
    "no2": "µg/m³",
    "o3": "µg/m³",
    "so2": "µg/m³",
    "co": "mg/m³",
}
DECIMALS = {"pm25": 1, "pm10": 1, "no2": 1, "o3": 1, "so2": 1, "co": 2}
HOUR = timedelta(hours=1)


class GridFetcher(Protocol):
    def fetch(
        self,
        points: Sequence[tuple[float, float]],
        past_days: int = openmeteo.PAST_DAYS,
        forecast_days: int = openmeteo.FORECAST_DAYS,
        *,
        labels: Sequence[int] | None = None,
    ) -> GridData: ...


class StationFetcher(Protocol):
    def fetch(self) -> list[cpcb.Station]: ...


@dataclass
class Snapshot:
    generated_at: datetime  # UTC, when the newest data in it was fetched
    times: list[datetime]  # hourly, IST
    points: tuple[Point, ...]
    conc: dict[str, FloatArray]  # (n_points, n_hours); CO in mg/m³, the rest µg/m³
    naqi: FloatArray  # (n_points, n_hours), NaN where not computable
    prominent: IntArray  # index into `pollutants`, -1 where not computable
    pollutants: tuple[str, ...]
    ok: np.ndarray  # (n_points,) bool
    # (n_points,) POSIX seconds when each point's series was fetched; NaN = never. Defaults to
    # generated_at for every ok point (snapshots from before per-point merging).
    fetched_at: FloatArray | None = None
    _grid_cache: dict[int, dict[str, Any]] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        self.lat = np.array([p.lat for p in self.points])
        self.lon = np.array([p.lon for p in self.points])
        if self.fetched_at is None:
            self.fetched_at = np.where(
                np.asarray(self.ok, dtype=bool), self.generated_at.timestamp(), np.nan
            )

    @property
    def fetched(self) -> FloatArray:
        assert self.fetched_at is not None
        return self.fetched_at

    def hour_index(self, hour: datetime) -> int | None:
        for i, t in enumerate(self.times):
            if t == hour:
                return i
        return None

    def valid_hours(self) -> list[int]:
        return [i for i in range(len(self.times)) if not np.all(np.isnan(self.naqi[:, i]))]

    def oldest_fetch(self) -> datetime | None:
        f = self.fetched[np.isfinite(self.fetched)]
        return datetime.fromtimestamp(float(f.min()), UTC) if f.size else None

    def stale_mask(self, now: datetime, stale_hours: float) -> np.ndarray:
        """Points with data older than ``stale_hours`` (points without data are not stale)."""
        limit = (now - timedelta(hours=stale_hours)).timestamp()
        with np.errstate(invalid="ignore"):
            return np.isfinite(self.fetched) & (self.fetched < limit)


def build_snapshot(points: Sequence[Point], data: GridData, generated_at: datetime) -> Snapshot:
    """A snapshot from one fetch of every point (no previous snapshot)."""
    return merge_snapshot(None, points, np.arange(len(points)), data, generated_at)


def _columns(times: Sequence[datetime], start: datetime, n_hours: int) -> tuple[Any, Any]:
    """(source columns, destination columns) of ``times`` on the hourly axis from ``start``."""
    dst = np.array([round((t - start) / HOUR) for t in times], dtype=np.int64)
    keep = (dst >= 0) & (dst < n_hours)
    return np.flatnonzero(keep), dst[keep]


def _same_points(snap: Snapshot, points: Sequence[Point]) -> bool:
    return len(snap.points) == len(points) and all(
        (a.lat, a.lon) == (b.lat, b.lon) for a, b in zip(snap.points, points, strict=True)
    )


def merge_snapshot(
    old: Snapshot | None,
    points: Sequence[Point],
    plan: np.ndarray,
    data: GridData,
    now: datetime,
) -> Snapshot:
    """Merge a fetch of the points ``plan`` (global indices, in the order fetched) into ``old``.

    Points that returned data get their new series and fetch time; every other point keeps its
    previous series and its own, older fetch time. The hourly axis covers both, minus history
    older than KEEP_PAST_HOURS. The NAQI is recomputed for the merged series."""
    n = len(points)
    if old is not None and not _same_points(old, points):
        old = None  # the points file changed: the old rows mean other places
    starts, ends = [data.times[0]], [data.times[-1]]
    if old is not None and old.times:
        starts.append(old.times[0])
        ends.append(old.times[-1])
    floor = now.astimezone(IST).replace(minute=0, second=0, microsecond=0)
    start = min(max(min(starts), floor - timedelta(hours=KEEP_PAST_HOURS)), data.times[0])
    end = max(ends)
    n_hours = round((end - start) / HOUR) + 1
    keys = list(openmeteo.VARIABLES.values())
    conc = {k: np.full((n, n_hours), np.nan) for k in keys}
    fetched = np.full(n, np.nan)
    if old is not None:
        fetched[:] = old.fetched
        src, dst = _columns(old.times, start, n_hours)
        for k in keys:
            if k in old.conc:
                conc[k][:, dst] = old.conc[k][:, src]
    rows = np.asarray(plan)[data.ok]
    src, dst = _columns(data.times, start, n_hours)
    for k in keys:
        new = data.values[k][data.ok]
        if k == "co":
            new = naqi.ug_to_mg(new)
        conc[k][rows] = np.nan
        conc[k][np.ix_(rows, dst)] = new[:, src]
    fetched[rows] = now.timestamp()
    rolled = naqi.rolling_naqi(conc)
    return Snapshot(
        generated_at=now,
        times=[start + h * HOUR for h in range(n_hours)],
        points=tuple(points),
        conc=conc,
        naqi=rolled.naqi,
        prominent=rolled.prominent,
        pollutants=rolled.pollutants,
        ok=np.isfinite(fetched),
        fetched_at=fetched,
    )


def encode_snapshot(snap: Snapshot) -> bytes:
    """A snapshot as a compressed .npz (no pickles), for the disk and database caches."""
    meta = {
        "generated_at": snap.generated_at.isoformat(),
        "times": [t.isoformat() for t in snap.times],
        "points": [[p.lat, p.lon, p.name] for p in snap.points],
        "pollutants": list(snap.pollutants),
    }
    arrays: dict[str, Any] = {
        "meta": np.array(json.dumps(meta)),
        "naqi": snap.naqi,
        "prominent": snap.prominent,
        "ok": snap.ok,
        "fetched_at": snap.fetched,
        **{f"conc_{k}": v for k, v in snap.conc.items()},
    }
    buf = io.BytesIO()
    np.savez_compressed(buf, **arrays)
    return buf.getvalue()


def decode_snapshot(blob: bytes) -> Snapshot:
    try:
        z = np.load(io.BytesIO(blob), allow_pickle=False)
    except Exception as e:  # zipfile.BadZipFile and friends
        raise ValueError(f"not a snapshot: {type(e).__name__}") from e
    with z:
        meta = json.loads(str(z["meta"]))
        conc = {k[5:]: z[k] for k in z.files if k.startswith("conc_")}
        return Snapshot(
            generated_at=datetime.fromisoformat(meta["generated_at"]),
            times=[datetime.fromisoformat(t) for t in meta["times"]],
            points=tuple(Point(p[0], p[1], p[2]) for p in meta["points"]),
            conc=conc,
            naqi=z["naqi"],
            prominent=z["prominent"],
            pollutants=tuple(meta["pollutants"]),
            ok=z["ok"],
            fetched_at=z["fetched_at"] if "fetched_at" in z.files else None,
        )


def index_ranges(indices: Iterable[int]) -> list[tuple[int, int]]:
    """Sorted indices as inclusive runs: [3, 4, 5, 9] → [(3, 5), (9, 9)]."""
    out: list[tuple[int, int]] = []
    for i in sorted({int(i) for i in indices}):
        if out and out[-1][1] == i - 1:
            out[-1] = (out[-1][0], i)
        else:
            out.append((i, i))
    return out


def format_ranges(ranges: Sequence[tuple[int, int]]) -> list[str]:
    return [f"{a}" if a == b else f"{a}-{b}" for a, b in ranges]


MIRROR_POLL = timedelta(
    minutes=10
)  # how often to look for a newer published copy while ours is old


def _http_mirror(url: str) -> Callable[[], bytes | None]:
    def fetch() -> bytes | None:
        from decibreath.ingest.http import client  # lazy: keeps import-time light for tests

        with client(timeout=60) as c:
            r = c.get(url)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r.content

    return fetch


def haversine_km(lat1: float, lon1: float, lat2: Any, lon2: Any) -> Any:
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dp, dl = p2 - p1, np.radians(np.asarray(lon2) - lon1)
    a = np.sin(dp / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return 6371.0088 * 2 * np.arcsin(np.sqrt(a))


def _round(v: float, nd: int) -> float | None:
    return None if math.isnan(v) else round(float(v), nd)


def _iso(t: datetime) -> str:
    return t.isoformat()


def _iso_ts(ts: float) -> str | None:
    return None if not math.isfinite(ts) else datetime.fromtimestamp(ts, UTC).isoformat()


def _parse_dt(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        t = datetime.fromisoformat(value)
    except ValueError:
        return None
    return t if t.tzinfo is not None else t.replace(tzinfo=UTC)


# Plain-language suggestions, keyed by CPCB category. Activity guidance only, no medical claims;
# the CPCB health statement for the category is returned alongside.
SUGGESTIONS: dict[str, str] = {
    "good": "No special precautions are needed.",
    "satisfactory": "Unusually sensitive people may want to watch for minor breathing discomfort.",
    "moderate": (
        "People with lung or heart disease, children and older adults may feel discomfort; "
        "they can take it easier outdoors if they notice symptoms."
    ),
    "poor": (
        "Sensitive groups (people with lung or heart disease, children, older adults) should "
        "reduce prolonged or heavy outdoor exertion."
    ),
    "very_poor": (
        "Everyone should reduce prolonged or heavy outdoor exertion; sensitive groups should "
        "avoid it."
    ),
    "severe": (
        "Everyone should avoid prolonged or heavy outdoor exertion; sensitive groups should "
        "remain indoors where possible and follow local advisories."
    ),
}


def advice(cat: naqi.Category | None) -> dict[str, Any] | None:
    if cat is None:
        return None
    return {
        "category": cat.key,
        "label": cat.label,
        "health_statement": cat.health,
        "suggestion": SUGGESTIONS[cat.key],
        "source": "CPCB National Air Quality Index (2014), health statements per AQI category",
        "disclaimer": "General information, not medical advice.",
    }


class AirService:
    def __init__(
        self,
        settings: AirSettings,
        grid_client: GridFetcher | None = None,
        cpcb_client: StationFetcher | None = None,
        points: Sequence[Point] | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.settings = settings
        self.clock = clock
        self.errors: list[str] = []
        if points is None:
            try:
                points = bundled_points()
            except FileNotFoundError as e:
                points = ()
                self.errors.append(str(e))
        self.points = tuple(points)
        self.grid_client = grid_client
        self.cpcb_client = cpcb_client
        self.snapshot: Snapshot | None = None
        self.stations: list[cpcb.Station] | None = None
        self.stations_fetched_at: datetime | None = None
        self.last_attempt_at: datetime | None = None  # any refresh (grid or CPCB)
        # Grid refresh state, persisted with save_state().
        self.last_grid_attempt_at: datetime | None = None
        self.last_full_at: datetime | None = None  # last full refresh that brought any data
        self.failed = np.zeros(len(self.points), dtype=bool)  # points to retry
        self.failures = 0  # consecutive grid attempts that left points failed
        self._usage: deque[tuple[datetime, int]] = deque()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # Fetches the published snapshot (GitHub mirror); None = no mirror. Returns raw bytes.
        self.mirror_fetch: Callable[[], bytes | None] | None = None
        self.last_mirror_check: datetime | None = None
        self.load_cache()

    @classmethod
    def from_settings(cls, settings: AirSettings) -> "AirService":
        grid = openmeteo.OpenMeteoClient(
            batch_size=settings.batch_size,
            pause_s=settings.batch_pause_s,
            calls_per_minute=settings.calls_per_minute,
            max_calls=settings.max_calls,
            time_budget_s=settings.time_budget_s,
        )
        station = cpcb.CpcbClient(settings.datagov_api_key) if settings.datagov_api_key else None
        svc = cls(settings, grid, station)
        if settings.mirror_url:
            svc.mirror_fetch = _http_mirror(settings.mirror_url)
        return svc

    # ------------------------------------------------------------------ state

    @property
    def configured_cpcb(self) -> bool:
        return self.cpcb_client is not None

    @property
    def status(self) -> str:
        if self.snapshot is None:
            return "warming_up"
        return "degraded" if self.errors else "ok"

    def stale(self) -> bool:
        """True when any point's data is older than ``stale_hours`` (or there is no snapshot)."""
        snap = self.snapshot
        if snap is None:
            return True
        oldest = snap.oldest_fetch()
        return oldest is None or self.clock() - oldest > timedelta(hours=self.settings.stale_hours)

    def latest_hour_index(self) -> int | None:
        """The current IST hour if the snapshot covers it, else the nearest valid hour."""
        snap = self.snapshot
        if snap is None:
            return None
        valid = snap.valid_hours()
        if not valid:
            return None
        now = self.clock().astimezone(IST)
        past = [i for i in valid if snap.times[i] <= now]
        return past[-1] if past else valid[0]

    # ------------------------------------------------------------------ scheduling

    def _budget_used(self, now: datetime) -> int:
        while self._usage and now - self._usage[0][0] > timedelta(hours=24):
            self._usage.popleft()
        return sum(n for _, n in self._usage)

    def _budget_left(self, now: datetime) -> int:
        return self.settings.daily_location_budget - self._budget_used(now)

    def retry_delay(self) -> timedelta:
        minutes = self.settings.retry_minutes * 2 ** max(0, self.failures - 1)
        return timedelta(minutes=min(minutes, self.settings.fetch_hours * 60))

    def next_grid_attempt_at(self) -> datetime | None:
        """When the refresher will next call Open-Meteo (None: no points or no client)."""
        if not self.points or self.grid_client is None:
            return None
        full = (
            self.last_full_at + timedelta(hours=self.settings.fetch_hours)
            if self.last_full_at is not None
            else None
        )
        retry = None
        if self.failures and self.last_grid_attempt_at is not None:
            retry = self.last_grid_attempt_at + self.retry_delay()
        if full is None:
            return retry  # never fetched: due now, or after the back-off of a failed attempt
        if retry is None:
            return full
        return retry if self.failed.any() else max(full, retry)

    def grid_plan(self) -> np.ndarray | None:
        """Global indices of the points to fetch now, or None if nothing is due."""
        if not self.points or self.grid_client is None:
            return None
        now = self.clock()
        if (
            self.failures
            and self.last_grid_attempt_at is not None
            and now - self.last_grid_attempt_at < self.retry_delay()
        ):
            return None  # back off after a failed attempt
        if self.last_full_at is None or now - self.last_full_at >= timedelta(
            hours=self.settings.fetch_hours
        ):
            return np.arange(len(self.points))
        if self.failed.any():
            return np.flatnonzero(self.failed)
        return None

    def grid_due(self) -> bool:
        return self.grid_plan() is not None

    def _cpcb_due(self, now: datetime) -> bool:
        last = self.stations_fetched_at
        return last is None or now - last >= timedelta(minutes=self.settings.refresh_minutes - 1)

    # ------------------------------------------------------------------ refresh

    def refresh(self, grid: bool = True) -> bool:
        """Single-flight refresh; ``grid=True`` forces a full grid refresh. Returns True if new
        grid data arrived (the snapshot was replaced)."""
        plan = np.arange(len(self.points)) if grid else None
        return self._single_flight(lambda: self._refresh(plan, cpcb_now=True))

    def refresh_if_due(self) -> bool:
        """What the background refresher runs: the due grid points (if any) and CPCB if due."""

        def run() -> bool:
            now = self.clock()
            plan = self.grid_plan()
            adopted = False
            # Between scheduled attempts (including a long retry back-off), poll the published copy
            # while our data is old: it is cheap and does not touch the shared IP's quota.
            if plan is None and self._mirror_poll_due(now):
                adopted = self._adopt_mirror(now, [])
                if adopted:
                    self.save_cache()
            replaced = self._refresh(plan, cpcb_now=self._cpcb_due(now))
            if adopted:
                self.save_state()
            return adopted or replaced

        return self._single_flight(run)

    def _data_old(self, now: datetime) -> bool:
        snap = self.snapshot
        oldest = snap.oldest_fetch() if snap is not None else None
        return (
            oldest is None
            or bool(self.failed.any())
            or now - oldest > timedelta(hours=self.settings.fetch_hours)
        )

    def _mirror_poll_due(self, now: datetime) -> bool:
        if self.mirror_fetch is None or not self._data_old(now):
            return False
        last = self.last_mirror_check
        return last is None or now - last >= MIRROR_POLL

    def _single_flight(self, fn: Callable[[], bool]) -> bool:
        if not self._lock.acquire(blocking=False):
            with self._lock:  # wait for the refresh in flight, then use its result
                return False
        try:
            return fn()
        finally:
            self._lock.release()

    def _refresh(self, plan: np.ndarray | None, cpcb_now: bool = True) -> bool:
        errors: list[str] = []
        replaced = False
        now = self.clock()
        self.last_attempt_at = now
        if plan is not None and self.points and self._adopt_mirror(now, errors):
            replaced = True  # the published copy is fresh: no need to spend the shared IP's quota
        elif plan is not None and self.grid_client is not None and self.points:
            replaced = self._refresh_grid(plan, now, errors)
        elif plan is not None and not self.points:
            errors.append("no sampling points loaded")
        elif self.failures or self.failed.any():
            errors.extend(e for e in self.errors if e.startswith("open-meteo"))
        if self.cpcb_client is not None:
            if cpcb_now:
                try:
                    self.stations = self.cpcb_client.fetch()
                    self.stations_fetched_at = now
                except Exception as e:
                    key = self.settings.datagov_api_key or "\x00"
                    errors.append(f"cpcb: {type(e).__name__}: {str(e).replace(key, '***')}")
            else:
                errors.extend(e for e in self.errors if e.startswith("cpcb"))
        self.errors = errors
        if replaced:
            self.save_cache()
        if plan is not None:
            self.save_state()
        log.info("air refresh: status=%s replaced=%s errors=%s", self.status, replaced, errors)
        return replaced

    def _adopt_mirror(self, now: datetime, errors: list[str]) -> bool:
        """Use the published snapshot if it is fresh and newer than ours. True when adopted."""
        if self.mirror_fetch is None:
            return False
        self.last_mirror_check = now
        try:
            blob = self.mirror_fetch()
            if not blob:
                return False
            snap = decode_snapshot(blob)
        except Exception as e:  # a missing or broken mirror only means: fetch ourselves
            log.warning("air mirror unavailable: %s", type(e).__name__)
            return False
        if not _same_points(snap, self.points):
            log.warning("air mirror ignored: it was built for a different points file")
            return False
        oldest = snap.oldest_fetch()
        if oldest is None or now - oldest > timedelta(hours=self.settings.fetch_hours):
            return False  # too old to count as a refresh; Open-Meteo is tried next
        ours = self.snapshot.oldest_fetch() if self.snapshot is not None else None
        if ours is not None and oldest <= ours:
            return False
        self.snapshot = snap
        self.failed = np.zeros(len(self.points), dtype=bool)
        self.failures = 0
        self.last_grid_attempt_at = now
        self.last_full_at = oldest  # next refresh is due when this data turns fetch_hours old
        log.info("air snapshot adopted from the published mirror (%s)", oldest.isoformat())
        return True

    def _refresh_grid(self, plan: np.ndarray, now: datetime, errors: list[str]) -> bool:
        assert self.grid_client is not None
        n_all = len(self.points)
        full = len(plan) == n_all
        self.last_grid_attempt_at = now
        left = max(0, self._budget_left(now))
        deferred = plan[left:]
        plan = plan[:left]
        if len(deferred):
            errors.append(
                f"open-meteo: daily budget of {self.settings.daily_location_budget} calls reached;"
                f" {len(deferred)} of {len(deferred) + len(plan)} points deferred"
            )
        failed_now = np.zeros(n_all, dtype=bool)
        failed_now[deferred] = True
        replaced = False
        got_any = False
        if len(plan):
            try:
                data = self.grid_client.fetch(
                    [(self.points[i].lat, self.points[i].lon) for i in plan],
                    labels=[int(i) for i in plan],
                )
                self._usage.append((now, data.locations or len(plan)))
                if data.ok.shape != (len(plan),):
                    raise ValueError(f"expected {len(plan)} points, got {data.ok.shape}")
                errors.extend(f"open-meteo: {e}" for e in data.errors)
                failed_now[plan[data.failed_mask()]] = True
                if data.times and data.ok.any():
                    self.snapshot = merge_snapshot(self.snapshot, self.points, plan, data, now)
                    replaced = got_any = True
                elif not data.errors:
                    errors.append("open-meteo: no point returned any data")
                    failed_now[plan] = True
            except Exception as e:  # keep the last good data whatever went wrong
                log.exception("open-meteo refresh failed")
                if not any(t == now for t, _ in self._usage):
                    self._usage.append((now, len(plan)))
                errors.append(f"open-meteo: {type(e).__name__}: {e}")
                failed_now[plan] = True
        if full:
            self.failed = failed_now
            if got_any:
                self.last_full_at = now
        else:
            self.failed[plan] = False
            self.failed |= failed_now
        if failed_now.any() or not got_any:
            self.failures += 1
            ranges = format_ranges(index_ranges(np.flatnonzero(self.failed)))
            nxt = self.next_grid_attempt_at()
            errors.append(
                f"open-meteo: {int(self.failed.sum())} of {n_all} points not refreshed"
                + (
                    f" (points {', '.join(ranges[:8])}{', …' if len(ranges) > 8 else ''})"
                    if ranges
                    else ""
                )
                + "; they keep their previous data"
                + (f"; next try {nxt.isoformat(timespec='minutes')}" if nxt else "")
            )
        else:
            self.failures = 0
        return replaced

    # ------------------------------------------------------------------ background refresher

    def next_wake_s(self) -> float:
        """Seconds until the refresher should wake: its interval, or sooner for a due retry."""
        wait = self.settings.refresh_minutes * 60.0
        nxt = self.next_grid_attempt_at()
        if nxt is not None and self.failures:
            wait = min(wait, max(60.0, (nxt - self.clock()).total_seconds() + 1))
        if self.mirror_fetch is not None and self._data_old(self.clock()):
            wait = min(wait, MIRROR_POLL.total_seconds())
        return wait

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()

        def loop() -> None:
            while True:
                try:
                    self.refresh_if_due()
                except Exception:  # never let the thread die
                    log.exception("air refresher iteration failed")
                if self._stop.wait(self.next_wake_s()):
                    return

        self._thread = threading.Thread(target=loop, name="air-refresher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread = None

    # ------------------------------------------------------------------ caches

    def _cache_path(self, name: str = CACHE_FILE) -> Path | None:
        d = self.settings.cache_dir
        return None if d is None else d / name

    @staticmethod
    def _write_atomic(path: Path, data: bytes) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
            tmp.write_bytes(data)
            os.replace(tmp, path)
        except OSError as e:
            log.warning("air cache not written: %s", e)

    def save_cache(self) -> None:
        """Keep the last good snapshot on disk (AIR_CACHE_DIR) and/or in Postgres (AIR_CACHE_DB),
        so a restart (Render's free tier sleeps when idle) serves it at once instead of warming up."""
        snap = self.snapshot
        if snap is None:
            return
        path = self._cache_path()
        if path is None and not self.settings.cache_db:
            return
        blob = encode_snapshot(snap)
        if path is not None:
            self._write_atomic(path, blob)
        if self.settings.cache_db:
            try:
                db_store.save(snap.generated_at, blob)
            except Exception as e:  # the database is a cache here; never fail the refresh
                log.warning("air snapshot not saved to the database: %s", type(e).__name__)

    def state_dict(self) -> dict[str, Any]:
        now = self.clock()
        self._budget_used(now)  # drop entries older than 24 h
        return {
            "version": 1,
            "updated_at": now.isoformat(),
            "n_points": len(self.points),
            "usage": [[t.isoformat(), n] for t, n in self._usage],
            "last_grid_attempt_at": _iso(self.last_grid_attempt_at)
            if self.last_grid_attempt_at
            else None,
            "last_full_at": _iso(self.last_full_at) if self.last_full_at else None,
            "failed": [list(r) for r in index_ranges(np.flatnonzero(self.failed))],
            "failures": self.failures,
            "errors": [e for e in self.errors if e.startswith("open-meteo")],
        }

    def save_state(self) -> None:
        """Persist the call budget and retry schedule (they must survive Render restarts)."""
        path = self._cache_path(STATE_FILE)
        if path is None and not self.settings.cache_db:
            return
        state = self.state_dict()
        text = json.dumps(state)
        if path is not None:
            self._write_atomic(path, text.encode("utf-8"))
        if self.settings.cache_db:
            try:
                db_store.save_state(self.clock(), text)
            except Exception as e:
                log.warning("air refresh state not saved to the database: %s", type(e).__name__)

    def apply_state(self, state: dict[str, Any]) -> bool:
        """Restore a saved state. Ignored (False) if it was saved for another points file."""
        if not isinstance(state, dict) or state.get("n_points") != len(self.points):
            return False
        now = self.clock()
        usage = deque[tuple[datetime, int]]()
        for item in state.get("usage") or []:
            t = _parse_dt(item[0]) if isinstance(item, list) and len(item) == 2 else None
            if t is not None and isinstance(item[1], int) and now - t <= timedelta(hours=24):
                usage.append((t, item[1]))
        failed = np.zeros(len(self.points), dtype=bool)
        for r in state.get("failed") or []:
            if isinstance(r, list) and len(r) == 2:
                failed[max(0, int(r[0])) : int(r[1]) + 1] = True
        self._usage = usage
        self.failed = failed
        self.last_grid_attempt_at = _parse_dt(state.get("last_grid_attempt_at"))
        self.last_full_at = _parse_dt(state.get("last_full_at"))
        self.failures = int(state.get("failures") or 0)
        self.errors = [str(e) for e in state.get("errors") or [] if str(e).startswith("open-meteo")]
        return True

    def _load_states(self) -> list[dict[str, Any]]:
        texts: list[str] = []
        path = self._cache_path(STATE_FILE)
        if path is not None and path.is_file():
            try:
                texts.append(path.read_text(encoding="utf-8"))
            except OSError as e:
                log.warning("air refresh state ignored: %s", e)
        if self.settings.cache_db:
            try:
                row = db_store.load_state()
                if row is not None:
                    texts.append(row)
            except Exception as e:
                log.warning("air refresh state not read from the database: %s", type(e).__name__)
        states = []
        for t in texts:
            try:
                s = json.loads(t)
            except ValueError:
                continue
            if isinstance(s, dict):
                states.append(s)
        return states

    def load_cache(self) -> None:
        candidates: list[tuple[str, bytes]] = []
        path = self._cache_path()
        if path is not None and path.is_file():
            try:
                candidates.append((str(path), path.read_bytes()))
            except OSError as e:
                log.warning("air cache ignored: %s", e)
        if self.settings.cache_db:
            try:
                row = db_store.load()
                if row is not None:
                    candidates.append(("database", row))
            except Exception as e:
                log.warning("air snapshot not read from the database: %s", type(e).__name__)
        best: Snapshot | None = None
        for source, blob in candidates:
            try:
                snap = decode_snapshot(blob)
            except (OSError, KeyError, ValueError) as e:
                log.warning("air cache from %s ignored: %s", source, e)
                continue
            if best is None or snap.generated_at > best.generated_at:
                best = snap
                log.info("air snapshot loaded from %s (%s)", source, snap.generated_at.isoformat())
        if best is not None and self.points and not _same_points(best, self.points):
            log.warning("air snapshot ignored: it was built for another points file")
            best = None
        if best is not None:
            self.snapshot = best
        states = sorted(self._load_states(), key=lambda s: str(s.get("updated_at", "")))
        if states and self.apply_state(states[-1]):
            return
        if best is not None:  # no saved state: schedule from the data itself
            self.last_full_at = best.oldest_fetch()

    # ------------------------------------------------------------------ payloads

    def _refresh_meta(self, snap: Snapshot) -> dict[str, Any]:
        now = self.clock()
        nxt = self.next_grid_attempt_at()
        return {
            "stale_points": int(snap.stale_mask(now, self.settings.stale_hours).sum()),
            "points_with_data": int(np.count_nonzero(snap.ok)),
            "failed_points": int(self.failed.sum()),
            "failed_ranges": format_ranges(index_ranges(np.flatnonzero(self.failed))),
            "last_attempt_at": _iso(self.last_grid_attempt_at)
            if self.last_grid_attempt_at
            else None,
            "next_attempt_at": _iso(nxt) if nxt else None,
            "calls_last_24h": self._budget_used(now),
            "daily_call_budget": self.settings.daily_location_budget,
        }

    def _meta(self, snap: Snapshot, i: int | None = None) -> dict[str, Any]:
        """Freshness for the whole grid (``i`` None: the *oldest* point's fetch time) or for one
        point (its own fetch time)."""
        if i is None:
            oldest = snap.oldest_fetch()
            generated = _iso(oldest) if oldest else _iso(snap.generated_at)
            stale = self.stale()
        else:
            generated = _iso_ts(float(snap.fetched[i])) or _iso(snap.generated_at)
            stale = bool(snap.stale_mask(self.clock(), self.settings.stale_hours)[i])
        return {
            "generated_at": generated,
            "latest_fetched_at": _iso(snap.generated_at),
            "status": self.status,
            "stale": stale,
            "errors": list(self.errors),
            "refresh": self._refresh_meta(snap),
        }

    def _cell(
        self, snap: Snapshot, i: int, h: int
    ) -> tuple[int | None, naqi.Category | None, str | None]:
        v = snap.naqi[i, h]
        if math.isnan(v):
            return None, None, None
        p = int(snap.prominent[i, h])
        return int(v), naqi.category(float(v)), snap.pollutants[p] if p >= 0 else None

    def grid_payload(self, hour_index: int | None = None) -> dict[str, Any]:
        snap = self.snapshot
        assert snap is not None
        h = self.latest_hour_index() if hour_index is None else hour_index
        if h is None:
            h = 0
        cached = snap._grid_cache.get(h)
        if cached is None:
            items = []
            for i, p in enumerate(snap.points):
                value, cat, prominent = self._cell(snap, i, h)
                item: dict[str, Any] = {
                    "lat": p.lat,
                    "lon": p.lon,
                    "name": p.name,
                    "naqi": value,
                    "category": cat.key if cat else None,
                    "prominent": prominent,
                }
                for k, nd in DECIMALS.items():
                    item[k] = _round(snap.conc[k][i, h], nd)
                item["fetched_at"] = _iso_ts(float(snap.fetched[i]))
                items.append(item)
            cached = {"hour": _iso(snap.times[h]), "points": items}
            snap._grid_cache[h] = cached
        stale = snap.stale_mask(self.clock(), self.settings.stale_hours)
        points = [{**item, "stale": bool(stale[i])} for i, item in enumerate(cached["points"])]
        return {
            "provenance": "modelled",
            "model": MODEL,
            "resolution_deg": RESOLUTION_DEG,
            "attribution": openmeteo.ATTRIBUTION,
            "units": UNITS,
            "values_note": (
                "Pollutant values are hourly model concentrations at `hour`; naqi uses the CPCB "
                "24 h (8 h for O3, CO) averaging over the preceding hours. `generated_at` is when "
                "the oldest point was fetched; each point has its own `fetched_at` and `stale`."
            ),
            **self._meta(snap),
            "latest_hour": self._latest_iso(),
            "hours": [_iso(snap.times[i]) for i in snap.valid_hours()],
            "hour": cached["hour"],
            "points": points,
        }

    def _latest_iso(self) -> str | None:
        snap, h = self.snapshot, self.latest_hour_index()
        return None if snap is None or h is None else _iso(snap.times[h])

    def nearest_station(self, lat: float, lon: float) -> tuple[cpcb.Station, float] | None:
        if not self.stations:
            return None
        d = haversine_km(
            lat,
            lon,
            np.array([s.lat for s in self.stations]),
            np.array([s.lon for s in self.stations]),
        )
        i = int(np.argmin(d))
        return (self.stations[i], float(d[i])) if d[i] <= MEASURED_RADIUS_KM else None

    def at_payload(self, lat: float, lon: float) -> dict[str, Any]:
        snap = self.snapshot
        assert snap is not None
        dist = haversine_km(lat, lon, snap.lat, snap.lon)
        # Nearest point that has data at all.
        dist = np.where(snap.ok, dist, np.inf)
        i = int(np.argmin(dist))
        h = self.latest_hour_index()
        notes = [
            "Modelled values come from the CAMS global model at about 45 km resolution. They are "
            "not a measurement, miss street-level hotspots, and are not the CPCB official AQI.",
        ]
        modelled: dict[str, Any] | None = None
        forecast: list[dict[str, Any]] = []
        cat = None
        if h is not None and np.isfinite(dist[i]):
            value, cat, prominent = self._cell(snap, i, h)
            modelled = {
                "naqi": value,
                "category": cat.key if cat else None,
                "category_label": cat.label if cat else None,
                "colour": cat.colour if cat else None,
                "prominent": prominent,
                "pollutants": {k: _round(snap.conc[k][i, h], nd) for k, nd in DECIMALS.items()},
                "units": UNITS,
                "hour": _iso(snap.times[h]),
                "grid_point": {
                    "lat": snap.points[i].lat,
                    "lon": snap.points[i].lon,
                    "name": snap.points[i].name,
                },
                "distance_km": round(float(dist[i]), 1),
                "fetched_at": _iso_ts(float(snap.fetched[i])),
                "stale": bool(snap.stale_mask(self.clock(), self.settings.stale_hours)[i]),
                "provenance": "modelled",
            }
            if modelled["stale"]:
                notes.append(
                    "The model data for this point could not be refreshed recently; it is from "
                    f"{modelled['fetched_at']}."
                )
            if value is None:
                notes.append("Not enough model hours yet to compute the NAQI at this hour.")
            for hh in range(h + 1, min(h + 1 + FORECAST_HOURS, len(snap.times))):
                fv, fcat, _ = self._cell(snap, i, hh)
                forecast.append(
                    {
                        "hour": _iso(snap.times[hh]),
                        "naqi": fv,
                        "category": fcat.key if fcat else None,
                    }
                )
            while forecast and forecast[-1]["naqi"] is None:
                forecast.pop()  # past the end of this point's series: no forecast, not a gap
        measured = None
        if self.configured_cpcb:
            near = self.nearest_station(lat, lon)
            if near is None:
                notes.append(
                    f"No CPCB station with current data within {MEASURED_RADIUS_KM:.0f} km."
                )
            else:
                st, d = near
                measured = {**st.as_dict(), "distance_km": round(d, 1)}
                notes.append(
                    "Measured values are CPCB-reported per-pollutant sub-indices (inferred: "
                    "data.gov.in does not state the unit), shown as published; the maximum is "
                    "not the official station AQI."
                )
        else:
            notes.append("Measured CPCB station data is not configured on this server.")
        attribution = [openmeteo.ATTRIBUTION]
        if measured is not None:
            attribution.append(cpcb.ATTRIBUTION)
        return {
            "point": {"lat": lat, "lon": lon},
            "modelled": modelled,
            "forecast": forecast,
            # The real horizon: how far ahead the forecast for this point reaches (at most 48 h).
            "forecast_hours": len(forecast),
            "forecast_until": forecast[-1]["hour"] if forecast else None,
            "measured": measured,
            "advice": advice(cat),
            "attribution": attribution,
            **self._meta(snap, i if modelled is not None else None),
            "latest_hour": self._latest_iso(),
            "notes": notes,
        }

    def stations_payload(self) -> dict[str, Any]:
        return {
            "configured": self.configured_cpcb,
            "provenance": "measured",
            "fetched_at": _iso(self.stations_fetched_at) if self.stations_fetched_at else None,
            "values_are": cpcb.VALUE_KIND,
            "attribution": cpcb.ATTRIBUTION if self.configured_cpcb else None,
            "items": [s.as_dict() for s in self.stations or []],
        }


_service: AirService | None = None
_service_lock = threading.Lock()


def get_air_service() -> AirService:
    """Process-wide service (FastAPI dependency; tests override it)."""
    global _service
    with _service_lock:
        if _service is None:
            from decibreath.air.settings import load_settings

            _service = AirService.from_settings(load_settings())
        return _service
