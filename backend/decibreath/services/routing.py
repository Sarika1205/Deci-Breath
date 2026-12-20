"""Walking routes anywhere in India, scored honestly with the noise data we have.

Candidates come from an OSRM foot router (alternatives, plus two detours we construct ourselves
inside the modelled cities). Each candidate is then scored by time-weighted noise exposure:

* inside Chennai and Bengaluru, from the city's modelled noise surface (``basis="modelled"``);
* everywhere else, from measured 150 m crowd cells along the line (``basis="measured"``),
  counting only the stretches that pass through a measured cell. Coverage says how much of the
  route that is, and routes are only compared ("quieter by", "quietest") when both have enough
  coverage to make the comparison mean something.

The public FOSSGIS server (routing.openstreetmap.de) is free for light use: every call is
identified, throttled to one per second per process, and results are cached for six hours.

With ROUTER=stub (CI and end-to-end tests only; refused in production) no request leaves the
machine: candidates are synthetic polylines through the same waypoints, in OSRM's shape."""

import itertools
import math
import threading
import time
from collections.abc import Callable, Sequence
from typing import Any, Literal

import httpx
import numpy as np

from decibreath.config import get_settings
from decibreath.ml.acoustics import exposure_leq
from decibreath.ml.raster import Raster, sample_raster
from decibreath.services.cache import cache_get, cache_set
from decibreath.services.cases import haversine_m

SAMPLE_EVERY_M = 25.0
LOUD_DB = 65.0
WALK_MS = 1.33
MAX_WALK_M = 25_000.0  # straight-line limit between the two ends
MIN_WALK_M = 30.0
# A measured cell is 150 m square; a point counts as measured only within 75 m of its centre
# (the half-width), which slightly under-counts at cell corners rather than over-counting.
CELL_MATCH_M = 75.0
# Two routes are compared only when at least this share of each has data.
MIN_COMPARE_COVERAGE = 0.5
MAX_ROUTES = 4
CACHE_TTL_S = 6 * 3600

Basis = Literal["modelled", "measured"]
Sampler = Callable[[np.ndarray, np.ndarray], list[float | None]]

_lock = threading.Lock()
_last_call = 0.0


def _throttle() -> None:
    """At most one router request per second from this process (FOSSGIS: light use only)."""
    global _last_call
    with _lock:
        wait = 1.0 - (time.monotonic() - _last_call)
        if wait > 0:
            time.sleep(wait)
        _last_call = time.monotonic()


def _stub_route(coords: list[tuple[float, float]], zigzag: float = 0.0) -> dict[str, Any]:
    """An OSRM-shaped foot route through `coords`, optionally bent sideways (zigzag, as a
    fraction of each leg's length) so alternatives differ in length."""
    line: list[list[float]] = [[coords[0][0], coords[0][1]]]
    for (lon1, lat1), (lon2, lat2) in itertools.pairwise(coords):
        dx, dy = lon2 - lon1, lat2 - lat1
        for k in range(1, 8):
            t, side = k / 8, zigzag * (1 if k % 2 else -1)
            line.append([lon1 + dx * t - dy * side, lat1 + dy * t + dx * side])
        line.append([lon2, lat2])
    distance = sum(
        haversine_m(lon1, lat1, lon2, lat2)
        for (lon1, lat1), (lon2, lat2) in itertools.pairwise(line)
    )
    return {
        "distance": distance,
        "duration": distance / WALK_MS,
        "geometry": {"type": "LineString", "coordinates": line},
    }


def _stub_osrm(coords: list[tuple[float, float]], alternatives: bool) -> list[dict[str, Any]]:
    routes = [_stub_route(coords)]
    if alternatives:
        routes.append(_stub_route(coords, zigzag=0.15))
    return routes


def _osrm(coords: list[tuple[float, float]], alternatives: bool) -> list[dict[str, Any]]:
    """Foot routes through `coords`; [] when the router finds none. Raises httpx.HTTPError
    when the router is unreachable or answers with a server error."""
    if get_settings().router == "stub":
        return _stub_osrm(coords, alternatives)
    path = ";".join(f"{lon:.5f},{lat:.5f}" for lon, lat in coords)
    url = f"{get_settings().routing_url}/route/v1/foot/{path}"
    params = {
        "overview": "full",
        "geometries": "geojson",
        "alternatives": "3" if alternatives else "false",
    }
    _throttle()
    with httpx.Client(timeout=15, headers={"User-Agent": get_settings().http_user_agent}) as c:
        r = c.get(url, params=params)
        # OSRM answers "no route" (NoRoute, NoSegment, ...) with HTTP 400 and a JSON code.
        if r.status_code == 400:
            try:
                code = r.json().get("code")
            except ValueError:
                code = None
            if code in {"NoRoute", "NoSegment", "NoMatch"}:
                return []
        r.raise_for_status()
        data = r.json()
    if data.get("code") != "Ok":
        return []
    routes: list[dict[str, Any]] = data.get("routes") or []
    return [r for r in routes if r.get("geometry", {}).get("coordinates")]


