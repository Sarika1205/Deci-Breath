"""Air-quality entries for ``/sources``, with their live state taken from the air service.

The noise datasets live in the database (``data_source``, loaded at ingest). The air layer is
fetched at runtime, so its entries are built here from the running service: the snapshot time,
the status, how many points returned data, and whether the measured CPCB layer is configured.
Nothing here calls an upstream API.
"""

from typing import Any

import numpy as np

from decibreath.air import cpcb, openmeteo, standards
from decibreath.air.service import MEASURED_RADIUS_KM, MODEL, RESOLUTION_DEG, AirService

CC_BY = ("CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/")
GODL = (
    "Government Open Data License – India",
    "https://data.gov.in/government-open-data-license-india",
)
ODBL = ("ODbL 1.0", "https://opendatacommons.org/licenses/odbl/1-0/")
GOVT = ("Government of India publication", None)


def _iso(value: Any) -> str | None:
    return None if value is None else value.isoformat()


def model_entry(service: AirService) -> dict[str, Any]:
    snap = service.snapshot
    n_total = len(service.points)
    n_named = sum(1 for p in service.points if p.name)
    if snap is None:
        status = "warming-up"
    elif service.stale():
        status = "stale"
    elif service.status == "degraded":
        status = "degraded"
    else:
        status = "live"
    with_data = None if snap is None else int(np.count_nonzero(snap.ok))
    fetch_h = service.settings.fetch_hours
    return {
        "id": "cams-openmeteo-air",
        "kind": "air",
        "name": "CAMS global atmospheric composition forecasts (PM2.5, PM10, NO2, O3, SO2, CO)",
        "publisher": "Copernicus Atmosphere Monitoring Service (ECMWF), via the Open-Meteo "
        "Air Quality API",
        "url": "https://open-meteo.com/en/docs/air-quality-api",
        "licence": CC_BY[0],
        "licence_url": CC_BY[1],
        "provenance": "modelled",
        "status": status,
        "notes": (
            "A computer model, not a measurement. About 45 km per grid cell, so it misses "
            "street-level hotspots. We compute the AQI ourselves from CPCB's 2014 breakpoints; "
            "it is not the official CPCB AQI. Contains modified Copernicus Atmosphere Monitoring "
            "Service information."
        ),
        "retrieved_at": _iso(snap.generated_at if snap else None),
        "record_count": with_data,
        "coverage": (
            f"All of India: {n_total - n_named} grid points every 0.5° plus {n_named} city "
            f"centres; model grid about {RESOLUTION_DEG:g}° (~45 km)"
        ),
        "updates": f"Fetched every {fetch_h:g} h (CAMS runs twice a day); forecast up to 48 h",
        "live": {
            "status": status,
            "service_status": service.status,
            "stale": service.stale(),
            "generated_at": _iso(snap.generated_at if snap else None),
            "latest_hour": service._latest_iso(),
            "last_attempt_at": _iso(service.last_attempt_at),
            "points_total": n_total,
            "points_with_data": with_data,
            "model": MODEL,
            "errors": len(service.errors),
        },
        "attribution": openmeteo.ATTRIBUTION,
    }


def cpcb_entry(service: AirService) -> dict[str, Any]:
    configured = service.configured_cpcb
    if not configured:
        status = "not-configured"
    elif any(e.startswith("cpcb") for e in service.errors):
        status = "error"
    elif service.stations is None:
        status = "warming-up"
    else:
        status = "live"
    return {
        "id": "cpcb-aqi-realtime",
        "kind": "air",
        "name": "Real-time Air Quality Index from various locations (CPCB CAAQMS stations)",
        "publisher": "Central Pollution Control Board, via data.gov.in",
        "url": "https://www.data.gov.in/resource/real-time-air-quality-index-various-locations",
        "licence": GODL[0],
        "licence_url": GODL[1],
        "provenance": "official",
        "status": status,
        "notes": (
            "Needs a free data.gov.in API key on the server. It is not enabled, so no measured "
            "station values are shown anywhere in the app."
            if not configured
            else "Hourly per-pollutant values reported by CPCB stations, shown as published "
            f"next to the model when a station is within {MEASURED_RADIUS_KM:g} km. The unit is "
            "not documented by data.gov.in; the highest value is not the official station AQI."
        ),
        "retrieved_at": _iso(service.stations_fetched_at),
        "record_count": None if service.stations is None else len(service.stations),
        "coverage": "Cities with a CPCB continuous monitoring station (no rural coverage)",
        "updates": "Hourly at source; refreshed every "
        f"{service.settings.refresh_minutes} min when enabled",
        "live": {"status": status, "configured": configured, "api": cpcb.URL},
        "attribution": cpcb.ATTRIBUTION if configured else None,
    }


