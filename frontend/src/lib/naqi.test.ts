import { describe, expect, it } from "vitest";
import { bestHours, categoryOf, minutesSince, NAQI_CATEGORIES, NAQI_RANGES, normaliseCategory, resolutionKm, resolveCategory } from "./naqi";

describe("naqi", () => {
  it("maps index to CPCB bands", () => {
    expect([0, 50, 51, 100, 101, 200, 201, 300, 301, 400, 401, 500].map(categoryOf)).toEqual([
      "good", "good", "satisfactory", "satisfactory", "moderate", "moderate", "poor", "poor", "very_poor", "very_poor", "severe", "severe",
    ]);
    expect(categoryOf(null)).toBeNull();
    expect(categoryOf(NaN)).toBeNull();
  });
  it("normalises server category spellings", () => {
    expect(normaliseCategory("Very Poor")).toBe("very_poor");
    expect(normaliseCategory("very-poor")).toBe("very_poor");
    expect(normaliseCategory("bogus")).toBeNull();
    expect(resolveCategory(undefined, 250)).toBe("poor");
    expect(resolveCategory("good", 250)).toBe("good");
  });
  it("picks the lowest forecast hours in time order", () => {
    const f = [
      { hour: "h0", naqi: 180 }, { hour: "h1", naqi: 90 }, { hour: "h2", naqi: null }, { hour: "h3", naqi: 60 },
      { hour: "h4", naqi: 90 }, { hour: "h5", naqi: 300 },
    ];
    expect(bestHours(f, 3).map((x) => x.hour)).toEqual(["h1", "h3", "h4"]);
    expect(bestHours([], 3)).toEqual([]);
  });
  it("computes freshness and resolution", () => {
    const now = Date.parse("2026-12-20T10:00:00Z");
    expect(minutesSince("2026-12-20T09:15:00Z", now)).toBe(45);
    expect(minutesSince("2026-12-20T11:00:00Z", now)).toBe(0);
    expect(minutesSince("nope", now)).toBeNull();
    expect(resolutionKm(0.4)).toBe(45);
    expect(resolutionKm(undefined)).toBe(45);
    expect(resolutionKm(0.1)).toBe(10);
  });
});

describe("NAQI ranges", () => {
  it("print the same bands categoryOf uses", () => {
    for (const c of NAQI_CATEGORIES) {
      const [lo, hi] = NAQI_RANGES[c].split("–").map(Number);
      expect(categoryOf(lo)).toBe(c);
      expect(categoryOf(hi)).toBe(c);
    }
  });
});
