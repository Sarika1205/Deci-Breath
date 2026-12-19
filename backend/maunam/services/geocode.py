"""Nominatim geocoding, used for CPCB station names at ingest and for address search at runtime.

Nominatim's usage policy: ≤1 request/second, identify the app, cache results. We do all three.

With GEOCODER=stub (CI and end-to-end tests only; refused in production) nothing leaves the
machine: answers come from a small fixed list of Chennai places.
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


# Deterministic answers for GEOCODER=stub. The first entry is the e2e contract's home address.
STUB_PLACES: tuple[Place, ...] = (
    Place(lat=13.0418, lon=80.2337, label="T. Nagar, Chennai, Tamil Nadu"),
    Place(lat=13.0012, lon=80.2565, label="Adyar, Chennai, Tamil Nadu"),
)
STUB_REVERSE_LABEL = "Stub Road, Chennai"


def _stub_search(
    query: str, viewbox: tuple[float, float, float, float] | None, limit: int
) -> list[Place]:
    if not query.strip():
        return []
    if viewbox is None:
        return list(STUB_PLACES[:limit])
    west, south, east, north = viewbox
    inside = [p for p in STUB_PLACES if west <= p.lon <= east and south <= p.lat <= north]
    if not inside:  # another city: answer with its centre so the flow still works
        inside = [Place(lat=(south + north) / 2, lon=(west + east) / 2, label="Stub Place")]
    return inside[:limit]


def _is_stub() -> bool:
    return get_settings().geocoder == "stub"


def search(
    query: str, *, viewbox: tuple[float, float, float, float] | None = None, limit: int = 5
) -> list[Place]:
    if _is_stub():
        return _stub_search(query, viewbox, limit)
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
    if _is_stub():
        return STUB_REVERSE_LABEL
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
