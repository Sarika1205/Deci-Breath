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


# Interface languages we pass on to Nominatim, so names come back in the reader's script where
# OSM has one (English is always the fallback).
LANGS = ("en", "hi", "ta", "kn")
# A person is waiting on these calls (search box, "use my location"): fail fast, never hang.
RUNTIME_TIMEOUT_S = 8.0


def _accept_language(lang: str | None) -> str:
    return f"{lang},en" if lang in LANGS and lang != "en" else "en"


def search(
    query: str,
    *,
    viewbox: tuple[float, float, float, float] | None = None,
    limit: int = 5,
    lang: str | None = None,
    timeout: float = RUNTIME_TIMEOUT_S,
) -> list[Place]:
    if _is_stub():
        return _stub_search(query, viewbox, limit)
    params: dict[str, Any] = {
        "q": " ".join(query.split()),
        "format": "jsonv2",
        "limit": limit,
        "countrycodes": "in",
        "addressdetails": 0,
        "accept-language": _accept_language(lang),
    }
    if viewbox:
        params["viewbox"] = ",".join(str(v) for v in viewbox)
        params["bounded"] = 1
    cache_key = "geo:" + "|".join(f"{k}={v}" for k, v in sorted(params.items()))
    cached = cache_get(cache_key)
    if cached is not None:
        return [Place(**p) for p in cached]
    _throttle()
    with client(timeout=timeout) as c:
        r = c.get(f"{get_settings().nominatim_url}/search", params=params)
        r.raise_for_status()
        places = [
            Place(lat=float(p["lat"]), lon=float(p["lon"]), label=p["display_name"])
            for p in r.json()
        ]
    cache_set(cache_key, [p.__dict__ for p in places], ttl=7 * 24 * 3600)
    return places


def label_parts(addr: dict[str, Any]) -> list[str]:
    """Road, locality and town from a Nominatim address, for cities and villages alike."""
    groups = (
        ("road", "pedestrian", "residential"),
        ("neighbourhood", "suburb", "quarter", "city_district", "hamlet"),
        ("city", "town", "village", "municipality", "county", "state_district", "state"),
    )
    parts: list[str] = []
    for keys in groups:
        value = next((str(addr[k]).strip() for k in keys if addr.get(k)), "")
        if value and value not in parts:
            parts.append(value)
    return parts


def reverse_label(
    lat: float, lon: float, lang: str | None = None, *, max_parts: int = 3
) -> str | None:
    """Short human place name ("Velachery, Chennai"; "Main Road, Kumily, Idukki") or None."""
    if _is_stub():
        return STUB_REVERSE_LABEL
    accept = _accept_language(lang)
    key = f"rev2:{accept}:{lat:.4f},{lon:.4f}"
    cached = cache_get(key)
    if cached is None:
        _throttle()
        with client(timeout=RUNTIME_TIMEOUT_S) as c:
            r = c.get(
                f"{get_settings().nominatim_url}/reverse",
                params={
                    "lat": f"{lat:.5f}",
                    "lon": f"{lon:.5f}",
                    "format": "jsonv2",
                    "zoom": 16,
                    "addressdetails": 1,
                    "accept-language": accept,
                },
            )
            r.raise_for_status()
            body = r.json()
        addr = body.get("address") if isinstance(body, dict) else None
        cached = label_parts(addr) if isinstance(addr, dict) else []
        cache_set(key, cached, ttl=30 * 24 * 3600)
    parts = [str(p) for p in cached] if isinstance(cached, list) else []
    return ", ".join(parts[:max_parts]) or None