def _densify(coords: list[list[float]]) -> list[tuple[float, float, float]]:
    """Points every ~25 m along the line, each with the metres it represents."""
    out: list[tuple[float, float, float]] = []
    for (lon1, lat1), (lon2, lat2) in itertools.pairwise(coords):
        d = haversine_m(lon1, lat1, lon2, lat2)
        if d <= 0:
            continue
        n = max(1, math.ceil(d / SAMPLE_EVERY_M))
        for k in range(n):
            t = (k + 0.5) / n
            out.append((lon1 + (lon2 - lon1) * t, lat1 + (lat2 - lat1) * t, d / n))
    return out


def raster_sampler(raster: Raster) -> Sampler:
    def sample(lons: np.ndarray, lats: np.ndarray) -> list[float | None]:
        return [
            sample_raster(raster, float(lon), float(lat))[0]
            for lon, lat in zip(lons, lats, strict=True)
        ]

    return sample


class CellSampler:
    """Nearest measured cell within CELL_MATCH_M of each point (levels for one band).

    `cells` rows are (lon, lat, level_db); rows without a level for the band are dropped."""

    def __init__(self, cells: Sequence[Sequence[float | None]]) -> None:
        rows = [(float(r[0]), float(r[1]), float(r[2])) for r in cells if r[2] is not None]  # type: ignore[arg-type]
        arr = np.asarray(rows, dtype=float).reshape(-1, 3)
        self.lon, self.lat, self.level = arr[:, 0], arr[:, 1], arr[:, 2]
        self.matched: set[int] = set()

    def __call__(self, lons: np.ndarray, lats: np.ndarray) -> list[float | None]:
        out: list[float | None] = [None] * len(lons)
        if len(self.level) == 0 or len(lons) == 0:
            return out
        kx = 111_320.0 * math.cos(math.radians(float(np.mean(lats))))
        ky = 110_574.0
        pad_lon, pad_lat = CELL_MATCH_M / kx, CELL_MATCH_M / ky
        box = (
            (self.lon >= lons.min() - pad_lon)
            & (self.lon <= lons.max() + pad_lon)
            & (self.lat >= lats.min() - pad_lat)
            & (self.lat <= lats.max() + pad_lat)
        )
        idx = np.flatnonzero(box)
        if len(idx) == 0:
            return out
        clon, clat = self.lon[idx], self.lat[idx]
        for start in range(0, len(lons), 256):
            sl = slice(start, start + 256)
            dx = (lons[sl, None] - clon[None, :]) * kx
            dy = (lats[sl, None] - clat[None, :]) * ky
            d2 = dx * dx + dy * dy
            best = np.argmin(d2, axis=1)
            ok = d2[np.arange(len(best)), best] <= CELL_MATCH_M**2
            for j in np.flatnonzero(ok):
                cell = int(idx[best[j]])
                self.matched.add(cell)
                out[start + int(j)] = float(self.level[cell])
        return out


