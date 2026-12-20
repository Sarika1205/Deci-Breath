/** Small pure helpers for the address report page. */
import type { GeoPlace } from "./geo";

export const coordsLabel = (lat: number, lon: number) => `${lat.toFixed(4)}°N, ${lon.toFixed(4)}°E`;

/** Parse ?lat=&lon=&label= into a place; null if either coordinate is missing or not a number. */
export function placeFromParams(params: URLSearchParams): GeoPlace | null {
  const rawLat = params.get("lat")?.trim(), rawLon = params.get("lon")?.trim();
  if (!rawLat || !rawLon) return null;
  const lat = Number(rawLat), lon = Number(rawLon);
  if (!Number.isFinite(lat) || !Number.isFinite(lon)) return null;
  const label = params.get("label")?.trim();
  return { lat, lon, label: label || coordsLabel(lat, lon) };
}

const POLLUTANT_LABELS: Record<string, string> = { pm25: "PM2.5", pm10: "PM10", no2: "NO₂", o3: "O₃", so2: "SO₂", co: "CO", nh3: "NH₃" };

/** Display name of a pollutant id from the air service ("pm25" -> "PM2.5"); unknown ids are upper-cased. */
export const pollutantLabel = (id: string | null | undefined) => (id ? POLLUTANT_LABELS[id.toLowerCase()] ?? id.toUpperCase() : "");
