"""CPCB CAAQMS real-time readings via data.gov.in (measured layer; needs DATAGOV_API_KEY).

Resource 3b01bcb8-0b14-4abf-b6f2-c1bfd384ba69, "Real time Air Quality Index from various
locations". It is a rolling snapshot (no history): one row per station and pollutant with
``min_value``, ``max_value`` and ``avg_value``.

What the values are: the dataset is titled an *index*, and the published numbers behave like
per-pollutant NAQI sub-indices, not concentrations. Evidence: CO rows read 20-94 (CO in mg/m³ is
typically 0.3-3; in µg/m³ it would be hundreds or thousands), and every value lies within 0-500.
data.gov.in does not document the unit, so we label them "reported sub-index (inferred)" and never
feed them into our concentration-based NAQI.

Licence: Government Open Data License - India (GODL). Attribute "Source: CPCB via data.gov.in".
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import httpx

from decibreath.air.openmeteo import IST

log = logging.getLogger("decibreath.air.cpcb")

RESOURCE = "3b01bcb8-0b14-4abf-b6f2-c1bfd384ba69"
URL = f"https://api.data.gov.in/resource/{RESOURCE}"
ATTRIBUTION = "Measured: Source: CPCB via data.gov.in (Government Open Data License - India)."
VALUE_KIND = "reported per-pollutant sub-index (inferred from the data; unit not documented)"

POLLUTANT_IDS: dict[str, str] = {
    "PM2.5": "pm25",
    "PM10": "pm10",
    "NO2": "no2",
    "SO2": "so2",
    "CO": "co",
    "OZONE": "o3",
    "NH3": "nh3",
}


@dataclass
class Station:
    station: str
    city: str
    state: str
    lat: float
    lon: float
    last_update: str | None  # ISO 8601 with +05:30
    pollutants: dict[str, dict[str, float | None]] = field(default_factory=dict)

    def max_subindex(self) -> tuple[float | None, str | None]:
        """Largest reported avg value and its pollutant (not an official station AQI)."""
        best: tuple[float | None, str | None] = (None, None)
        for key, v in self.pollutants.items():
            avg = v.get("avg")
            if avg is not None and (best[0] is None or avg > best[0]):
                best = (avg, key)
        return best

    def as_dict(self) -> dict[str, Any]:
        value, prominent = self.max_subindex()
        return {
            "station": self.station,
            "city": self.city,
            "state": self.state,
            "lat": self.lat,
            "lon": self.lon,
            "last_update": self.last_update,
            "provenance": "measured",
            "values_are": VALUE_KIND,
            "pollutants": self.pollutants,
            "max_reported_subindex": value,
            "max_reported_pollutant": prominent,
        }


def _num(v: Any) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None  # "NA", "", None
    return x if x == x else None


def parse_last_update(s: str | None) -> str | None:
    """'20-12-2026 00:00:00' (IST, as published) → '2026-12-20T00:00:00+05:30'."""
    if not s:
        return None
    try:
        return datetime.strptime(s.strip(), "%d-%m-%Y %H:%M:%S").replace(tzinfo=IST).isoformat()
    except ValueError:
        return None


def group_records(records: list[dict[str, Any]]) -> list[Station]:
    stations: dict[tuple[str, str, str], Station] = {}
    for r in records:
        lat, lon = _num(r.get("latitude")), _num(r.get("longitude"))
        key = POLLUTANT_IDS.get(str(r.get("pollutant_id", "")).strip().upper())
        if lat is None or lon is None or key is None:
            continue
        name = str(r.get("station", "")).strip()
        sid = (name, str(r.get("latitude")), str(r.get("longitude")))
        st = stations.get(sid)
        if st is None:
            st = stations[sid] = Station(
                station=name,
                city=str(r.get("city", "")).strip(),
                state=str(r.get("state", "")).strip(),
                lat=lat,
                lon=lon,
                last_update=parse_last_update(r.get("last_update")),
            )
        st.pollutants[key] = {
            "min": _num(r.get("min_value")),
            "max": _num(r.get("max_value")),
            "avg": _num(r.get("avg_value")),
        }
    return list(stations.values())


class CpcbClient:
    def __init__(
        self,
        api_key: str,
        http: httpx.Client | None = None,
        *,
        page_size: int = 1000,
        max_pages: int = 20,
    ) -> None:
        self.api_key = api_key
        self.http = http or httpx.Client(timeout=httpx.Timeout(30.0, connect=10.0))
        self.page_size = page_size
        self.max_pages = max_pages

    def fetch(self) -> list[Station]:
        records: list[dict[str, Any]] = []
        offset = 0
        for _ in range(self.max_pages):
            r = self.http.get(
                URL,
                params={
                    "api-key": self.api_key,
                    "format": "json",
                    "limit": self.page_size,
                    "offset": offset,
                },
            )
            if r.status_code != 200:
                # Never log the URL: it carries the key.
                raise httpx.HTTPStatusError(
                    f"data.gov.in HTTP {r.status_code}", request=r.request, response=r
                )
            body = r.json()
            page = body.get("records") or []
            records.extend(page)
            offset += len(page)
            total = int(body.get("total") or 0)
            if not page or offset >= total:
                break
        stations = group_records(records)
        log.info("cpcb refresh: %d rows, %d stations", len(records), len(stations))
        return stations