def score(coords: list[list[float]], sampler: Sampler | Raster) -> dict[str, Any]:
    """Exposure along a line: time-weighted Leq over the stretches with data, the share of
    those stretches at or above 65 dB, and coverage (share of length with data)."""
    sample = raster_sampler(sampler) if isinstance(sampler, dict) else sampler
    pts = _densify(coords)
    lons = np.asarray([p[0] for p in pts], dtype=float)
    lats = np.asarray([p[1] for p in pts], dtype=float)
    levels = sample(lons, lats)
    segs, unknown_m, loud_m, total_m = [], 0.0, 0.0, 0.0
    profile: list[float | None] = []
    for (_, _, metres), level in zip(pts, levels, strict=True):
        total_m += metres
        profile.append(None if level is None else round(level, 1))
        if level is None:
            unknown_m += metres
            continue
        segs.append((level, metres / WALK_MS))
        if level >= LOUD_DB:
            loud_m += metres
    known = total_m - unknown_m
    return {
        "exposure_leq_db": round(exposure_leq(segs), 1) if segs else None,
        "loud_share": round(loud_m / known, 2) if known else None,
        "coverage": round(known / total_m, 2) if total_m else 0.0,
        "profile_db": profile[:: max(1, len(profile) // 80)],
    }


def _detours(a: tuple[float, float], b: tuple[float, float]) -> list[tuple[float, float]]:
    """Two waypoints offset perpendicular to the straight line, ±20% of its length."""
    (lon1, lat1), (lon2, lat2) = a, b
    mx, my = (lon1 + lon2) / 2, (lat1 + lat2) / 2
    dx, dy = lon2 - lon1, lat2 - lat1
    return [(mx - dy * 0.2, my + dx * 0.2), (mx + dy * 0.2, my - dx * 0.2)]


def candidates(
    a: tuple[float, float], b: tuple[float, float], *, detours: bool
) -> list[dict[str, Any]]:
    """Router alternatives (cached), plus two constructed detours when asked."""
    key = f"osrm:{get_settings().router}:{int(detours)}:{a[0]:.4f},{a[1]:.4f};{b[0]:.4f},{b[1]:.4f}"
    cached = cache_get(key)
    if cached is not None:
        return list(cached)
    found = _osrm([a, b], alternatives=True)
    if detours and found:
        for wp in _detours(a, b):
            found += _osrm([a, wp, b], alternatives=False)
    slim = [
        {"distance": float(r["distance"]), "geometry": r["geometry"]}
        for r in found
        if r.get("distance") is not None
    ]
    cache_set(key, slim, ttl=CACHE_TTL_S)
    return slim


def rank(scored: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Tag the fastest and (only when there is enough data to say so) the quietest route."""
    if not scored:
        return []
    fastest = min(scored, key=lambda r: r["duration_s"])

    def comparable(r: dict[str, Any]) -> bool:
        return r["exposure_leq_db"] is not None and r["coverage"] >= MIN_COMPARE_COVERAGE

    for r in scored:
        r["extra_minutes"] = round((r["duration_s"] - fastest["duration_s"]) / 60, 1)
        r["comparable"] = comparable(r)
        r["quieter_by_db"] = (
            round(fastest["exposure_leq_db"] - r["exposure_leq_db"], 1)
            if r is not fastest and comparable(r) and comparable(fastest)
            else None
        )
    pool = [r for r in scored if comparable(r)]
    # Exposure first, but a route more than 60% slower than the fastest is never recommended.
    eligible = [r for r in pool if r["duration_s"] <= fastest["duration_s"] * 1.6]
    quietest = (
        min(eligible, key=lambda r: (r["exposure_leq_db"], r["duration_s"]))
        if len(pool) >= 2 and eligible
        else None
    )
    for r in scored:
        r["tags"] = [
            t for t, cond in (("fastest", r is fastest), ("quietest", r is quietest)) if cond
        ]
    ordered = sorted(
        scored,
        key=lambda r: (
            r is not quietest,
            r is not fastest,
            r["exposure_leq_db"] if r["comparable"] else 999.0,
            r["duration_s"],
        ),
    )
    return ordered[:MAX_ROUTES]


def scored_routes(
    found: list[dict[str, Any]], sampler_for: Callable[[], Sampler | Raster], basis: Basis
) -> list[dict[str, Any]]:
    seen: set[int] = set()
    scored = []
    for r in found:
        sig = round(r["distance"] / 20)
        if sig in seen:
            continue
        seen.add(sig)
        sampler = sampler_for()
        s = score(r["geometry"]["coordinates"], sampler)
        extra: dict[str, Any] = {}
        if isinstance(sampler, CellSampler):
            extra["measured_cells"] = len(sampler.matched)
        scored.append(
            {
                "geometry": r["geometry"],
                "distance_m": round(r["distance"]),
                "duration_s": round(r["distance"] / WALK_MS),
                "basis": basis,
                **s,
                **extra,
            }
        )
    return rank(scored)


def quiet_routes(
    a: tuple[float, float], b: tuple[float, float], raster: Raster, band: str
) -> dict[str, Any]:
    """Modelled-city routes, scored on the city's noise surface."""
    found = candidates(a, b, detours=True)
    return {
        "band": band,
        "basis": "modelled",
        "routes": scored_routes(found, lambda: raster, "modelled"),
    }


def measured_routes(
    a: tuple[float, float],
    b: tuple[float, float],
    cells: Sequence[Sequence[float | None]],
    band: str,
) -> dict[str, Any]:
    """Routes anywhere in India, scored only where crowd measurements exist."""
    found = candidates(a, b, detours=False)
    return {
        "band": band,
        "basis": "measured",
        "routes": scored_routes(found, lambda: CellSampler(cells), "measured"),
    }
