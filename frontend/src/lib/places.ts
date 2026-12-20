/** v2 India-wide endpoints: places (noise coverage) and air quality. All optional: callers degrade when absent. */
import { api, ApiError } from "./api";

export type Tier = "modelled" | "measured" | "sparse";
export interface Place {
  id: string; name: string; name_local?: string | null; state: string; kind: string; tier: Tier;
  bbox: [number, number, number, number]; centroid: [number, number]; aliases?: string[];
  stats: { tracks: number; points: number; cells?: number; publishable_cells?: number; date_range: [string | null, string | null] | null };
  /** Set by `/places/at`: how far the point is from this place's nearest measurement. */
  match?: { distance_m: number; rule?: string } | null;
}
export interface PlaceList { items: Place[]; total: number }
export interface Cells {
  place_id: string; columns: string[]; rows: (number | null)[][]; provenance: string; basis: string; attribution?: string;
}
export interface Cell { lon: number; lat: number; laeq_day: number | null; laeq_night: number | null; n_tracks_day: number; n_tracks_night: number; distance_m?: number }
export interface PlaceAt { place: Place | null; nearest_cells: Cell[]; tier: Tier | null; note?: string | null; place_distance_m?: number | null }

/** The published coverage rule (backend/decibreath/india/rules.json; a backend test keeps these equal).
 *  A tier needs BOTH enough separate recordings (phone tracks) and enough measured 150 m squares,
 *  so many recordings at a few spots still count as thin data. Best tier first. */
export const TIER_RULES: { tier: Tier; minTracks: number; minCells: number }[] = [
  { tier: "modelled", minTracks: 100, minCells: 300 },
  { tier: "measured", minTracks: 5, minCells: 20 },
  { tier: "sparse", minTracks: 1, minCells: 0 },
];

/** The next tier up for a place and what it lacks, or null for the top tier. */
export function nextTier(p: Pick<Place, "tier" | "stats">): { tier: Tier; minTracks: number; minCells: number; tracks: number; cells: number } | null {
  const i = TIER_RULES.findIndex((r) => r.tier === p.tier);
  if (i <= 0) return null;
  return { ...TIER_RULES[i - 1], tracks: p.stats?.tracks ?? 0, cells: cellCount(p) };
}

/** Distance from a looked-up point to the matched place's nearest measurement, in metres. */
export function placeDistance(at: Pick<PlaceAt, "place" | "place_distance_m">): number | null {
  const d = at.place_distance_m ?? at.place?.match?.distance_m;
  return typeof d === "number" && Number.isFinite(d) ? d : null;
}

export interface AirPoint {
  lat: number; lon: number; name?: string | null; naqi: number | null; category?: string | null; prominent?: string | null;
  pm25?: number | null; pm10?: number | null; no2?: number | null; o3?: number | null; so2?: number | null; co?: number | null;
}
export interface AirGrid {
  provenance: string; model?: string; resolution_deg?: number; attribution?: string; generated_at?: string;
  status?: "ok" | "degraded"; stale?: boolean; hour?: string; latest_hour?: string | null; units?: Record<string, string>; points: AirPoint[];
}
export interface AirAdvice { category?: string; label?: string; health_statement?: string; suggestion?: string; source?: string; disclaimer?: string }

/** The API sends attribution as one string or a list of sources. */
export function joinAttribution(a: string | string[] | undefined | null): string {
  return Array.isArray(a) ? a.filter(Boolean).join(" · ") : (a ?? "");
}

export interface AirAt {
  point?: { lat: number; lon: number };
  modelled: { naqi: number | null; category?: string | null; prominent?: string | null; pollutants?: Record<string, number | null>; hour?: string; distance_km?: number | null; provenance?: string } | null;
  forecast: { hour: string; naqi: number | null; category?: string | null }[];
  /** CPCB station near the point. Its values are the feed's per-pollutant sub-indices as published, not our NAQI. */
  measured: {
    station?: string; name?: string; city?: string; distance_km?: number | null; last_update?: string | null; provenance?: string;
    values_are?: string; max_reported_subindex?: number | null; max_reported_pollutant?: string | null;
  } | null;
  advice?: string | AirAdvice | null; attribution?: string | string[]; generated_at?: string; status?: string; stale?: boolean; notes?: string[];
}

/** Outcome of an optional endpoint: data, "warming" (503 before first fetch) or "unavailable" (404, other errors). */
export type Optional<T> = { kind: "ok"; data: T } | { kind: "warming" } | { kind: "unavailable"; status?: number };

export async function optional<T>(path: string): Promise<Optional<T>> {
  try {
    return { kind: "ok", data: await api<T>(path) };
  } catch (e) {
    if (e instanceof ApiError && e.status === 503) return { kind: "warming" };
    return e instanceof ApiError ? { kind: "unavailable", status: e.status } : { kind: "unavailable" };
  }
}

const PAGE = 500;
const MAX_PAGES = 20;

async function fetchAllPlaces(): Promise<Optional<PlaceList>> {
  const first = await optional<PlaceList>(`/places?limit=${PAGE}&offset=0`);
  if (first.kind !== "ok") return first;
  if (!Array.isArray(first.data?.items)) return { kind: "unavailable" };
  const items = [...first.data.items];
  const total = Number(first.data.total) || items.length;
  // Later pages are best effort: on failure keep what we have.
  for (let page = 1; items.length < total && page < MAX_PAGES; page++) {
    const next = await optional<PlaceList>(`/places?limit=${PAGE}&offset=${items.length}`);
    if (next.kind !== "ok" || !Array.isArray(next.data?.items) || next.data.items.length === 0) break;
    items.push(...next.data.items);
  }
  return { kind: "ok", data: { items, total } };
}

