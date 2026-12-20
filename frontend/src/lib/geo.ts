/** Places anywhere in India: address search (Nominatim, via our API), reverse names, and the
 * device's own location with plain-language failure reasons. Shared by every page that needs a
 * point, so nobody has to tap a map to say where they are. */
import i18n from "i18next";
import { api, ApiError } from "./api";

export interface GeoPlace {
  lat: number; lon: number; label: string; accuracy_m?: number;
  /** Set by the server when the address service was down and this is a town/district centre. */
  approximate?: boolean;
}

/** Rough India bounding box (incl. islands); used to reject points clearly outside the country. */
export const INDIA_LIMITS = { west: 68.0, south: 6.5, east: 97.5, north: 37.2 };
export const inIndia = (lat: number, lon: number) =>
  Number.isFinite(lat) && Number.isFinite(lon) &&
  lat >= INDIA_LIMITS.south && lat <= INDIA_LIMITS.north && lon >= INDIA_LIMITS.west && lon <= INDIA_LIMITS.east;

/** The interface language, so place names come back in the reader's script where OSM has one. */
const lang = () => (i18n.language || "en").slice(0, 2);

export function searchAddress(q: string, city?: string): Promise<GeoPlace[]> {
  const c = city ? `&city=${encodeURIComponent(city)}` : "";
  return api<GeoPlace[]>(`/geocode?q=${encodeURIComponent(q.trim().replace(/\s+/g, " "))}${c}&lang=${lang()}`);
}

/** "13.0418°N, 80.2337°E": what we show when a point has no name (yet). */
export const coordsLabel = (lat: number, lon: number) => `${lat.toFixed(4)}°N, ${lon.toFixed(4)}°E`;

/** A short name for a point. Never throws and never waits more than `timeoutMs`: falls back to coordinates. */
export async function reverseName(lat: number, lon: number, timeoutMs = 6000): Promise<string> {
  const ctl = typeof AbortController === "undefined" ? null : new AbortController();
  const timer = ctl ? setTimeout(() => ctl.abort(), timeoutMs) : null;
  try {
    const r = await api<GeoPlace>(`/geocode/reverse?lat=${lat.toFixed(5)}&lon=${lon.toFixed(5)}&lang=${lang()}`, ctl ? { signal: ctl.signal } : {});
    return typeof r?.label === "string" && r.label.trim() ? r.label : coordsLabel(lat, lon);
  } catch {
    return coordsLabel(lat, lon);
  } finally {
    if (timer) clearTimeout(timer);
  }
}

/** Why we could not locate the device. "outside" = the fix is outside India, where we have no data. */
export type LocateError = "denied" | "unavailable" | "timeout" | "insecure" | "unsupported" | "outside";

export class LocateFailed extends Error {
  constructor(public reason: LocateError) { super(reason); this.name = "LocateFailed"; }
}

function once(opts: PositionOptions): Promise<GeolocationPosition> {
  return new Promise((resolve, reject) => navigator.geolocation.getCurrentPosition(resolve, reject, opts));
}

const reasonOf = (e: unknown): LocateError => {
  const code = (e as GeolocationPositionError | undefined)?.code;
  return code === 1 ? "denied" : code === 3 ? "timeout" : "unavailable";
};

/** One GPS/Wi-Fi fix. Tries the precise fix first; if that times out or fails (indoors, no GPS),
 * accepts a coarser network fix rather than giving up. Rejects with LocateFailed. */
export async function myPosition(timeoutMs = 15000): Promise<GeolocationCoordinates> {
  if (typeof window !== "undefined" && window.isSecureContext === false) throw new LocateFailed("insecure");
  if (typeof navigator === "undefined" || !navigator.geolocation) throw new LocateFailed("unsupported");
  try {
    return (await once({ enableHighAccuracy: true, timeout: timeoutMs, maximumAge: 60000 })).coords;
  } catch (e) {
    const reason = reasonOf(e);
    if (reason === "denied") throw new LocateFailed("denied");
    try {
      return (await once({ enableHighAccuracy: false, timeout: Math.min(timeoutMs, 10000), maximumAge: 300000 })).coords;
    } catch (e2) {
      throw new LocateFailed(reasonOf(e2) === "denied" ? "denied" : reason);
    }
  }
}

/** Device location plus a short readable name. Rejects with LocateFailed("outside") outside India. */
export async function locateMe(): Promise<GeoPlace> {
  const c = await myPosition();
  if (!inIndia(c.latitude, c.longitude)) throw new LocateFailed("outside");
  const label = await reverseName(c.latitude, c.longitude);
  return { lat: c.latitude, lon: c.longitude, label, accuracy_m: Number.isFinite(c.accuracy) ? Math.round(c.accuracy) : undefined };
}

/** i18n key for a "use my location" failure (any error; unknown ones read as "unavailable"). */
export const locateErrorKey = (err: unknown): string => `addr.${err instanceof LocateFailed ? err.reason : "unavailable"}`;

/** i18n key for an address-search failure. Server text is English-only, so it is never shown as is. */
export function searchErrorKey(err: unknown): string {
  if (typeof navigator !== "undefined" && navigator.onLine === false) return "addr.offline";
  if (err instanceof ApiError && err.status === 429) return "addr.busy";
  if (err instanceof ApiError && err.status === 422) return "addr.tooShort";
  return "addr.searchFailed";
}

/** A fix rougher than this (metres) is shown with a "check it" hint. */
export const ROUGH_FIX_M = 1000;

const COUNTRY = new Set(["india", "भारत", "இந்தியா", "ಭಾರತ"]);

/** Shorten Nominatim's long display names: "Shivajinagar, Pune, Maharashtra, 411005, India" -> first 3 parts.
 * Drops the country (in any of our scripts), PIN codes and repeated parts. */
export const shortLabel = (label: string, parts = 3) => {
  const out: string[] = [];
  for (const raw of (label ?? "").split(",")) {
    const s = raw.trim();
    if (!s || COUNTRY.has(s.toLowerCase()) || /^\d{6}$/.test(s) || out.includes(s)) continue;
    out.push(s);
  }
  return out.slice(0, parts).join(", ");
};

/** Outcome of one search or locate step, for UI: results/place, or an i18n message key. */
export interface FindResult { hits?: GeoPlace[]; place?: GeoPlace; msg?: string }

/** Address search with every failure mapped to a plain message key (never raw server text). */
export async function findAddress(text: string, city?: string): Promise<FindResult> {
  const q = text.trim().replace(/\s+/g, " ");
  if (q.length < 3) return { msg: "addr.tooShort" };
  try {
    const hits = (await searchAddress(q, city)).filter((h) => inIndia(h.lat, h.lon));
    return hits.length ? { hits } : { hits: [], msg: "addr.noResults" };
  } catch (err) {
    return { msg: searchErrorKey(err) };
  }
}

/** "Use my location" with every failure mapped to a plain message key. */
export async function findMe(): Promise<FindResult> {
  try {
    return { place: await locateMe() };
  } catch (err) {
    return { msg: locateErrorKey(err) };
  }
}
