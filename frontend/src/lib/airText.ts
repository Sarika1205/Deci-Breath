/** Server sentences on the air endpoints, shown in the reader's language.
 * The CPCB health statement and the activity suggestion are fixed per NAQI category
 * (backend/decibreath/air/naqi.py, air/service.py SUGGESTIONS), so they are rendered from our own
 * translations by category key. Known notes (air/service.py at_payload) are matched by pattern;
 * anything we do not recognise is shown as the server wrote it. */
import type { TFunction } from "i18next";
import { normaliseCategory, type NaqiCategory } from "./naqi";
import type { AirAdvice } from "./places";

export interface AdviceText { health: string; suggestion: string; source: string; disclaimer: string }

/** Advice for a category, translated; null when the category is unknown (then show the server text). */
export function adviceText(advice: AirAdvice | null | undefined, fallbackCategory: NaqiCategory | null, t: TFunction): AdviceText | null {
  const cat = normaliseCategory(advice?.category) ?? fallbackCategory;
  if (!cat) return null;
  return {
    health: t(`data.health.${cat}`),
    suggestion: t(`air.suggest_${cat}`),
    source: t("air.adviceSource"),
    disclaimer: t("air.adviceDisclaimer"),
  };
}

/** Notes the air service adds to /air/at, as [pattern, i18n key, values from the match]. */
const NOTES: [RegExp, string, (m: RegExpMatchArray) => Record<string, string>][] = [
  [/^Modelled values come from the CAMS global model/, "air.noteModel", () => ({})],
  [/^Not enough model hours yet/, "air.noteNoHours", () => ({})],
  [/^No CPCB station with current data within (\d+) km\.$/, "air.noteNoStationNear", (m) => ({ km: m[1] })],
  [/^Measured values are CPCB-reported per-pollutant sub-indices/, "air.noteSubindex", () => ({})],
  // An operator setting, not something a visitor can act on: say it in plain words.
  [/^Measured CPCB station data is not configured/, "air.noteNoStations", () => ({})],
];

export function airNote(note: string, t: TFunction): string {
  for (const [re, key, values] of NOTES) {
    const m = note.match(re);
    if (m) return t(key, values(m));
  }
  return note;
}
