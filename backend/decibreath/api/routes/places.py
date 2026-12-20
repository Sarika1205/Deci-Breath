"""India-wide places and measured noise cells, read from the committed `data/india` artifacts.

Read-only and database-free. Every level here is a crowd measurement (NoiseCapture phones,
uncalibrated). Zoning is unknown outside the modelled cities, so no legal limit is assessed.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import threading
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse


# Same as decibreath.india.registry.fold (a test keeps them equal). Copied rather than imported:
# registry pulls in pandas, which the web process must not load (tests/test_ops_imports.py).
def fold(text: str) -> str:
    """Case- and diacritic-insensitive form used for ids and search."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


router = APIRouter(prefix="/places", tags=["places"])

DEFAULT_DATA = Path(__file__).resolve().parents[4] / "data" / "india"
CACHE_CONTROL = "public, max-age=3600, stale-while-revalidate=86400"
INDIA_LAT = (6.0, 38.0)
INDIA_LON = (68.0, 98.0)
NEAR_M = 300.0
MAX_NEAR = 5
# A point is matched to the place whose nearest measured cell (or centroid) is closest, within
# this radius. The registry has no district boundaries, only where people recorded, so a box
# test misses towns at the edge of the data and mislabels points inside a big box.
PLACE_RADIUS_M = 25_000.0
MATCH_RULE = "nearest measured cell or centroid within 25 km"
TIERS = ("modelled", "measured", "sparse")
ZONE_NOTE = "Zone unknown, legal limit not assessed."


def data_dir() -> Path:
    return Path(os.environ.get("DECIBREATH_INDIA_DATA") or DEFAULT_DATA)