/** Places rarely change: fetch the list once per session (paged; the server may cap `limit`). */
let placesOnce: Promise<Optional<PlaceList>> | null = null;
export function loadPlaces(): Promise<Optional<PlaceList>> {
  placesOnce ??= fetchAllPlaces().then((r) => {
    if (r.kind !== "ok") placesOnce = null; // retry next time
    return r;
  });
  return placesOnce;
}

/** Columnar cells → objects, tolerant of column order. */
export function cellsToObjects(c: Cells): Cell[] {
  const idx = (k: string) => c.columns.indexOf(k);
  const [lo, la, d, n, td, tn] = ["lon", "lat", "laeq_day", "laeq_night", "n_tracks_day", "n_tracks_night"].map(idx);
  if (lo < 0 || la < 0) return [];
  return c.rows.map((r) => ({
    lon: r[lo] as number, lat: r[la] as number,
    laeq_day: d >= 0 ? r[d] : null, laeq_night: n >= 0 ? r[n] : null,
    n_tracks_day: td >= 0 ? Number(r[td] ?? 0) : 0, n_tracks_night: tn >= 0 ? Number(r[tn] ?? 0) : 0,
  })).filter((x) => Number.isFinite(x.lon) && Number.isFinite(x.lat));
}

const fold = (s: string) => s.normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();

/** Client-side place search over name, local name and aliases. Prefix matches rank above substring matches. */
export function searchPlaces(places: Place[], q: string, limit = 8): Place[] {
  const needle = fold(q);
  if (needle.length < 2) return [];
  const scored: [number, Place][] = [];
  for (const p of places) {
    const names = [p.name, p.name_local ?? "", ...(p.aliases ?? [])].filter(Boolean).map(fold);
    let best = Infinity;
    for (const n of names) {
      if (n === needle) best = Math.min(best, 0);
      else if (n.startsWith(needle)) best = Math.min(best, 1);
      else if (n.split(" ").some((w) => w.startsWith(needle))) best = Math.min(best, 2);
      else if (n.includes(needle)) best = Math.min(best, 3);
    }
    if (best < Infinity) scored.push([best, p]);
  }
  const tierRank: Record<Tier, number> = { modelled: 0, measured: 1, sparse: 2 };
  scored.sort((a, b) => a[0] - b[0] || tierRank[a[1].tier] - tierRank[b[1].tier] || (b[1].stats?.tracks ?? 0) - (a[1].stats?.tracks ?? 0) || a[1].name.localeCompare(b[1].name));
  return scored.slice(0, limit).map(([, p]) => p);
}

/** Great-circle distance in km. */
export function haversineKm(a: [number, number], b: [number, number]): number {
  const R = 6371, rad = Math.PI / 180;
  const dLat = (b[1] - a[1]) * rad, dLon = (b[0] - a[0]) * rad;
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(a[1] * rad) * Math.cos(b[1] * rad) * Math.sin(dLon / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(h));
}

/** The two cities with a full noise model (legal limits are only assessed inside these). */
export const MODELLED_CITIES: { id: string; name: string; bbox: [number, number, number, number] }[] = [
  { id: "chennai", name: "Chennai", bbox: [80.1, 12.85, 80.33, 13.2] },
  { id: "bengaluru", name: "Bengaluru", bbox: [77.45, 12.83, 77.78, 13.14] },
];
export function modelledCityAt(lon: number, lat: number) {
  return MODELLED_CITIES.find(({ bbox: [w, s, e, n] }) => lon >= w && lon <= e && lat >= s && lat <= n) ?? null;
}
export const INDIA_BBOX: [number, number, number, number] = [68.1, 6.5, 97.4, 35.7];

/** Publishable 150 m cells for a place (the API calls it `publishable_cells`; older fixtures `cells`). */
export function cellCount(p: Pick<Place, "stats">): number {
  return p.stats?.publishable_cells ?? p.stats?.cells ?? 0;
}

/** Display names of the pollutant keys the API uses (`pm25` is PM2.5, not "PM25"). */
export const POLLUTANT_LABELS: Record<string, string> = { pm25: "PM2.5", pm10: "PM10", no2: "NO₂", o3: "O₃", so2: "SO₂", co: "CO", nh3: "NH₃" };
export const pollutantLabel = (k: string | null | undefined): string => (k ? POLLUTANT_LABELS[k.toLowerCase()] ?? k.toUpperCase() : "");

export type AirSort = "worst" | "name";
/** The named (city) points of the air grid, filtered by name and sorted; `i` indexes into `points`.
 *  The grid points between cities have no name, so a list of them would only show coordinates. */
export function airCityRows(points: AirPoint[], sort: AirSort, q = ""): { p: AirPoint; i: number }[] {
  const needle = fold(q);
  const rows = points.map((p, i) => ({ p, i, name: p.name?.trim() ?? "" })).filter((r) => r.name && (!needle || fold(r.name).includes(needle)));
  const byName = (a: { name: string }, b: { name: string }) => a.name.localeCompare(b.name, "en");
  rows.sort(sort === "name" ? byName : (a, b) => (b.p.naqi ?? -1) - (a.p.naqi ?? -1) || byName(a, b));
  return rows.map(({ p, i }) => ({ p, i }));
}
