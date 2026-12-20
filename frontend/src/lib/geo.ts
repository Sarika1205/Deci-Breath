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

/* Photon (komoot, keyless, CORS-enabled, fair use) called from the reader's own browser. Used only when
 * our server cannot reach an address service: cloud servers share outbound IPs that free geocoders
 * rate-limit or block, while each reader's own connection is fine. */
const PHOTON = "https://photon.komoot.io";
const INDIA_BBOX_PARAM = `${INDIA_LIMITS.west},${INDIA_LIMITS.south},${INDIA_LIMITS.east},${INDIA_LIMITS.north}`;

interface PhotonFeature { geometry?: { coordinates?: [number, number] }; properties?: Record<string, string | undefined> }

export function photonLabel(p: Record<string, string | undefined>): string {
  const parts = [p.name, p.housenumber && p.street ? `${p.housenumber} ${p.street}` : p.street, p.locality, p.district, p.city, p.county, p.state];
  const out: string[] = [];
  for (const x of parts) if (x && !out.includes(x)) out.push(x);
  return out.join(", ");
}

export function photonPlaces(body: { features?: PhotonFeature[] } | null | undefined): GeoPlace[] {
  const out: GeoPlace[] = [];
  for (const f of body?.features ?? []) {
    const c = f.geometry?.coordinates, p = f.properties ?? {};
    if (!c || (p.countrycode && p.countrycode.toUpperCase() !== "IN")) continue;
    const [lon, lat] = c;
    const label = photonLabel(p);
    if (label && inIndia(lat, lon)) out.push({ lat, lon, label });
  }
  return out;
}

async function photonGet(path: string, timeoutMs = 8000): Promise<{ features?: PhotonFeature[] }> {
  const ctl = typeof AbortController === "undefined" ? null : new AbortController();
  const timer = ctl ? setTimeout(() => ctl.abort(), timeoutMs) : null;
  try {
    const r = await fetch(`${PHOTON}${path}`, ctl ? { signal: ctl.signal } : {});
    if (!r.ok) throw new Error(`photon ${r.status}`);
    return await r.json();
  } finally { if (timer) clearTimeout(timer); }
}

/* Nominatim from the reader's browser (allowed by its usage policy for interactive use: the browser
 * sends a Referer; one search per explicit request, never autocomplete). Second browser fallback. */
const NOMINATIM = "https://nominatim.openstreetmap.org";
interface NominatimHit { lat?: string; lon?: string; display_name?: string }

async function getJson<T>(url: string, timeoutMs: number): Promise<T> {
  const ctl = typeof AbortController === "undefined" ? null : new AbortController();
  const timer = ctl ? setTimeout(() => ctl.abort(), timeoutMs) : null;
  try {
    const r = await fetch(url, ctl ? { signal: ctl.signal } : {});
    if (!r.ok) throw new Error(`${r.status}`);
    return (await r.json()) as T;
  } finally { if (timer) clearTimeout(timer); }
}

export function nominatimPlaces(hits: NominatimHit[] | null | undefined): GeoPlace[] {
  const out: GeoPlace[] = [];
  for (const h of Array.isArray(hits) ? hits : []) {
    const lat = Number(h.lat), lon = Number(h.lon);
    if (h.display_name && inIndia(lat, lon)) out.push({ lat, lon, label: h.display_name });
  }
  return out;
}

/** Photon, then Nominatim, each from the browser with a short timeout. Throws if both fail. */
export async function browserSearch(q: string): Promise<GeoPlace[]> {
  try {
    const hits = photonPlaces(await photonGet(`/api?q=${encodeURIComponent(q)}&limit=6&lang=en&bbox=${INDIA_BBOX_PARAM}`, 4000));
    if (hits.length) return hits;
  } catch { /* try Nominatim */ }
  return nominatimPlaces(await getJson<NominatimHit[]>(
    `${NOMINATIM}/search?q=${encodeURIComponent(q)}&format=jsonv2&limit=6&countrycodes=in&accept-language=${lang()}`, 8000));
}

export async function browserReverse(lat: number, lon: number, timeoutMs = 5000): Promise<string | null> {
  try {
    const hit = photonPlaces(await photonGet(`/reverse?lat=${lat.toFixed(5)}&lon=${lon.toFixed(5)}&lang=en`, Math.min(timeoutMs, 3000)))[0];
    if (hit) return hit.label;
  } catch { /* try Nominatim */ }
  const r = await getJson<NominatimHit>(
    `${NOMINATIM}/reverse?lat=${lat.toFixed(5)}&lon=${lon.toFixed(5)}&format=jsonv2&zoom=16&accept-language=${lang()}`, timeoutMs);
  return r?.display_name ? shortLabel(r.display_name, 3) : null;
}

/** Our API first; if its address services are down (5xx/network) or it could only offer town centres,
 *  ask Photon from the browser. Throws the original error only if both fail. */
export async function searchAddress(q: string, city?: string): Promise<GeoPlace[]> {
  const text = q.trim().replace(/\s+/g, " ");
  const c = city ? `&city=${encodeURIComponent(city)}` : "";
  let server: GeoPlace[] | null = null;
  let failure: unknown = null;
  try {
    server = await api<GeoPlace[]>(`/geocode?q=${encodeURIComponent(text)}${c}&lang=${lang()}`);
  } catch (err) {
    if (err instanceof ApiError && err.status < 500) throw err; // 4xx: our answer (too short, unknown city, busy)
    failure = err;
  }
  if (server && server.length && !server.every((h) => h.approximate)) return server;
  try {
    const hits = await browserSearch(text);
    if (hits.length) return hits;
  } catch { /* fall through to whatever we have */ }
  if (server) return server;
  throw failure;
}

/** "13.0418°N, 80.2337°E": what we show when a point has no name (yet). */
export const coordsLabel = (lat: number, lon: number) => `${lat.toFixed(4)}°N, ${lon.toFixed(4)}°E`;

/** A short name for a point. Never throws and never waits more than `timeoutMs`: falls back to coordinates. */
export async function reverseName(lat: number, lon: number, timeoutMs = 6000): Promise<string> {
  const ctl = typeof AbortController === "undefined" ? null : new AbortController();
  const timer = ctl ? setTimeout(() => ctl.abort(), timeoutMs) : null;
  try {
    const r = await api<GeoPlace>(`/geocode/reverse?lat=${lat.toFixed(5)}&lon=${lon.toFixed(5)}&lang=${lang()}`, ctl ? { signal: ctl.signal } : {});
    const label = typeof r?.label === "string" ? r.label.trim() : "";
    // The server answers with bare coordinates when its address services are down: try from the browser.
    if (label && !label.includes("°N")) return label;
  } catch { /* fall back below */ }
  finally {
    if (timer) clearTimeout(timer);
  }
  try {
    return (await browserReverse(lat, lon, timeoutMs)) ?? coordsLabel(lat, lon);
  } catch {
    return coordsLabel(lat, lon);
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

/** Rounds a coordinate to 3 decimals (~100 m). */
export const round3 = (v: number) => Math.round(v * 1000) / 1000;

/** Device location plus a short readable name. Rejects with LocateFailed("outside") outside India. */
export async function locateMe(): Promise<GeoPlace> {
  const c = await myPosition();
  if (!inIndia(c.latitude, c.longitude)) throw new LocateFailed("outside");
  // The name lookup goes to an outside service: send it the spot rounded to ~100 m, not the exact fix.
  const label = await reverseName(round3(c.latitude), round3(c.longitude));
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
