import { describe, expect, it } from "vitest";
import { cellsToObjects, haversineKm, modelledCityAt, searchPlaces, type Place } from "./places";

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