def _reference(
    id_: str,
    kind: str,
    name: str,
    publisher: str,
    url: str,
    licence: tuple[str, str | None],
    notes: str,
    coverage: str,
    updates: str,
    status: str = "reference",
    provenance: str = "official",
) -> dict[str, Any]:
    return {
        "id": id_,
        "kind": kind,
        "name": name,
        "publisher": publisher,
        "url": url,
        "licence": licence[0],
        "licence_url": licence[1],
        "provenance": provenance,
        "status": status,
        "notes": notes,
        "retrieved_at": None,
        "record_count": None,
        "coverage": coverage,
        "updates": updates,
    }


def static_entries() -> list[dict[str, Any]]:
    """Standards and services we rely on that are not datasets in the database."""
    return [
        _reference(
            "naqi-2014",
            "standard",
            "National Air Quality Index (NAQI): categories, breakpoints, health statements",
            "Central Pollution Control Board / MoEF&CC, 17 October 2014",
            standards.NAQI_URL,
            GOVT,
            "Turns concentrations into the 0–500 AQI and its six categories. Our method choices "
            "(joining the bands, the Severe upper end, the 6-of-8-hour rule) are in "
            "docs/air-quality.md.",
            "All of India",
            "Fixed since 2014",
        ),
        _reference(
            "naaqs-2009",
            "standard",
            standards.NAAQS_INSTRUMENT,
            "Central Pollution Control Board / MoEF&CC",
            standards.NAAQS_URL,
            GOVT,
            "Legal limits for outdoor air. Shown for reference; a modelled value is not a "
            "legal measurement, so we never say a place breaks these limits.",
            "All of India",
            "Fixed since 2009",
        ),
        _reference(
            "noise-rules-2000",
            "standard",
            "Noise Pollution (Regulation and Control) Rules, 2000 — Schedule (ambient noise limits)",
            "Ministry of Environment, Forest and Climate Change",
            "https://cpcb.nic.in/noise-pollution/",
            GOVT,
            "Day and night limits per zone. We compare measured noise with them only in "
            "Chennai and Bengaluru, where we know the zone of each street.",
            "All of India (zones known to us only in Chennai and Bengaluru)",
            "Fixed since 2000",
        ),
        _reference(
            "geoboundaries-india",
            "base",
            "geoBoundaries India outline (ADM0), sourced from DataMeet India",
            "geoBoundaries (William & Mary geoLab) / DataMeet",
            "https://www.geoboundaries.org/",
            ("CC BY 2.5 IN", "https://creativecommons.org/licenses/by/2.5/in/"),
            "Used once, offline, to choose which air sampling points fall on land. Never shown.",
            "India",
            "Used once (data/air/points.json)",
            status="verified",
        ),
        _reference(
            "nominatim",
            "service",
            "Nominatim address search (OpenStreetMap)",
            "OpenStreetMap Foundation",
            "https://nominatim.org/",
            ODBL,
            "Turns an address or landmark you type into a map point, and a point into a place "
            "name. At most one request a second, cached.",
            "All of India",
            "Live (OpenStreetMap is edited continuously)",
            status="in-use",
        ),
        _reference(
            "photon",
            "service",
            "Photon address search (komoot, OpenStreetMap data)",
            "komoot",
            "https://photon.komoot.io/",
            ODBL,
            "Backup address search, used only when Nominatim fails. India results only, at most "
            "one request a second, cached.",
            "All of India",
            "Live (OpenStreetMap is edited continuously)",
            status="in-use",
        ),
        _reference(
            "open-meteo-geocoding",
            "service",
            "Open-Meteo geocoding (GeoNames place names)",
            "Open-Meteo",
            "https://open-meteo.com/en/docs/geocoding-api",
            CC_BY,
            "Last-resort place-name search, used only when Nominatim and Photon both fail. "
            "Towns and localities only, India results only, at most one request a second, cached.",
            "All of India",
            "Live",
            status="in-use",
        ),
        _reference(
            "osrm-foot",
            "service",
            "Walking routes (OSRM on OpenStreetMap data)",
            "FOSSGIS e.V. (routing.openstreetmap.de)",
            "https://routing.openstreetmap.de/about.html",
            ODBL,
            "Candidate walking routes for Quiet routes; we score them with measured noise.",
            "All of India",
            "Live",
            status="in-use",
        ),
        _reference(
            "openfreemap",
            "service",
            "OpenFreeMap base map tiles (OpenMapTiles schema, OpenStreetMap data)",
            "OpenFreeMap",
            "https://openfreemap.org/",
            ODBL,
            "The background map. Map data © OpenStreetMap contributors.",
            "Worldwide",
            "Weekly at source",
            status="in-use",
        ),
    ]


def air_entries(service: AirService) -> list[dict[str, Any]]:
    return [model_entry(service), cpcb_entry(service)]
