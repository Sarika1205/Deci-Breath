import { describe, expect, it } from "vitest";
import { airCityRows, cellsToObjects, haversineKm, modelledCityAt, nextTier, placeDistance, pollutantLabel, searchPlaces, TIER_RULES, type Place } from "./places";

const mk = (id: string, name: string, tier: Place["tier"], extra: Partial<Place> = {}): Place => ({
  id, name, state: "X", kind: "city", tier, bbox: [0, 0, 1, 1], centroid: [0.5, 0.5], aliases: [],
  stats: { tracks: 1, points: 1, cells: 1, date_range: null }, ...extra,
});

describe("places", () => {
  const places = [
    mk("blr", "Bengaluru", "modelled", { aliases: ["Bangalore"], name_local: "ಬೆಂಗಳೂರು" }),
    mk("lko", "Lucknow", "measured"),
    mk("nlk", "New Lucknow Colony", "sparse"),
    mk("pune", "Pune", "sparse", { aliases: ["Poona"] }),
  ];
  it("matches names, aliases and local names", () => {
    expect(searchPlaces(places, "bangal").map((p) => p.id)).toEqual(["blr"]);
    expect(searchPlaces(places, "ಬೆಂಗ").map((p) => p.id)).toEqual(["blr"]);
    expect(searchPlaces(places, "poona").map((p) => p.id)).toEqual(["pune"]);
  });
  it("ranks prefix above word matches and ignores tiny queries", () => {
    expect(searchPlaces(places, "luck").map((p) => p.id)).toEqual(["lko", "nlk"]);
    expect(searchPlaces(places, "l")).toEqual([]);
  });
  it("decodes columnar cells in any column order", () => {
    const cells = cellsToObjects({ place_id: "x", provenance: "crowd", basis: "measured",
      columns: ["lat", "lon", "laeq_night", "laeq_day", "n_tracks_day", "n_tracks_night"], rows: [[13, 80, 50, 60, 3, 1]] });
    expect(cells).toEqual([{ lon: 80, lat: 13, laeq_day: 60, laeq_night: 50, n_tracks_day: 3, n_tracks_night: 1 }]);
  });
  it("knows the modelled cities and distances", () => {
    expect(modelledCityAt(80.23, 13.04)?.id).toBe("chennai");
    expect(modelledCityAt(77.2, 28.6)).toBeNull();
    expect(haversineKm([77.2, 28.6], [80.23, 13.04])).toBeGreaterThan(1700);
  });
});

describe("air city list", () => {
  const pt = (name: string | null, naqi: number | null) => ({ lat: 20, lon: 78, name, naqi, category: null, prominent: null });
  const pts = [pt(null, 400), pt("Delhi", 320), pt("Chennai", 45), pt("Aizawl", null), pt("Lucknow", 180)];
  it("lists only named points, worst first, unknown last", () => {
    expect(airCityRows(pts, "worst").map((r) => r.p.name)).toEqual(["Delhi", "Lucknow", "Chennai", "Aizawl"]);
    expect(airCityRows(pts, "worst")[0].i).toBe(1);
  });
  it("sorts by name and filters", () => {
    expect(airCityRows(pts, "name").map((r) => r.p.name)).toEqual(["Aizawl", "Chennai", "Delhi", "Lucknow"]);
    expect(airCityRows(pts, "name", "luck").map((r) => r.p.name)).toEqual(["Lucknow"]);
    expect(airCityRows(pts, "name", "zzz")).toEqual([]);
  });
  it("labels pollutant keys", () => {
    expect(pollutantLabel("pm25")).toBe("PM2.5");
    expect(pollutantLabel("NO2")).toBe("NO₂");
    expect(pollutantLabel(null)).toBe("");
  });
  it("explains a tier by what the next tier needs (tracks AND cells)", () => {
    // Dhubri: many recordings, few squares → thin; SAS Nagar: few recordings, many squares → some.
    const dhubri = mk("dhubri", "Dhubri", "sparse", { stats: { tracks: 268, points: 1, publishable_cells: 11, date_range: null } });
    const sas = mk("sas", "SAS Nagar", "measured", { stats: { tracks: 5, points: 1, publishable_cells: 122, date_range: null } });
    expect(nextTier(dhubri)).toEqual({ tier: "measured", minTracks: 5, minCells: 20, tracks: 268, cells: 11 });
    expect(nextTier(sas)).toEqual({ tier: "modelled", minTracks: 100, minCells: 300, tracks: 5, cells: 122 });
    expect(nextTier(mk("blr", "Bengaluru", "modelled"))).toBeNull();
    expect(TIER_RULES.map((r) => r.tier)).toEqual(["modelled", "measured", "sparse"]);
  });
  it("reads the matched place's distance from either field", () => {
    expect(placeDistance({ place: null, place_distance_m: null })).toBeNull();
    expect(placeDistance({ place: mk("k", "K", "sparse"), place_distance_m: 1560 })).toBe(1560);
    expect(placeDistance({ place: mk("k", "K", "sparse", { match: { distance_m: 80 } }) })).toBe(80);
  });
});
