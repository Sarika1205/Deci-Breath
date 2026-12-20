import { describe, expect, it } from "vitest";
import { anyGoodHour, bestHours, forecastHorizon, upcomingHours } from "./naqi";

const NOW = Date.parse("2026-12-20T16:30:00Z");
const at = (h: number) => new Date(Date.parse("2026-12-20T16:00:00Z") + h * 3_600_000).toISOString();

describe("forecast helpers", () => {
  const f = [
    { hour: at(-3), naqi: 40, category: "good" }, // already past: must never be suggested
    { hour: at(-1), naqi: 45, category: "good" },
    { hour: at(0), naqi: 250, category: "poor" }, // the current hour still counts
    { hour: at(1), naqi: 220, category: "poor" },
    { hour: at(2), naqi: 310, category: "very_poor" },
    { hour: at(26), naqi: 205, category: "poor" },
  ];
  it("keeps only the current and later hours", () => {
    expect(upcomingHours(f, NOW).map((x) => x.hour)).toEqual([at(0), at(1), at(2), at(26)]);
    expect(upcomingHours([{ hour: "not a time", naqi: 1 }], NOW)).toEqual([]);
  });
  it("states the real horizon from the data, not a fixed 48 h", () => {
    expect(forecastHorizon(upcomingHours(f, NOW), NOW)).toBe(26);
    expect(forecastHorizon([], NOW)).toBe(0);
  });
  it("best hours skip past hours", () => {
    expect(bestHours(f, 2, NOW).map((x) => x.hour)).toEqual([at(1), at(26)]);
    expect(bestHours(f, 2).map((x) => x.hour)).toEqual([at(-3), at(-1)]); // no clock given: unchanged behaviour
  });
  it("says whether any of the best hours is actually good", () => {
    expect(anyGoodHour(bestHours(f, 3, NOW))).toBe(false);
    expect(anyGoodHour([{ hour: at(1), naqi: 90 }])).toBe(true); // derived from the index: satisfactory
  });
});
