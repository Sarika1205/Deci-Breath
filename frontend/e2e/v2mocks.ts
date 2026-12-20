/**
 * Playwright fixtures for the v2 India-wide endpoints (places, air). These journeys never depend on
 * the real backend for them: every call is answered here with `page.route`.
 */
import type { Page, Route } from "@playwright/test";

const iso = (minutesFromNow: number) => new Date(Date.now() + minutesFromNow * 60_000).toISOString();

export const LUCKNOW = { lat: 26.85, lon: 80.95 };

export const PLACES = {
  total: 3,
  items: [
    { id: "chennai", name: "Chennai", name_local: "சென்னை", state: "Tamil Nadu", kind: "city", tier: "modelled", bbox: [80.1, 12.85, 80.33, 13.2], centroid: [80.23, 13.05], aliases: ["Madras"], stats: { tracks: 1200, points: 90000, cells: 800, date_range: ["2019-01-01", "2024-12-31"] } },
    { id: "lucknow", name: "Lucknow", name_local: "लखनऊ", state: "Uttar Pradesh", kind: "city", tier: "measured", bbox: [80.8, 26.7, 81.1, 27.0], centroid: [80.95, 26.85], aliases: ["Lakhnau"], stats: { tracks: 42, points: 3100, cells: 3, date_range: ["2021-03-01", "2024-06-30"] } },
    { id: "shimla", name: "Shimla", state: "Himachal Pradesh", kind: "city", tier: "sparse", bbox: [77.1, 31.05, 77.25, 31.15], centroid: [77.17, 31.1], aliases: [], stats: { tracks: 2, points: 90, cells: 1, date_range: ["2023-01-01", "2023-01-02"] } },
  ],
};

export const CELLS = {
  place_id: "lucknow",
  columns: ["lon", "lat", "laeq_day", "laeq_night", "n_tracks_day", "n_tracks_night"],
  rows: [[80.94, 26.84, 68.2, 61.0, 5, 2], [80.95, 26.85, 64.0, 57.5, 3, 1], [80.96, 26.86, 59.1, 52.3, 2, 2]],
  provenance: "crowd", basis: "measured", attribution: "NoiseCapture (ODbL)",
};

export const PLACE_AT = {
  place: PLACES.items[1],
  nearest_cells: [
    { lon: 80.95, lat: 26.85, laeq_day: 64.0, laeq_night: 57.5, n_tracks_day: 4, n_tracks_night: 3, distance_m: 120 },
    { lon: 80.96, lat: 26.86, laeq_day: 59.1, laeq_night: 52.3, n_tracks_day: 2, n_tracks_night: 2, distance_m: 1450 },
  ],
  tier: "measured",
  place_distance_m: 120,
  note: "Outside the modelled cities the zone is unknown, so no legal limit is assessed.",
};

export const AIR_GRID = () => ({
  provenance: "modelled", model: "CAMS", resolution_deg: 0.4, attribution: "Copernicus Atmosphere Monitoring Service",
  generated_at: iso(-12), status: "ok", stale: false, hour: iso(-60),
  points: [
    { lat: 26.85, lon: 80.95, name: "Lucknow", naqi: 180, category: "moderate", prominent: "pm25", pm25: 88, pm10: 150, no2: 30, o3: 40, so2: 8, co: 1.1 },
    { lat: 28.6, lon: 77.2, name: "Delhi", naqi: 320, category: "very_poor", prominent: "pm25", pm25: 190, pm10: 300, no2: 55, o3: 30, so2: 12, co: 2.0 },
    { lat: 13.05, lon: 80.23, name: "Chennai", naqi: 45, category: "good", prominent: "pm10", pm25: 18, pm10: 44, no2: 15, o3: 35, so2: 4, co: 0.5 },
  ],
});

/** 48 hourly values; hours 30–32 from now are the cleanest (NAQI 60, 55, 70). */
export const AIR_AT = () => {
  const forecast = Array.from({ length: 48 }, (_, h) => {
    const naqi = h === 30 ? 60 : h === 31 ? 55 : h === 32 ? 70 : 150 + ((h * 37) % 120);
    return { hour: iso(h * 60), naqi, category: naqi <= 100 ? "satisfactory" : naqi <= 200 ? "moderate" : "poor" };
  });
  return {
    point: LUCKNOW,
    modelled: { naqi: 230, category: "poor", prominent: "pm25", pollutants: { pm25: 110, pm10: 190 }, hour: iso(-60), distance_km: 3.2, provenance: "modelled" },
    forecast, measured: null,
    advice: { category: "poor", label: "Poor", health_statement: "May cause breathing discomfort to people on prolonged exposure.", suggestion: "Sensitive groups should reduce prolonged or heavy outdoor exertion.", source: "CPCB National Air Quality Index (2014)", disclaimer: "General information, not medical advice." },
    attribution: ["Modelled air quality: Copernicus Atmosphere Monitoring Service (CAMS) via Open-Meteo, CC BY 4.0."],
    generated_at: iso(-12), status: "ok", notes: [],
  };
};

