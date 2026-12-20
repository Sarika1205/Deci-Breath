/** Complaint form rules shared by the page and its tests. They mirror the server (routes/complaints.py). */
import type { City } from "./city";

export const CATS = ["traffic", "construction", "loudspeaker", "industrial", "event", "commercial", "other"] as const;
export type Category = (typeof CATS)[number];

/** The server accepts complaints up to 30 days old and refuses future times (5 min clock slack). */
export const MAX_AGE_DAYS = 30;
/** Matches the server's upload limit (settings.upload_max_bytes). */
export const MAX_PHOTO_BYTES = 6 * 1024 * 1024;
export const MIN_DESCRIPTION = 10;

/** datetime-local value ("YYYY-MM-DDTHH:mm") in the device's own time zone. */
export function localInput(d: Date): string {
  const x = new Date(d);
  x.setMinutes(x.getMinutes() - x.getTimezoneOffset());
  return x.toISOString().slice(0, 16);
}

/** Which fully modelled city (if any) contains a point. Complaints are routed only to these cities' noise cells. */
export function cityAt<C extends Pick<City, "bbox">>(cities: C[], lat: number, lon: number): C | null {
  return cities.find((c) => lon >= c.bbox[0] && lon <= c.bbox[2] && lat >= c.bbox[1] && lat <= c.bbox[3]) ?? null;
}

export type WhenProblem = "whenMissing" | "whenFuture" | "whenOld";

/** Problem with a datetime-local value, or null when the server will accept it. */
export function checkWhen(value: string, now = new Date()): WhenProblem | null {
  const d = new Date(value);
  if (!value || Number.isNaN(d.getTime())) return "whenMissing";
  if (d.getTime() > now.getTime() + 5 * 60_000) return "whenFuture";
  // A minute of margin so a form left open on the 30-day boundary is not refused by the server.
  if (d.getTime() < now.getTime() - MAX_AGE_DAYS * 86_400_000 + 60_000) return "whenOld";
  return null;
}
