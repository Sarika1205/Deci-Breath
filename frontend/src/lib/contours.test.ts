import { describe, expect, it } from "vitest";
import { isophones, lerpGrid, sampleGrid, toGrid, type Raster } from "./contours";

function raster(): Raster {
  const nx = 20, ny = 20;
  const values: (number | null)[] = [];
  for (let y = 0; y < ny; y++)
    for (let x = 0; x < nx; x++) {
      const d = Math.hypot(x - 10, y - 10);
      values.push(x === 0 ? null : Math.round((75 - d * 2) * 10));
    }
  return { bbox: [80, 13, 80 + 19 * 0.01, 13 + 19 * 0.01], nx, ny, step_deg: 0.01, values, std: values.map(() => 20), mask_std_db: 4.5 };
}

describe("contours", () => {
  it("converts masked cells to NaN", () => {
    const g = toGrid(raster());
    expect(Number.isNaN(g[0])).toBe(true);
    expect(g[10 * 20 + 10]).toBe(75);
  });
  it("builds nested isophone bands in lon/lat", () => {
    const fc = isophones(toGrid(raster()), raster());
    const dbs = fc.features.filter((f) => f.geometry.coordinates.length > 0).map((f) => f.properties.db);
    expect(dbs).toContain(70);
    expect(dbs).not.toContain(80);
    const [lon, lat] = fc.features.find((f) => f.properties.db === 70)!.geometry.coordinates[0][0][0];
    expect(lon).toBeGreaterThan(80);
    expect(lat).toBeGreaterThan(13);
  });
  it("morphs between two surfaces", () => {
    const a = new Float64Array([50, 60]), b = new Float64Array([70, NaN]);
    const m = lerpGrid(a, b, 0.5);
    expect(m[0]).toBe(60);
    expect(Number.isNaN(m[1])).toBe(true);
  });
  it("samples nearest node", () => {
    const r = raster();
    expect(sampleGrid(toGrid(r), r, 80.1, 13.1)).toBe(75);
    expect(sampleGrid(toGrid(r), r, 70, 13)).toBeNull();
  });
});