/** Legal noise limits by zone, as /report lists them for reference outside the modelled cities. */
export const LIMITS = [
  { zone: "industrial", day: 75, night: 70 }, { zone: "commercial", day: 65, night: 55 },
  { zone: "residential", day: 55, night: 45 }, { zone: "silence", day: 50, night: 40 },
];

/** The "air" part of /report, built from AIR_AT (overrides replace fields, e.g. forecast or stale). */
export function airSection(over: Partial<ReturnType<typeof AIR_AT>> & { stale?: boolean } = {}) {
  const a = { ...AIR_AT(), ...over };
  return {
    status: "ok", modelled: a.modelled,
    forecast: a.forecast,
    forecast_summary: {
      hours: a.forecast.length, from: a.forecast[0].hour, to: a.forecast[a.forecast.length - 1].hour,
      lowest: a.forecast.reduce((m, f) => (f.naqi < m.naqi ? f : m)), highest: a.forecast.reduce((m, f) => (f.naqi > m.naqi ? f : m)),
      best: [...a.forecast].sort((x, y) => x.naqi - y.naqi).slice(0, 3),
    },
    measured: null, advice: a.advice, generated_at: a.generated_at, stale: over.stale ?? false, service_status: "ok",
    attribution: a.attribution,
  };
}

/** /report for a point in India outside the modelled cities (Lucknow): measured noise, modelled air, unknowns. */
export const INDIA_REPORT = () => {
  const lucknow = PLACES.items[1];
  return {
    kind: "india", city: null, city_note: null, point: LUCKNOW,
    zone: { class: "unknown", known: false, limits_reference: LIMITS },
    measured_noise: {
      status: "ok", radius_m: 300, provenance: "crowd", basis: "measured",
      cells: [{ lat: 26.85, lon: 80.95, distance_m: 120, laeq_day: 64, laeq_night: 57.5, recordings: 7 }],
      nearest_m: 120, day: { min: 64, max: 64 }, night: { min: 57.5, max: 57.5 },
      place: { id: lucknow.id, name: lucknow.name, name_local: lucknow.name_local, state: lucknow.state, tier: "measured", tracks: 42, cells: 3, date_range: ["2021-03-01", "2024-06-30"] },
      attribution: "NoiseCapture (ODbL)",
    },
    air: airSection(),
    unknowns: ["zone_unknown", "no_noise_model", "air_modelled", "no_air_station", "phones_uncalibrated"],
  };
};

const json = (route: Route, body: unknown, status = 200) =>
  route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });

export interface MockOptions { air?: "ok" | "warming" | "missing"; places?: "ok" | "missing" }

export async function mockV2(page: Page, { air = "ok", places = "ok" }: MockOptions = {}): Promise<void> {
  await page.route(/\/api\/v1\/air\/(grid|at|stations)(\?|$)/, (route) => {
    if (air === "warming") return json(route, { status: "warming_up" }, 503);
    if (air === "missing") return json(route, { detail: "Not Found" }, 404);
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/grid")) return json(route, AIR_GRID());
    if (path.endsWith("/stations")) return json(route, { configured: false, items: [] });
    return json(route, AIR_AT());
  });
  await page.route(/\/api\/v1\/places(\/[^?]*)?(\?.*)?$/, (route) => {
    if (places === "missing") return json(route, { detail: "Not Found" }, 404);
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/places")) return json(route, PLACES);
    if (path.endsWith("/places/at")) return json(route, PLACE_AT);
    if (path.endsWith("/cells")) return json(route, CELLS);
    return json(route, { detail: "Not Found" }, 404);
  });
  // The address report ("Air & noise here"): the same states as the air and places endpoints above.
  await page.route(/\/api\/v1\/report\?/, (route) => {
    const r = INDIA_REPORT();
    const sp = new URL(route.request().url()).searchParams;
    const report = {
      ...r,
      point: { lat: Number(sp.get("lat")), lon: Number(sp.get("lon")) },
      air: air === "warming" ? { status: "warming_up" } : air === "missing" ? { status: "unavailable" } : r.air,
      measured_noise: places === "missing" ? { status: "unavailable", radius_m: 300, cells: [], nearest_m: null, place: null } : r.measured_noise,
    };
    return json(route, report);
  });
}
