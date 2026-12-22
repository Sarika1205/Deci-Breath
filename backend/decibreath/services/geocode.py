"""Address search and place names for India, with a fallback chain.

Runtime order for search: Nominatim (best, language-aware) -> Photon (komoot's public OSM
geocoder) -> Open-Meteo geocoding (GeoNames place names, keyless; a different network from the
OSM services, so it still answers when a host's IP range is blocked by both) -> the caller's own
fallback (the API route offers town/district centres from the India registry). Open-Meteo knows
place names only (no streets, no reverse lookup), so reverse naming stops at Photon.

Usage policies (https://operations.osmfoundation.org/policies/nominatim/, Photon's fair use and
Open-Meteo's free non-commercial tier):
we identify the app in the User-Agent (name + project URL, see ``Settings.http_user_agent``),
keep to at most one request a second per provider, and cache answers. A provider that fails
(error status, block page, timeout, bad JSON) is skipped for ``BREAKER_S`` seconds, so a blocked
or overloaded service costs one slow request per window, not one per keystroke, and is not
hammered while it is down.

With GEOCODER=stub (CI and end-to-end tests only; refused in production) nothing leaves the
machine: answers come from a small fixed list of Chennai places.
"""

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

from decibreath.config import get_settings
from decibreath.ingest.http import client
from decibreath.services.cache import cache_get, cache_set

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Place:
    lat: float
    lon: float
    label: str


class GeocodeUnavailableError(RuntimeError):
    """Every address provider failed or is cooling down; the reason never includes the query."""


# Interface languages we pass on to Nominatim, so names come back in the reader's script where
# OSM has one (English is always the fallback).
LANGS = ("en", "hi", "ta", "kn")
# A person is waiting on these calls (search box, "use my location"): fail fast, never hang.
RUNTIME_TIMEOUT_S = 8.0
# India's box (west, south, east, north), for providers that cannot filter by country.
INDIA_BBOX = (68.0, 6.5, 97.5, 37.2)

# Seconds a failed provider is skipped before we try it again.
BREAKER_S = 300.0
# Cache lifetimes (seconds). A miss is kept briefly: OSM is edited all the time, and an empty
# answer may come from a fallback that knows less than the primary.
SEARCH_HIT_TTL = 7 * 24 * 3600
REVERSE_HIT_TTL = 30 * 24 * 3600
FALLBACK_HIT_TTL = 24 * 3600  # answered by a fallback: ask the primary again tomorrow
MISS_TTL = 15 * 60

NOMINATIM = "nominatim"
PHOTON = "photon"
OPENMETEO = "open-meteo"
_MIN_INTERVAL = {NOMINATIM: 1.05, PHOTON: 1.0, OPENMETEO: 1.0}

_lock = threading.Lock()
_last_call: dict[str, float] = {}
_down_until: dict[str, float] = {}


def _throttle(provider: str = NOMINATIM) -> None:
    with _lock:
        wait = _MIN_INTERVAL.get(provider, 1.0) - (time.monotonic() - _last_call.get(provider, 0.0))
        if wait > 0:
            time.sleep(wait)
        _last_call[provider] = time.monotonic()


def provider_available(provider: str) -> bool:
    return time.monotonic() >= _down_until.get(provider, 0.0)


def _trip(provider: str, exc: Exception) -> None:
    _down_until[provider] = time.monotonic() + BREAKER_S
    # Log only the reason, never the query or the point (both are personal data).
    reason = (
        f"HTTP {exc.response.status_code}"
        if isinstance(exc, httpx.HTTPStatusError)
        else type(exc).__name__
    )
    log.warning("geocoder %s failed (%s); skipping it for %.0f s", provider, reason, BREAKER_S)


def reset_breakers() -> None:
    """Forget failures (tests, and an operator who knows the upstream is back)."""
    _down_until.clear()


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


def _accept_language(lang: str | None) -> str:
    return f"{lang},en" if lang in LANGS and lang != "en" else "en"


def _get_json(provider: str, url: str, params: dict[str, Any], timeout: float) -> Any:
    _throttle(provider)
    with client(timeout=timeout) as c:
        r = c.get(url, params=params)
        r.raise_for_status()
        return r.json()  # a block page (HTML) raises ValueError here


# ---- Nominatim ----


