"""OpenStreetMap context via Overpass: sensitive sites, noise sources, roads and land use."""

import logging
import time
from collections.abc import Iterator
from typing import Any

from shapely.geometry import LineString, MultiPolygon, Polygon, mapping
from shapely.ops import polygonize, unary_union

from decibreath.cities import CityDef
from decibreath.config import get_settings
from decibreath.ingest.http import client
from decibreath.legal import ZoneClass

# POI kind -> Overpass selector. "sensitive" kinds create statutory silence zones.
POI_SELECTORS: dict[str, str] = {
    "school": '["amenity"~"^(school|kindergarten)$"]',
    "college": '["amenity"~"^(college|university)$"]',
    "hospital": '["amenity"="hospital"]',
    "court": '["amenity"="courthouse"]',
    "place_of_worship": '["amenity"="place_of_worship"]',
    "market": '["amenity"="marketplace"]',
    "mall": '["shop"="mall"]',
    "bus_station": '["amenity"="bus_station"]',
    "rail_station": '["railway"="station"]',
    "nightlife": '["amenity"~"^(bar|pub|nightclub)$"]',
    "construction": '["landuse"="construction"]',
    "industrial_works": '["man_made"="works"]',
}
SENSITIVE_KINDS = {"school", "college", "hospital", "court"}

MAJOR_HIGHWAYS = "motorway|trunk|primary|secondary|tertiary|motorway_link|trunk_link|primary_link"

LANDUSE_ZONE: dict[str, ZoneClass] = {
    "residential": ZoneClass.residential,
    "commercial": ZoneClass.commercial,
    "retail": ZoneClass.commercial,
    "industrial": ZoneClass.industrial,
}


log = logging.getLogger(__name__)
FALLBACK_OVERPASS = "https://overpass-api.de/api/interpreter"


def _bbox(city: CityDef) -> str:
    w, s, e, n = city.bbox
    return f"{s},{w},{n},{e}"


def _tiles(city: CityDef, n: int = 5) -> Iterator[str]:
    """Split the city bbox into n×n tiles so heavy queries stay under mirror time limits."""
    w, s, e, nn = city.bbox
    dx, dy = (e - w) / n, (nn - s) / n
    for i in range(n):
        for j in range(n):
            yield f"{s + j * dy},{w + i * dx},{s + (j + 1) * dy},{w + (i + 1) * dx}"


def overpass(query: str, attempts: int = 4) -> list[dict[str, Any]]:
    urls = [get_settings().overpass_url, FALLBACK_OVERPASS]
    last: Exception | None = None
    with client(timeout=300) as c:
        for attempt in range(attempts):
            try:
                r = c.post(urls[attempt % len(urls)], data={"data": query})
                r.raise_for_status()
                elements: list[dict[str, Any]] = r.json()["elements"]
                return elements
            except Exception as exc:  # network, 429, 504, malformed JSON
                last = exc
                log.warning("overpass attempt %d failed: %r", attempt + 1, exc)
                time.sleep(20 * (attempt + 1))
    raise RuntimeError("Overpass query failed") from last


def _tiled(city: CityDef, body: str) -> list[dict[str, Any]]:
    """Run `body` (with {bb} placeholder) per tile and de-duplicate elements across tiles."""
    seen: dict[str, dict[str, Any]] = {}
    for i, bb in enumerate(_tiles(city)):
        log.info("overpass tile %d", i + 1)
        for el in overpass(f"[out:json][timeout:150];{body.format(bb=bb)}"):
            seen[f"{el['type']}{el['id']}"] = el
        time.sleep(2)
    return list(seen.values())


