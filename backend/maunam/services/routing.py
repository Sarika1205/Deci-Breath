"""Quiet-route finder. Asks an OSRM foot router for alternatives (plus two detours we construct
ourselves), then scores every candidate by time-weighted noise exposure along its length.

With ROUTER=stub (CI and end-to-end tests only; refused in production) no request leaves the
machine: candidates are synthetic polylines through the same waypoints, in OSRM's shape."""

import itertools
import math
from typing import Any

import httpx

from maunam.config import get_settings
from maunam.ml.acoustics import exposure_leq
from maunam.ml.interpolate import Raster, sample_raster
from maunam.services.cache import cache_get, cache_set
from maunam.services.cases import haversine_m

SAMPLE_EVERY_M = 25.0
LOUD_DB = 65.0
WALK_MS = 1.33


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
    if get_settings().router == "stub":
        return _stub_osrm(coords, alternatives)
    path = ";".join(f"{lon:.5f},{lat:.5f}" for lon, lat in coords)
    url = f"{get_settings().routing_url}/route/v1/foot/{path}"
    params = {
        "overview": "full",
        "geometries": "geojson",
        "alternatives": "3" if alternatives else "false",
    }
    with httpx.Client(timeout=15, headers={"User-Agent": get_settings().http_user_agent}) as c:
        r = c.get(url, params=params)
        r.raise_for_status()
        data = r.json()
    if data.get("code") != "Ok":
        return []
    routes: list[dict[str, Any]] = data["routes"]
    return routes


def _densify(coords: list[list[float]]) -> list[tuple[float, float, float]]:
    """Points every ~25 m along the line, each with the metres it represents."""
    out: list[tuple[float, float, float]] = []
    for (lon1, lat1), (lon2, lat2) in itertools.pairwise(coords):
        d = haversine_m(lon1, lat1, lon2, lat2)
        n = max(1, math.ceil(d / SAMPLE_EVERY_M))
        for k in range(n):
            t = (k + 0.5) / n
            out.append((lon1 + (lon2 - lon1) * t, lat1 + (lat2 - lat1) * t, d / n))
    return out


def score(coords: list[list[float]], raster: Raster) -> dict[str, Any]:
    segs, unknown_m, loud_m, total_m = [], 0.0, 0.0, 0.0
    profile: list[float | None] = []
    for lon, lat, metres in _densify(coords):
        level, _ = sample_raster(raster, lon, lat)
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


def quiet_routes(
    a: tuple[float, float], b: tuple[float, float], raster: Raster, band: str
) -> dict[str, Any]:
    key = f"route:{get_settings().router}:{band}:{a[0]:.4f},{a[1]:.4f};{b[0]:.4f},{b[1]:.4f}"
    cached = cache_get(key)
    if cached is not None:
        return dict(cached)
    candidates = _osrm([a, b], alternatives=True)
    for wp in _detours(a, b):
        candidates += _osrm([a, wp, b], alternatives=False)
    seen: set[int] = set()
    scored = []
    for r in candidates:
        sig = round(r["distance"] / 20)
        if sig in seen:
            continue
        seen.add(sig)
        s = score(r["geometry"]["coordinates"], raster)
        scored.append(
            {
                "geometry": r["geometry"],
                "distance_m": round(r["distance"]),
                "duration_s": round(r["distance"] / WALK_MS),
                **s,
            }
        )
    if not scored:
        return {"routes": []}
    fastest = min(scored, key=lambda r: r["duration_s"])
    for r in scored:
        r["extra_minutes"] = round((r["duration_s"] - fastest["duration_s"]) / 60, 1)
        r["quieter_by_db"] = (
            round(fastest["exposure_leq_db"] - r["exposure_leq_db"], 1)
            if r["exposure_leq_db"] is not None and fastest["exposure_leq_db"] is not None
            else None
        )
    # Rank: exposure first, but a route more than 60% longer is never recommended.
    eligible = [
        r
        for r in scored
        if r["duration_s"] <= fastest["duration_s"] * 1.6 and r["exposure_leq_db"] is not None
    ]
    quietest = min(eligible, key=lambda r: r["exposure_leq_db"]) if eligible else fastest
    for r in scored:
        r["tags"] = [
            t for t, cond in (("fastest", r is fastest), ("quietest", r is quietest)) if cond
        ]
    ordered = sorted(
        scored, key=lambda r: (r is not quietest, r is not fastest, r["exposure_leq_db"] or 999)
    )
    result = {"band": band, "routes": ordered[:4]}
    cache_set(key, result, ttl=6 * 3600)
    return result
