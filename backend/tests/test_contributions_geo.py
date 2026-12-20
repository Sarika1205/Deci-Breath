"""Contributor readings anywhere in India: UTM zone choice, 100 m fuzzing and input rules.

Pure tests (no database). The coordinates are arbitrary test positions, not real readings.
"""

import math
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from decibreath.api.routes.contributions import (
    FUZZ_GRID_M,
    ReadingIn,
    fuzz,
    reading_confidence,
    utm_epsg_for,
)
from decibreath.cities import CITIES

BASE: dict[str, Any] = {
    "lat": 26.85,
    "lon": 80.95,
    "laeq_db": 65.0,
    "lmax_db": 75.0,
    "duration_s": 30,
    "recorded_at": datetime.now(UTC).isoformat(),
    "gps_accuracy_m": 10,
}


@pytest.mark.parametrize(
    ("lon", "lat", "epsg"),
    [
        (68.2, 23.0, 32642),  # Kutch coast
        (72.88, 19.08, 32643),  # Mumbai
        (77.59, 12.97, 32643),  # Bengaluru
        (80.27, 13.08, 32644),  # Chennai
        (88.36, 22.57, 32645),  # Kolkata
        (91.74, 26.14, 32646),  # Guwahati
        (96.5, 28.0, 32647),  # eastern Arunachal Pradesh
        (92.7, 11.6, 32646),  # Port Blair
        (78.0, 6.9, 32644),  # southern bound
        (-0.1, -10.0, 32730),  # southern hemisphere
        (180.0, 0.0, 32660),  # antimeridian edge stays in zone 60
    ],
)
def test_utm_zone_from_longitude(lon: float, lat: float, epsg: int) -> None:
    assert utm_epsg_for(lon, lat) == epsg


def test_modelled_cities_use_the_zone_of_their_centre() -> None:
    # The city grids were chosen per city; the zone formula must agree so a reading lands on
    # the same 100 m squares whether or not the city is looked up.
    for c in CITIES.values():
        w, s, e, n = c.bbox
        assert utm_epsg_for((w + e) / 2, (s + n) / 2) == c.utm_epsg


@pytest.mark.parametrize("bad", [(181.0, 0.0), (0.0, 91.0), (float("nan"), 10.0)])
def test_utm_zone_rejects_impossible_positions(bad: tuple[float, float]) -> None:
    with pytest.raises(ValueError, match="Not a WGS 84 position"):
        utm_epsg_for(*bad)


@pytest.mark.parametrize(
    ("lon", "lat"),
    [(80.95123, 26.85234), (72.8777, 19.0760), (94.123, 27.5), (68.5, 23.2), (92.71, 11.62)],
)
def test_fuzz_moves_at_most_half_a_square_diagonal_anywhere_in_india(
    lon: float, lat: float
) -> None:
    flon, flat = fuzz(lon, lat)
    assert (flon, flat) != (round(lon, 6), round(lat, 6))
    # Metres per degree at this latitude (spherical approximation is fine at this scale).
    dx = (flon - lon) * 111_320 * math.cos(math.radians(lat))
    dy = (flat - lat) * 110_574
    assert math.hypot(dx, dy) <= FUZZ_GRID_M / 2 * math.sqrt(2) + 2


def test_fuzz_is_a_snap_two_nearby_points_share_a_square() -> None:
    a = fuzz(80.95001, 26.85001)
    b = fuzz(80.95002, 26.85002)
    assert a == b
    assert fuzz(*a) == a  # the centre of a square snaps to itself


def test_fuzz_inside_a_city_matches_its_own_grid() -> None:
    chennai = CITIES["chennai"]
    assert fuzz(80.240456, 13.050123) == fuzz(80.240456, 13.050123, chennai.utm_epsg)


def test_gps_reading_needs_an_accuracy() -> None:
    with pytest.raises(ValidationError):
        ReadingIn.model_validate({k: v for k, v in BASE.items() if k != "gps_accuracy_m"})


def test_typed_reading_needs_no_accuracy_and_gets_lower_confidence() -> None:
    typed = ReadingIn.model_validate(
        {**{k: v for k, v in BASE.items() if k != "gps_accuracy_m"}, "location_source": "typed"}
    )
    gps = ReadingIn.model_validate(BASE)
    assert typed.location_source == "typed" and gps.location_source == "gps"
    assert reading_confidence(typed) < reading_confidence(gps) <= 0.6


def test_unknown_location_source_is_rejected() -> None:
    with pytest.raises(ValidationError):
        ReadingIn.model_validate({**BASE, "location_source": "ip"})
