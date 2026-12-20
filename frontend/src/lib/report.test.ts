import { describe, expect, it } from "vitest";
import { coordsLabel, placeFromParams, pollutantLabel } from "./report";

describe("placeFromParams", () => {
  it("reads a labelled point", () => {
    expect(placeFromParams(new URLSearchParams("lat=26.85&lon=80.95&label=Hazratganj%2C%20Lucknow"))).toEqual({ lat: 26.85, lon: 80.95, label: "Hazratganj, Lucknow" });
  });
  it("falls back to coordinates when the label is missing or blank", () => {
    expect(placeFromParams(new URLSearchParams("lat=13.0418&lon=80.2337"))?.label).toBe("13.0418°N, 80.2337°E");
    expect(placeFromParams(new URLSearchParams("lat=13&lon=80&label=%20%20"))?.label).toBe(coordsLabel(13, 80));
  });
  it("rejects missing, empty or non-numeric coordinates", () => {
    expect(placeFromParams(new URLSearchParams(""))).toBeNull();
    expect(placeFromParams(new URLSearchParams("lat=13"))).toBeNull();
    expect(placeFromParams(new URLSearchParams("lat=&lon="))).toBeNull();
    expect(placeFromParams(new URLSearchParams("lat=abc&lon=80"))).toBeNull();
  });
  it("keeps a zero coordinate (it is a number, not missing)", () => {
    expect(placeFromParams(new URLSearchParams("lat=0&lon=0"))).toEqual({ lat: 0, lon: 0, label: coordsLabel(0, 0) });
  });
});

describe("pollutantLabel", () => {
  it("names the air service ids the way people read them", () => {
    expect(pollutantLabel("pm25")).toBe("PM2.5");
    expect(pollutantLabel("no2")).toBe("NO₂");
    expect(pollutantLabel("xyz")).toBe("XYZ");
    expect(pollutantLabel(null)).toBe("");
  });
});
