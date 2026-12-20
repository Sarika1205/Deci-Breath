/** Places anywhere in India: address search (Nominatim, via our API), reverse names, and the
 * device's own location with plain-language failure reasons. Shared by every page that needs a
 * point, so nobody has to tap a map to say where they are. */
import { api } from "./api";

export interface GeoPlace {
  lat: number; lon: number; label: string; accuracy_m?: number;
  /** Set by the server when the address service was down and this is a town/district centre. */
  approximate?: boolean;
}

/** Rough India bounding box (incl. islands); used to reject points clearly outside the country. */
export const INDIA_LIMITS = { west: 68.0, south: 6.5, east: 97.5, north: 37.2 };
export const inIndia = (lat: number, lon: number) =>
  lat >= INDIA_LIMITS.south && lat <= INDIA_LIMITS.north && lon >= INDIA_LIMITS.west && lon <= INDIA_LIMITS.east;

export function searchAddress(q: string, city?: string): Promise<GeoPlace[]> {
  const c = city ? `&city=${encodeURIComponent(city)}` : "";
  return api<GeoPlace[]>(`/geocode?q=${encodeURIComponent(q.trim())}${c}`);
}

export async function reverseName(lat: number, lon: number): Promise<string> {
  try {
    return (await api<GeoPlace>(`/geocode/reverse?lat=${lat.toFixed(5)}&lon=${lon.toFixed(5)}`)).label;
  } catch {
    return `${lat.toFixed(4)}°N, ${lon.toFixed(4)}°E`;
  }
}

export type LocateError = "denied" | "unavailable" | "timeout" | "insecure" | "unsupported";

export class LocateFailed extends Error {
  constructor(public reason: LocateError) { super(reason); }
}

/** One GPS/Wi-Fi fix. Rejects with LocateFailed (reason maps to the addr.* message keys). */
export function myPosition(timeoutMs = 15000): Promise<GeolocationCoordinates> {
  return new Promise((resolve, reject) => {
    if (typeof window !== "undefined" && window.isSecureContext === false) return reject(new LocateFailed("insecure"));
    if (!("geolocation" in navigator)) return reject(new LocateFailed("unsupported"));
    navigator.geolocation.getCurrentPosition(
      (p) => resolve(p.coords),
      (e) => reject(new LocateFailed(e.code === 1 ? "denied" : e.code === 3 ? "timeout" : "unavailable")),
      { enableHighAccuracy: true, timeout: timeoutMs, maximumAge: 60000 },
    );
  });
}

/** Device location plus a short readable name. */
export async function locateMe(): Promise<GeoPlace> {
  const c = await myPosition();
  const label = await reverseName(c.latitude, c.longitude);
  return { lat: c.latitude, lon: c.longitude, label, accuracy_m: Math.round(c.accuracy) };
}

/** Shorten Nominatim's long display names: "Shivajinagar, Pune, Maharashtra, 411005, India" -> first 3 parts. */
export const shortLabel = (label: string, parts = 3) =>
  label.split(",").map((s) => s.trim()).filter((s) => s && s !== "India" && !/^\d{6}$/.test(s)).slice(0, parts).join(", ");