def _nominatim_search(
    q: str,
    viewbox: tuple[float, float, float, float] | None,
    limit: int,
    accept: str,
    timeout: float,
) -> list[Place]:
    params: dict[str, Any] = {
        "q": q,
        "format": "jsonv2",
        "limit": limit,
        "countrycodes": "in",
        "addressdetails": 0,
        "accept-language": accept,
    }
    if viewbox:
        params["viewbox"] = ",".join(str(v) for v in viewbox)
        params["bounded"] = 1
    body = _get_json(NOMINATIM, f"{get_settings().nominatim_url}/search", params, timeout)
    if not isinstance(body, list):
        raise ValueError("unexpected Nominatim answer")
    return [Place(lat=float(p["lat"]), lon=float(p["lon"]), label=p["display_name"]) for p in body]


def _nominatim_reverse(lat: float, lon: float, accept: str, timeout: float) -> list[str]:
    body = _get_json(
        NOMINATIM,
        f"{get_settings().nominatim_url}/reverse",
        {
            "lat": f"{lat:.5f}",
            "lon": f"{lon:.5f}",
            "format": "jsonv2",
            "zoom": 16,
            "addressdetails": 1,
            "accept-language": accept,
        },
        timeout,
    )
    addr = body.get("address") if isinstance(body, dict) else None
    return label_parts(addr) if isinstance(addr, dict) else []


# ---- Photon (GeoJSON; no country filter, so we pass India's box and keep countrycode IN) ----


def _photon_features(body: Any) -> list[dict[str, Any]]:
    if not isinstance(body, dict) or not isinstance(body.get("features"), list):
        raise ValueError("unexpected Photon answer")
    out = []
    for f in body["features"]:
        props = f.get("properties") or {}
        if str(props.get("countrycode", "")).upper() == "IN":
            out.append(f)
    return out


def _photon_address(props: dict[str, Any]) -> dict[str, Any]:
    """Photon properties in Nominatim's address vocabulary, for ``label_parts``."""
    road = props.get("street") or (props.get("name") if props.get("osm_key") == "highway" else None)
    return {
        "road": road,
        "neighbourhood": props.get("locality"),
        "suburb": props.get("district"),
        "city": props.get("city"),
        "county": props.get("county"),
        "state": props.get("state"),
    }


def _photon_label(props: dict[str, Any]) -> str:
    street = " ".join(str(props[k]) for k in ("housenumber", "street") if props.get(k))
    parts: list[str] = []
    for value in (
        props.get("name"),
        street,
        props.get("locality"),
        props.get("district"),
        props.get("city"),
        props.get("county"),
        props.get("state"),
        props.get("postcode"),
        props.get("country"),
    ):
        text = str(value).strip() if value else ""
        if text and text not in parts:
            parts.append(text)
    return ", ".join(parts)


def _photon_search(
    q: str, viewbox: tuple[float, float, float, float] | None, limit: int, timeout: float
) -> list[Place]:
    url = get_settings().photon_url
    if not url:
        raise GeocodeUnavailableError("photon disabled")
    params: dict[str, Any] = {
        "q": q,
        "lang": "en",
        "limit": limit,
        "bbox": ",".join(str(v) for v in (viewbox or INDIA_BBOX)),
    }
    places: list[Place] = []
    for f in _photon_features(_get_json(PHOTON, f"{url}/api", params, timeout)):
        lon, lat = f["geometry"]["coordinates"][:2]
        label = _photon_label(f.get("properties") or {})
        if label:
            places.append(Place(lat=float(lat), lon=float(lon), label=label))
    return places[:limit]


def _photon_reverse(lat: float, lon: float, timeout: float) -> list[str]:
    url = get_settings().photon_url
    if not url:
        raise GeocodeUnavailableError("photon disabled")
    params = {"lat": f"{lat:.5f}", "lon": f"{lon:.5f}", "lang": "en", "limit": 1}
    for f in _photon_features(_get_json(PHOTON, f"{url}/reverse", params, timeout)):
        parts = label_parts(_photon_address(f.get("properties") or {}))
        if parts:
            return parts
    return []


# ---- Open-Meteo geocoding (GeoNames place names; search only, India only) ----


def _openmeteo_label(r: dict[str, Any]) -> str:
    parts: list[str] = []
    for value in (r.get("name"), r.get("admin2"), r.get("admin1")):
        text = str(value).strip() if value else ""
        if text and text not in parts:
            parts.append(text)
    return ", ".join(parts)


