"""In-process air-quality cache: one snapshot of the all-India grid, refreshed in the background.

* ``refresh()`` is single-flight: a caller that arrives while a refresh runs waits for it and does
  not start another, so upstream is never called twice at once.
* The last good snapshot is kept on failure (status "degraded", with errors).
* Circuit breaker: if fewer than half the points return data, the snapshot is not replaced.
* Open-Meteo is called at most every ``fetch_hours`` and within a rolling 24 h location budget;
  the refresher wakes every ``refresh_minutes`` (CPCB, if configured, is refreshed on each wake).
* Optional disk cache (``AIR_CACHE_DIR``) so restarts are warm.
"""

import io
import json
import logging
import math
import os
import threading
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from maunam.air import cpcb, db_store, naqi, openmeteo
from maunam.air.naqi import FloatArray, IntArray
from maunam.air.openmeteo import IST, GridData
from maunam.air.points import Point, bundled_points
from maunam.air.settings import AirSettings

log = logging.getLogger("maunam.air")

MODEL = "CAMS global via Open-Meteo"
RESOLUTION_DEG = 0.4
MIN_OK_FRACTION = 0.5
MEASURED_RADIUS_KM = 25.0
FORECAST_HOURS = 48
CACHE_FILE = "air_snapshot.npz"
UNITS = {
    "pm25": "µg/m³",
    "pm10": "µg/m³",
    "no2": "µg/m³",
    "o3": "µg/m³",
    "so2": "µg/m³",
    "co": "mg/m³",
}
DECIMALS = {"pm25": 1, "pm10": 1, "no2": 1, "o3": 1, "so2": 1, "co": 2}


class GridFetcher(Protocol):
    def fetch(
        self, points: Sequence[tuple[float, float]], past_days: int = 1, forecast_days: int = 2
    ) -> GridData: ...


class StationFetcher(Protocol):
    def fetch(self) -> list[cpcb.Station]: ...


@dataclass
class Snapshot:
    generated_at: datetime  # UTC, when the upstream data was fetched
    times: list[datetime]  # hourly, IST
    points: tuple[Point, ...]
    conc: dict[str, FloatArray]  # (n_points, n_hours); CO in mg/m³, the rest µg/m³
    naqi: FloatArray  # (n_points, n_hours), NaN where not computable
    prominent: IntArray  # index into `pollutants`, -1 where not computable
    pollutants: tuple[str, ...]
    ok: np.ndarray  # (n_points,) bool
    _grid_cache: dict[int, dict[str, Any]] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        self.lat = np.array([p.lat for p in self.points])
        self.lon = np.array([p.lon for p in self.points])

    def hour_index(self, hour: datetime) -> int | None:
        for i, t in enumerate(self.times):
            if t == hour:
                return i
        return None

    def valid_hours(self) -> list[int]:
        return [i for i in range(len(self.times)) if not np.all(np.isnan(self.naqi[:, i]))]


def build_snapshot(points: Sequence[Point], data: GridData, generated_at: datetime) -> Snapshot:
    conc = {
        key: (naqi.ug_to_mg(data.values[key]) if key == "co" else data.values[key])
        for key in openmeteo.VARIABLES.values()
    }
    rolled = naqi.rolling_naqi(conc)
    return Snapshot(
        generated_at=generated_at,
        times=list(data.times),
        points=tuple(points),
        conc=conc,
        naqi=rolled.naqi,
        prominent=rolled.prominent,
        pollutants=rolled.pollutants,
        ok=data.ok.copy(),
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
        )