def fetch_pois(city: CityDef) -> list[dict[str, Any]]:
    bb = _bbox(city)
    parts = "".join(f"nwr{sel}({bb});" for sel in POI_SELECTORS.values())
    elements = overpass(f"[out:json][timeout:240];({parts});out center tags;")
    features: list[dict[str, Any]] = []
    for el in elements:
        tags = el.get("tags", {})
        kind = classify_poi(tags)
        if kind is None:
            continue
        lat = el.get("lat") or el.get("center", {}).get("lat")
        lon = el.get("lon") or el.get("center", {}).get("lon")
        if lat is None or lon is None:
            continue
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [round(lon, 6), round(lat, 6)]},
                "properties": {
                    "osm": f"{el['type'][0]}{el['id']}",
                    "kind": kind,
                    "name": tags.get("name:en") or tags.get("name"),
                    "sensitive": kind in SENSITIVE_KINDS,
                },
            }
        )
    return features


def classify_poi(tags: dict[str, str]) -> str | None:
    amenity = tags.get("amenity", "")
    if amenity in ("school", "kindergarten"):
        return "school"
    if amenity in ("college", "university"):
        return "college"
    if amenity == "hospital":
        return "hospital"
    if amenity == "courthouse":
        return "court"
    if amenity == "place_of_worship":
        return "place_of_worship"
    if amenity == "marketplace":
        return "market"
    if tags.get("shop") == "mall":
        return "mall"
    if amenity == "bus_station":
        return "bus_station"
    if tags.get("railway") == "station":
        return "rail_station"
    if amenity in ("bar", "pub", "nightclub"):
        return "nightlife"
    if tags.get("landuse") == "construction":
        return "construction"
    if tags.get("man_made") == "works":
        return "industrial_works"
    return None


def fetch_roads(city: CityDef) -> list[dict[str, Any]]:
    elements = _tiled(city, f'way["highway"~"^({MAJOR_HIGHWAYS})$"]({{bb}});out geom tags;')
    features: list[dict[str, Any]] = []
    for el in elements:
        coords = [(round(p["lon"], 6), round(p["lat"], 6)) for p in el.get("geometry", [])]
        if len(coords) < 2:
            continue
        line = LineString(coords).simplify(0.00002)
        tags = el.get("tags", {})
        features.append(
            {
                "type": "Feature",
                "geometry": mapping(line),
                "properties": {
                    "osm": f"w{el['id']}",
                    "highway": tags["highway"].replace("_link", ""),
                    "name": tags.get("name:en") or tags.get("name"),
                },
            }
        )
    return features


def fetch_landuse(city: CityDef) -> list[dict[str, Any]]:
    sel = '["landuse"~"^(residential|commercial|retail|industrial)$"]'
    elements = _tiled(city, f"(way{sel}({{bb}});relation{sel}({{bb}}););out geom tags;")
    features: list[dict[str, Any]] = []
    for el in elements:
        zone = LANDUSE_ZONE.get(el.get("tags", {}).get("landuse", ""))
        if zone is None:
            continue
        geom = _element_polygon(el)
        if geom is None or geom.is_empty:
            continue
        geom = geom.simplify(0.00003)
        if isinstance(geom, Polygon):
            geom = MultiPolygon([geom])
        if not isinstance(geom, MultiPolygon):
            continue
        features.append(
            {
                "type": "Feature",
                "geometry": mapping(geom),
                "properties": {"osm": f"{el['type'][0]}{el['id']}", "zone": zone.value},
            }
        )
    return features


def _element_polygon(el: dict[str, Any]) -> Polygon | MultiPolygon | None:
    if el["type"] == "way":
        pts = [(p["lon"], p["lat"]) for p in el.get("geometry", [])]
        if len(pts) < 4 or pts[0] != pts[-1]:
            return None
        poly = Polygon(pts)
        return poly if poly.is_valid else poly.buffer(0)
    lines = [
        LineString([(p["lon"], p["lat"]) for p in m["geometry"]])
        for m in el.get("members", [])
        if m.get("role") == "outer" and len(m.get("geometry", [])) >= 2
    ]
    polys = list(polygonize(unary_union(lines))) if lines else []
    if not polys:
        return None
    merged = unary_union(polys)
    return merged if isinstance(merged, Polygon | MultiPolygon) else None
