/** CPCB National AQI categories. Colours are CPCB's and are only ever shown with the text label. */
export const NAQI_CATEGORIES = ["good", "satisfactory", "moderate", "poor", "very_poor", "severe"] as const;
export type NaqiCategory = (typeof NAQI_CATEGORIES)[number];

export const NAQI_COLORS: Record<NaqiCategory, string> = {
  good: "#00B050", satisfactory: "#92D050", moderate: "#FFFF00", poor: "#FF9900", very_poor: "#FF0000", severe: "#C00000",
};
/** Readable text colour on each category swatch (AA contrast). */
export const NAQI_TEXT: Record<NaqiCategory, string> = {
  good: "#000000", satisfactory: "#000000", moderate: "#000000", poor: "#000000", very_poor: "#000000", severe: "#FFFFFF",
};
/** Upper bound of each band (CPCB): 0–50, 51–100, 101–200, 201–300, 301–400, 401–500. */
const BOUNDS: [number, NaqiCategory][] = [[50, "good"], [100, "satisfactory"], [200, "moderate"], [300, "poor"], [400, "very_poor"]];
/** The AQI range of each category, as CPCB prints it. */
export const NAQI_RANGES: Record<NaqiCategory, string> = {
  good: "0–50", satisfactory: "51–100", moderate: "101–200", poor: "201–300", very_poor: "301–400", severe: "401–500",
};
/** Map colour of a point with no AQI (grey, also used in the legend). */
export const NAQI_NONE = "#9A9A9A";

export function normaliseCategory(c: string | null | undefined): NaqiCategory | null {
  if (!c) return null;
  const k = c.trim().toLowerCase().replace(/[\s-]+/g, "_");
  return (NAQI_CATEGORIES as readonly string[]).includes(k) ? (k as NaqiCategory) : null;
}

export function categoryOf(naqi: number | null | undefined): NaqiCategory | null {
  if (naqi === null || naqi === undefined || !Number.isFinite(naqi)) return null;
  for (const [max, cat] of BOUNDS) if (naqi <= max) return cat;
  return "severe";
}

/** Prefer the server's category; fall back to deriving it from the index. */
export function resolveCategory(category: string | null | undefined, naqi: number | null | undefined): NaqiCategory | null {
  return normaliseCategory(category) ?? categoryOf(naqi);
}

export interface ForecastHour { hour: string; naqi: number | null; category?: string | null }

/** Forecast hours that have not passed yet: the current clock hour onwards (needs parseable times). */
export function upcomingHours<T extends ForecastHour>(forecast: T[], now = Date.now()): T[] {
  const hourStart = Math.floor(now / 3_600_000) * 3_600_000;
  return forecast.filter((f) => { const t = Date.parse(f.hour); return !Number.isNaN(t) && t >= hourStart; });
}

/** How many hours ahead the forecast really reaches, counted from now (0 when it is all in the past). */
export function forecastHorizon(forecast: ForecastHour[], now = Date.now()): number {
  const times = forecast.map((f) => Date.parse(f.hour)).filter((t) => !Number.isNaN(t));
  if (!times.length) return 0;
  return Math.max(0, Math.round((Math.max(...times) - now) / 3_600_000));
}

/** True when at least one of these hours is Good or Satisfactory (CPCB), i.e. worth calling "good". */
export function anyGoodHour(hours: ForecastHour[]): boolean {
  return hours.some((f) => { const c = resolveCategory(f.category, f.naqi); return c === "good" || c === "satisfactory"; });
}

/** The `count` forecast hours with the lowest NAQI (ties: earlier first), returned in time order.
 *  With `now`, hours that have already passed are left out. */
export function bestHours(forecast: ForecastHour[], count = 3, now?: number): ForecastHour[] {
  const pool = now === undefined ? forecast : upcomingHours(forecast, now);
  const valid = pool.map((f, i) => ({ f, i })).filter(({ f }) => typeof f.naqi === "number" && Number.isFinite(f.naqi));
  valid.sort((a, b) => (a.f.naqi as number) - (b.f.naqi as number) || a.i - b.i);
  return valid.slice(0, count).sort((a, b) => a.i - b.i).map(({ f }) => f);
}

/** Minutes since an ISO timestamp, or null if it can't be parsed. Never negative. */
export function minutesSince(iso: string | null | undefined, now = Date.now()): number | null {
  if (!iso) return null;
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return null;
  return Math.max(0, Math.round((now - t) / 60000));
}

/** Approximate grid size in km from a resolution in degrees, rounded to 5 km (0.4° → 45 km). */
export function resolutionKm(deg: number | null | undefined): number {
  if (!deg || !Number.isFinite(deg)) return 45;
  return Math.max(5, Math.round((deg * 111) / 5) * 5);
}