def haversine_km(lat1: float, lon1: float, lat2: Any, lon2: Any) -> Any:
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dp, dl = p2 - p1, np.radians(np.asarray(lon2) - lon1)
    a = np.sin(dp / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return 6371.0088 * 2 * np.arcsin(np.sqrt(a))


def _round(v: float, nd: int) -> float | None:
    return None if math.isnan(v) else round(float(v), nd)


def _iso(t: datetime) -> str:
    return t.isoformat()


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
        self.last_attempt_at: datetime | None = None
        self._grid_failed = False
        self._lock = threading.Lock()
        self._usage: deque[tuple[datetime, int]] = deque()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.load_cache()

    @classmethod
    def from_settings(cls, settings: AirSettings) -> "AirService":
        grid = openmeteo.OpenMeteoClient(
            batch_size=settings.batch_size,
            pause_s=settings.batch_pause_s,
            max_calls=settings.max_calls,
        )
        station = cpcb.CpcbClient(settings.datagov_api_key) if settings.datagov_api_key else None
        return cls(settings, grid, station)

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
        if self.snapshot is None:
            return True
        age = self.clock() - self.snapshot.generated_at
        return age > timedelta(hours=self.settings.stale_hours)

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

    # ------------------------------------------------------------------ refresh

    def _budget_left(self, now: datetime) -> int:
        while self._usage and now - self._usage[0][0] > timedelta(hours=24):
            self._usage.popleft()
        return self.settings.daily_location_budget - sum(n for _, n in self._usage)

    def grid_due(self) -> bool:
        if self.snapshot is None or self._grid_failed:
            return True
        age = self.clock() - self.snapshot.generated_at
        return age >= timedelta(hours=self.settings.fetch_hours)

    def refresh(self, grid: bool = True) -> bool:
        """Single-flight refresh. Returns True if this call replaced the grid snapshot."""
        if not self._lock.acquire(blocking=False):
            with self._lock:  # wait for the refresh in flight, then use its result
                return False
        try:
            return self._refresh(grid)
        finally:
            self._lock.release()

    def refresh_if_due(self) -> bool:
        return self.refresh(grid=self.grid_due())

    def _refresh(self, grid: bool) -> bool:
        errors: list[str] = []
        replaced = False
        now = self.clock()
        self.last_attempt_at = now
        if grid and self.grid_client is not None and self.points:
            n = len(self.points)
            if self._budget_left(now) < n:
                errors.append(f"open-meteo: daily location budget reached; refresh of {n} skipped")
                self._grid_failed = True
            else:
                try:
                    data = self.grid_client.fetch([(p.lat, p.lon) for p in self.points])
                    self._usage.append((now, n))
                    errors.extend(f"open-meteo: {e}" for e in data.errors)
                    if data.ok_fraction < MIN_OK_FRACTION or not data.times:
                        errors.append(
                            f"open-meteo: only {data.ok_fraction:.0%} of points returned data; "
                            "kept the previous snapshot"
                        )
                        self._grid_failed = True
                    else:
                        self.snapshot = build_snapshot(self.points, data, now)
                        self._grid_failed = False
                        replaced = True
                except Exception as e:  # keep the last good snapshot whatever went wrong
                    log.exception("open-meteo refresh failed")
                    errors.append(f"open-meteo: {type(e).__name__}: {e}")
                    self._grid_failed = True
        elif grid and not self.points:
            errors.append("no sampling points loaded")
        elif not grid and self._grid_failed:
            errors.extend(e for e in self.errors if e.startswith("open-meteo"))
        if self.cpcb_client is not None:
            try:
                self.stations = self.cpcb_client.fetch()
                self.stations_fetched_at = now
            except Exception as e:
                key = self.settings.datagov_api_key or "\x00"
                errors.append(f"cpcb: {type(e).__name__}: {str(e).replace(key, '***')}")
        self.errors = errors
        if replaced:
            self.save_cache()
        log.info("air refresh: status=%s replaced=%s errors=%s", self.status, replaced, errors)
        return replaced

    # ------------------------------------------------------------------ background refresher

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
                if self._stop.wait(self.settings.refresh_minutes * 60):
                    return

        self._thread = threading.Thread(target=loop, name="air-refresher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread = None

    # ------------------------------------------------------------------ disk cache

    def _cache_path(self) -> Path | None:
        d = self.settings.cache_dir
        return None if d is None else d / CACHE_FILE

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
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
                tmp.write_bytes(blob)
                os.replace(tmp, path)
            except OSError as e:
                log.warning("air cache not written: %s", e)
        if self.settings.cache_db:
            try:
                db_store.save(snap.generated_at, blob)
            except Exception as e:  # the database is a cache here; never fail the refresh
                log.warning("air snapshot not saved to the database: %s", type(e).__name__)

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
        if best is not None:
            self.snapshot = best

    # ------------------------------------------------------------------ payloads

    def _meta(self, snap: Snapshot) -> dict[str, Any]:
        return {
            "generated_at": _iso(snap.generated_at),
            "status": self.status,
            "stale": self.stale(),
            "errors": list(self.errors),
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
                items.append(item)
            cached = {"hour": _iso(snap.times[h]), "points": items}
            snap._grid_cache[h] = cached
        return {
            "provenance": "modelled",
            "model": MODEL,
            "resolution_deg": RESOLUTION_DEG,
            "attribution": openmeteo.ATTRIBUTION,
            "units": UNITS,
            "values_note": (
                "Pollutant values are hourly model concentrations at `hour`; naqi uses the CPCB "
                "24 h (8 h for O3, CO) averaging over the preceding hours."
            ),
            **self._meta(snap),
            "latest_hour": self._latest_iso(),
            "hours": [_iso(snap.times[i]) for i in snap.valid_hours()],
            **cached,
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
                "provenance": "modelled",
            }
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
            "measured": measured,
            "advice": advice(cat),
            "attribution": attribution,
            **self._meta(snap),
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
            from maunam.air.settings import load_settings

            _service = AirService.from_settings(load_settings())
        return _service
