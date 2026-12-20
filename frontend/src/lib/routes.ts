/** Quiet-route helpers shared by the routes page and its tests: types, limits, link parsing,
 * and plain-language error keys (the page never shows raw server text). */
import { ApiError } from "./api";
import { inIndia, type GeoPlace } from "./geo";
import { haversineKm } from "./places";

export interface RouteOut {
  geometry: { type: "LineString"; coordinates: number[][] }; distance_m: number; duration_s: number;
  exposure_leq_db: number | null; loud_share: number | null; coverage: number; extra_minutes: number;
  quieter_by_db: number | null; tags: string[]; basis?: "modelled" | "measured"; comparable?: boolean; measured_cells?: number;
}
export interface RouteAir { status: "ok" | "warming_up" | "unavailable"; naqi?: number | null; category?: string | null }
export interface RoutesResponse { band: string; basis?: "modelled" | "measured"; routes: RouteOut[]; air?: RouteAir | null }

/** Straight-line limits; the API enforces the same. */
export const MAX_KM = 25;
export const MIN_KM = 0.03;

export const coordLabel = (lat: number, lon: number) => `${lat.toFixed(4)}°N, ${lon.toFixed(4)}°E`;
/** "lon,lat" from a link, as a place (named by its coordinates until the real name arrives). */
export function placeFromParam(s: string | null): GeoPlace | null {
  if (!s) return null;
  const parts = s.split(",");
  if (parts.length !== 2) return null;
  const [lon, lat] = parts.map(Number);
  return Number.isFinite(lon) && Number.isFinite(lat) && inIndia(lat, lon) ? { lon, lat, label: coordLabel(lat, lon) } : null;
}
export const fmtPt = (p: GeoPlace) => `${p.lon.toFixed(5)},${p.lat.toFixed(5)}`;

/** Why a pair of places cannot be routed, as an i18n key (with values), or null when fine. */
export function routeProblem(a: GeoPlace, b: GeoPlace): { key: string; km?: number } | null {
  if (!inIndia(a.lat, a.lon) || !inIndia(b.lat, b.lon)) return { key: "routes.outsideIndia" };
  const km = haversineKm([a.lon, a.lat], [b.lon, b.lat]);
  if (km > MAX_KM) return { key: "routes.tooFar", km: Math.round(km) };
  if (km < MIN_KM) return { key: "routes.samePlace" };
  return null;
}

/** Plain-language message key for a failed route request (never the raw server text). */
export function errorKey(e: unknown, online = typeof navigator === "undefined" || navigator.onLine !== false): string {
  if (e instanceof ApiError) {
    if (e.status === 422) return "routes.errInvalid";
    if (e.status === 429) return "routes.errBusy";
    if (e.status >= 500) return "routes.errRouter";
    return "routes.errGeneric";
  }
  return online ? "routes.errGeneric" : "routes.errOffline";
}