def _openmeteo_query(
    url: str,
    q: str,
    viewbox: tuple[float, float, float, float] | None,
    limit: int,
    timeout: float,
) -> list[Place]:
    # Ask for more than we need when a box will filter the answer down.
    count = min(max(limit * 4, 10), 50) if viewbox else limit
    params: dict[str, Any] = {"name": q, "count": count, "language": "en", "countryCode": "IN"}
    body = _get_json(OPENMETEO, f"{url}/v1/search", params, timeout)
    if not isinstance(body, dict):
        raise ValueError("unexpected Open-Meteo answer")
    results = body.get("results")  # absent when nothing matches
    if results is None:
        return []
    if not isinstance(results, list):
        raise ValueError("unexpected Open-Meteo answer")
    places: list[Place] = []
    for r in results:
        if str(r.get("country_code", "")).upper() != "IN":
            continue
        lat, lon = float(r["latitude"]), float(r["longitude"])
        if viewbox:
            west, south, east, north = viewbox
            if not (west <= lon <= east and south <= lat <= north):
                continue
        label = _openmeteo_label(r)
        if label:
            places.append(Place(lat=lat, lon=lon, label=label))
    return places[:limit]


def _openmeteo_search(
    q: str, viewbox: tuple[float, float, float, float] | None, limit: int, timeout: float
) -> list[Place]:
    url = get_settings().openmeteo_geocode_url
    if not url:
        raise GeocodeUnavailableError("open-meteo geocoding disabled")
    places = _openmeteo_query(url, q, viewbox, limit, timeout)
    # It matches place names, not addresses: "Koramangala, Bengaluru" finds nothing, so retry
    # with the first part alone.
    head = q.split(",")[0].strip()
    if not places and head and head != q:
        places = _openmeteo_query(url, head, viewbox, limit, timeout)
    return places


def _chain[T](
    steps: list[tuple[str, Callable[[], T]]], empty: Callable[[T], bool]
) -> tuple[T, str]:
    """First non-empty answer in order; an empty answer is kept if nothing better comes.

    Raises GeocodeUnavailableError only when every provider failed or was cooling down.
    """
    answer: tuple[T, str] | None = None
    for name, call in steps:
        if not provider_available(name):
            continue
        try:
            result = call()
        except GeocodeUnavailableError:
            continue
        except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError) as exc:
            _trip(name, exc)
            continue
        if not empty(result):
            return result, name
        if answer is None:
            answer = (result, name)
    if answer is None:
        raise GeocodeUnavailableError("all address providers failed or are cooling down")
    return answer


def search(
    query: str,
    *,
    viewbox: tuple[float, float, float, float] | None = None,
    limit: int = 5,
    lang: str | None = None,
    timeout: float = RUNTIME_TIMEOUT_S,
) -> list[Place]:
    """Places in India matching ``query`` (empty list: nobody knows it).

    Raises GeocodeUnavailableError when no provider could answer.
    """
    if _is_stub():
        return _stub_search(query, viewbox, limit)
    q = " ".join(query.split())
    accept = _accept_language(lang)
    box = ",".join(str(v) for v in viewbox) if viewbox else "-"
    cache_key = f"geo3:{accept}:{box}:{limit}:{q.casefold()}"
    cached = cache_get(cache_key)
    if isinstance(cached, list):
        return [Place(**p) for p in cached]
    places, provider = _chain(
        [
            (NOMINATIM, lambda: _nominatim_search(q, viewbox, limit, accept, timeout)),
            (PHOTON, lambda: _photon_search(q, viewbox, limit, timeout)),
            (OPENMETEO, lambda: _openmeteo_search(q, viewbox, limit, timeout)),
        ],
        empty=lambda found: not found,
    )
    ttl = MISS_TTL if not places else SEARCH_HIT_TTL if provider == NOMINATIM else FALLBACK_HIT_TTL
    cache_set(cache_key, [p.__dict__ for p in places], ttl=ttl)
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
    """Short human place name ("Velachery, Chennai"; "Main Road, Kumily, Idukki") or None.

    None also when every provider is down: a name is a nicety, so this never raises for that.
    """
    if _is_stub():
        return STUB_REVERSE_LABEL
    accept = _accept_language(lang)
    key = f"rev3:{accept}:{lat:.4f},{lon:.4f}"
    cached = cache_get(key)
    if not isinstance(cached, list):
        try:
            cached, provider = _chain(
                [
                    (NOMINATIM, lambda: _nominatim_reverse(lat, lon, accept, RUNTIME_TIMEOUT_S)),
                    (PHOTON, lambda: _photon_reverse(lat, lon, RUNTIME_TIMEOUT_S)),
                ],
                empty=lambda parts: not parts,
            )
        except GeocodeUnavailableError:
            return None
        ttl = (
            MISS_TTL
            if not cached
            else REVERSE_HIT_TTL
            if provider == NOMINATIM
            else FALLBACK_HIT_TTL
        )
        cache_set(key, cached, ttl=ttl)
    parts = [str(p) for p in cached]
    return ", ".join(parts[:max_parts]) or None
