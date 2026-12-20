"""Cities Deci-Breath models in full. Other CPCB cities appear as station-only context."""

from dataclasses import dataclass


@dataclass(frozen=True)
class CityDef:
    id: str
    name: str
    name_ta: str
    state: str
    cpcb_name: str
    # west, south, east, north
    bbox: tuple[float, float, float, float]
    utm_epsg: int
    # NoiseCapture export files (district names) that overlap the bbox
    noisecapture_files: tuple[str, ...]


CITIES: dict[str, CityDef] = {
    "chennai": CityDef(
        id="chennai",
        name="Chennai",
        name_ta="சென்னை",
        state="Tamil Nadu",
        cpcb_name="Chennai",
        bbox=(80.10, 12.85, 80.33, 13.20),
        utm_epsg=32644,
        noisecapture_files=(
            "India_Tamil Nadu_Chennai.points.geojson",
            "India_Tamil Nadu_Kancheepuram.points.geojson",
            "India_Tamil Nadu_Thiruvallur.points.geojson",
        ),
    ),
    "bengaluru": CityDef(
        id="bengaluru",
        name="Bengaluru",
        name_ta="பெங்களூரு",
        state="Karnataka",
        cpcb_name="Bengaluru",
        bbox=(77.45, 12.83, 77.78, 13.14),
        utm_epsg=32643,
        noisecapture_files=(
            "India_Karnataka_Bangalore.points.geojson",
            "India_Karnataka_Bangalore Rural.points.geojson",
        ),
    ),
}

# CPCB city name -> state, for the national station layer.
CPCB_CITIES = {
    "Bengaluru": "Karnataka",
    "Chennai": "Tamil Nadu",
    "Delhi": "Delhi",
    "Hyderabad": "Telangana",
    "Kolkata": "West Bengal",
    "Lucknow": "Uttar Pradesh",
    "Mumbai": "Maharashtra",
}