@dataclass
class Store:
    root: Path
    places: list[dict[str, Any]]
    by_id: dict[str, dict[str, Any]]
    search_keys: dict[str, str]
    source: dict[str, Any]
    etag: str
    _cells: dict[str, tuple[dict[str, Any], str]] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _all: list[list[Any]] | None = None
    _index: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None

    def cells(self, place_id: str) -> tuple[dict[str, Any], str]:
        """Cell document of one place and its weak ETag, loaded on first use."""
        with self._lock:
            hit = self._cells.get(place_id)
            if hit is None:
                raw = (self.root / "cells" / f"{place_id}.json").read_bytes()
                hit = (json.loads(raw), _weak(self.etag.encode() + raw))
                self._cells[place_id] = hit
            return hit

    def all_rows(self) -> list[list[Any]]:
        """Every measured cell in India (rows as in the cell files), loaded once."""
        if self._all is None:
            rows: list[list[Any]] = []
            for p in self.places:
                rows.extend(self.cells(p["id"])[0]["rows"])
            self._all = rows
        return self._all

    def index(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """(lat, lon, place index) of every measured cell and every place centroid."""
        if self._index is None:
            lat: list[float] = []
            lon: list[float] = []
            owner: list[int] = []
            for k, p in enumerate(self.places):
                pts = [(r[1], r[0]) for r in self.cells(p["id"])[0]["rows"]]
                pts.append((p["centroid"][1], p["centroid"][0]))
                for la, lo in pts:
                    lat.append(float(la))
                    lon.append(float(lo))
                    owner.append(k)
            self._index = (np.asarray(lat), np.asarray(lon), np.asarray(owner, dtype=np.int64))
        return self._index


_lock = threading.Lock()
_stores: dict[Path, Store] = {}


def _weak(raw: bytes) -> str:
    return f'W/"{hashlib.sha256(raw).hexdigest()[:20]}"'


def get_store() -> Store:
    root = data_dir().resolve()
    with _lock:
        store = _stores.get(root)
        if store is None:
            store = _load(root)
            _stores[root] = store
        return store


def _load(root: Path) -> Store:
    try:
        raw = (root / "places.json").read_bytes()
        source = json.loads((root / "SOURCE.json").read_text("utf-8"))
    except OSError as e:
        raise HTTPException(503, "India noise data is not available on this server.") from e
    doc = json.loads(raw)
    places: list[dict[str, Any]] = doc["places"]
    keys = {
        p["id"]: fold(
            " | ".join([p["name"], p.get("name_local") or "", p["state"], *p.get("aliases", [])])
        )
        for p in places
    }
    return Store(
        root=root,
        places=places,
        by_id={p["id"]: p for p in places},
        search_keys=keys,
        source=source,
        etag=_weak(raw),
    )


def _cached(request: Request, body: Any, etag: str) -> Response:
    headers = {"ETag": etag, "Cache-Control": CACHE_CONTROL}
    match = request.headers.get("if-none-match", "")
    if etag in {t.strip() for t in match.split(",")} or match.strip() == "*":
        return Response(status_code=304, headers=headers)
    return JSONResponse(body, headers=headers)


def _snapshot(store: Store) -> dict[str, Any]:
    s = store.source
    return {
        "source": s.get("url"),
        "sha256": s.get("sha256"),
        "last_modified": s.get("last_modified"),
        "retrieved_at": s.get("retrieved_at"),
        "licence": s.get("licence"),
    }


def _not_found(place_id: str) -> HTTPException:
    return HTTPException(404, f"No place with id '{place_id}'.")


@router.get("")
def list_places(
    request: Request,
    q: str | None = Query(None, max_length=100),
    tier: str | None = Query(None, pattern="^(modelled|measured|sparse)$"),
    state: str | None = Query(None, max_length=100),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> Response:
    """Places with noise data. `q` matches name, local name, aliases and state, ignoring case
    and diacritics; name matches rank first, then places with more tracks."""
    store = get_store()
    items = store.places
    if tier:
        items = [p for p in items if p["tier"] == tier]
    if state:
        st = fold(state.strip())
        items = [p for p in items if fold(p["state"]) == st]
    if q and q.strip():
        needle = fold(q.strip())
        items = [p for p in items if needle in store.search_keys[p["id"]]]

        def rank(p: dict[str, Any]) -> tuple[int, int, str]:
            names = [fold(p["name"]), *(fold(a) for a in p.get("aliases", []))]
            starts = any(n.startswith(needle) for n in names)
            return (0 if starts else 1, -p["stats"]["tracks"], p["id"])

        items = sorted(items, key=rank)
    else:
        items = sorted(items, key=lambda p: (-p["stats"]["tracks"], p["id"]))
    body = {"items": items[offset : offset + limit], "total": len(items)}
    return _cached(request, body, store.etag)


def _check_india(lat: float, lon: float) -> None:
    if not (INDIA_LAT[0] <= lat <= INDIA_LAT[1] and INDIA_LON[0] <= lon <= INDIA_LON[1]):
        raise HTTPException(
            422,
            f"Point is outside India coverage (latitude {INDIA_LAT[0]:g}–{INDIA_LAT[1]:g} N, "
            f"longitude {INDIA_LON[0]:g}–{INDIA_LON[1]:g} E).",
        )


def _contains(bbox: list[float], lat: float, lon: float, pad_deg: tuple[float, float]) -> bool:
    w, s, e, n = bbox
    return w - pad_deg[0] <= lon <= e + pad_deg[0] and s - pad_deg[1] <= lat <= n + pad_deg[1]


def _distance_m(lat: float, lon: float, lats: np.ndarray, lons: np.ndarray) -> np.ndarray:
    r = 6_371_008.8
    p1, p2 = math.radians(lat), np.radians(lats)
    dphi = p2 - p1
    dl = np.radians(lons) - math.radians(lon)
    a = np.sin(dphi / 2) ** 2 + math.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return np.asarray(2 * r * np.arcsin(np.sqrt(a)), dtype=float)


def match_place(lat: float, lon: float) -> dict[str, Any] | None:
    """The place whose measurements are nearest the point, within 25 km, or None.

    Returns a copy of the place with `match` = {distance_m, rule}: the distance from the point
    to that place's nearest measured cell (or its centroid). It says where the nearest
    recordings are, not which district the point lies in (the data has no boundaries).
    """
    store = get_store()
    if not store.places:
        return None
    lats, lons, owner = store.index()
    dist = _distance_m(lat, lon, lats, lons)
    k = int(np.argmin(dist))
    best = float(dist[k])
    if best > PLACE_RADIUS_M:
        return None
    # Ties (same distance to two places' cells) go to the smaller, more specific place.
    tied = {int(i) for i in owner[np.flatnonzero(dist <= best + 1e-6)]}
    place = min((store.places[i] for i in tied), key=lambda p: (_bbox_area(p), p["id"]))
    return {**place, "match": {"distance_m": round(best), "rule": MATCH_RULE}}


def nearby(lat: float, lon: float) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """The nearest place with measurements (see `match_place`) and measured cells within 300 m.

    Shared by `/places/at` and the address report. Raises HTTPException(503) if the India data
    directory is missing on this server.
    """
    store = get_store()
    place = match_place(lat, lon)
    # Cells can lie just outside a place's p1–p99 box, so search boxes padded by 300 m.
    pad = (NEAR_M / (111_320.0 * max(math.cos(math.radians(lat)), 0.01)), NEAR_M / 111_320.0)
    near: list[tuple[float, str, list[Any]]] = []
    for p in store.places:
        if not _contains(p["bbox"], lat, lon, pad):
            continue
        doc, _ = store.cells(p["id"])
        rows = doc["rows"]
        if not rows:
            continue
        arr = np.asarray([[r[0], r[1]] for r in rows], dtype=float)
        dist = _distance_m(lat, lon, arr[:, 1], arr[:, 0])
        for k in np.flatnonzero(dist <= NEAR_M):
            near.append((float(dist[k]), p["id"], rows[int(k)]))
    near.sort(key=lambda t: (t[0], t[1]))
    columns = ["lon", "lat", "laeq_day", "laeq_night", "n_tracks_day", "n_tracks_night"]
    cells = [
        {
            **dict(zip(columns, row, strict=True)),
            "place_id": pid,
            "distance_m": round(d, 1),
            "provenance": "crowd",
            "basis": "measured",
        }
        for d, pid, row in near[:MAX_NEAR]
    ]
    return place, cells


def attribution() -> str | None:
    """NoiseCapture attribution line for the committed India snapshot."""
    attr = get_store().source.get("attribution")
    return str(attr) if attr else None


@router.get("/at")
def at_point(
    request: Request,
    lat: float = Query(..., ge=-90, le=90),
    lon: float = Query(..., ge=-180, le=180),
) -> Response:
    """The nearest place with measurements (within 25 km, with `place_distance_m`) and the
    measured cells within 300 m. `place` is null when no place has data within 25 km."""
    _check_india(lat, lon)
    store = get_store()
    place, cells = nearby(lat, lon)
    body = {
        "place": place,
        "nearest_cells": cells,
        "tier": place["tier"] if place else None,
        "place_distance_m": place["match"]["distance_m"] if place else None,
        "zone": "unknown",
        "note": _note(place, cells),
        "attribution": store.source.get("attribution"),
    }
    return _cached(request, body, store.etag)


def _bbox_area(p: dict[str, Any]) -> float:
    w, s, e, n = p["bbox"]
    return float((e - w) * (n - s))


def _note(place: dict[str, Any] | None, cells: list[dict[str, Any]]) -> str:
    if not cells:
        base = "No phone measurements within 300 m. Help measure here."
        if place and place["tier"] == "sparse":
            base += f" {place['name']} has thin data overall."
        return base
    n = len(cells)
    nearest = cells[0]["distance_m"]
    lead = (
        f"{n} measured 150 m cell{'s' if n != 1 else ''} within 300 m (nearest {nearest:.0f} m). "
        "Crowd phone measurements, not calibrated; levels only."
    )
    if place and place["tier"] == "sparse":
        lead += " Thin data, help measure."
    return f"{lead} {ZONE_NOTE}"


@router.get("/{place_id}")
def get_place(request: Request, place_id: str) -> Response:
    store = get_store()
    place = store.by_id.get(place_id)
    if place is None:
        raise _not_found(place_id)
    return _cached(request, place, store.etag)


@router.get("/{place_id}/cells")
def get_cells(request: Request, place_id: str) -> Response:
    """Measured 150 m cells of one place as compact rows. Levels are dB(A), 0.1 dB."""
    store = get_store()
    if place_id not in store.by_id:
        raise _not_found(place_id)
    doc, etag = store.cells(place_id)
    body = {
        "place_id": place_id,
        "columns": doc["columns"],
        "rows": doc["rows"],
        "provenance": "crowd",
        "basis": "measured",
        "zone": "unknown",
        "note": ZONE_NOTE,
        "attribution": store.source.get("attribution"),
        "snapshot": _snapshot(store),
    }
    return _cached(request, body, etag)
