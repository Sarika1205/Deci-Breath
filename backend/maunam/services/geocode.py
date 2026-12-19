"""Nominatim geocoding, used for CPCB station names at ingest and for address search at runtime.

Nominatim's usage policy: ≤1 request/second, identify the app, cache results. We do all three.
"""

import threading
import time
from dataclasses import dataclass
from typing import Any

from maunam.config import get_settings
from maunam.ingest.http import client
from maunam.services.cache import cache_get, cache_set

_lock = threading.Lock()
_last_call = 0.0


@dataclass(frozen=True)
class Place:
    lat: float
    lon: float
    label: str


def _throttle() -> None:
    global _last_call
    with _lock:
        wait = 1.05 - (time.monotonic() - _last_call)
        if wait > 0:
            time.sleep(wait)
        _last_call = time.monotonic()


def search(
    query: str, *, viewbox: tuple[float, float, float, float] | None = None, limit: int = 5
) -> list[Place]:
    params: dict[str, Any] = {
        "q": query,
        "format": "jsonv2",
        "limit": limit,
        "countrycodes": "in",
        "addressdetails": 0,
    }
    if viewbox:
        params["viewbox"] = ",".join(str(v) for v in viewbox)
        params["bounded"] = 1
    cache_key = "geo:" + "|".join(f"{k}={v}" for k, v in sorted(params.items()))
    cached = cache_get(cache_key)
    if cached is not None:
        return [Place(**p) for p in cached]
    _throttle()
    with client(timeout=20) as c:
        r = c.get(f"{get_settings().nominatim_url}/search", params=params)
        r.raise_for_status()
        places = [
            Place(lat=float(p["lat"]), lon=float(p["lon"]), label=p["display_name"])
            for p in r.json()
        ]
    cache_set(cache_key, [p.__dict__ for p in places], ttl=7 * 24 * 3600)
    return places


def reverse_label(lat: float, lon: float) -> str | None:
    """Short human place name ("Velachery, Chennai") for a coordinate, or None."""
    key = f"rev:{lat:.4f},{lon:.4f}"
    cached = cache_get(key)
    if cached is not None:
        return str(cached) if cached else None
    _throttle()
    with client(timeout=20) as c:
        r = c.get(
            f"{get_settings().nominatim_url}/reverse",
            params={"lat": lat, "lon": lon, "format": "jsonv2", "zoom": 16, "addressdetails": 1},
        )
        r.raise_for_status()
        addr = r.json().get("address", {})
    parts = [
        addr.get(k)
        for k in ("road", "neighbourhood", "suburb", "quarter", "city_district")
        if addr.get(k)
    ]
    label = ", ".join(dict.fromkeys(parts[:2])) or None
    cache_set(key, label or "", ttl=30 * 24 * 3600)
    return label
