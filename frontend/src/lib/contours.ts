import { contours } from "d3-contour";
import type { FeatureCollection, MultiPolygon } from "geojson";

export interface Raster {
  bbox: [number, number, number, number];
  nx: number;
  ny: number;
  step_deg: number;
  values: (number | null)[];
  std: number[];
  mask_std_db: number;
}

export const ISOPHONES = [45, 50, 55, 60, 65, 70, 75, 80];

/** Raster dB×10 ints → Float64Array of dB with NaN where the model is unsure. */
export function toGrid(r: Raster): Float64Array {
  const out = new Float64Array(r.values.length);
  r.values.forEach((v, i) => (out[i] = v === null ? NaN : v / 10));
  return out;
}

/** Linear morph between two grids (same shape). NaN wherever either side is unknown. */
export function lerpGrid(a: Float64Array, b: Float64Array, t: number): Float64Array {
  const out = new Float64Array(a.length);
  for (let i = 0; i < a.length; i++) out[i] = a[i] + (b[i] - a[i]) * t;
  return out;
}

/** Isophone bands as GeoJSON polygons in lon/lat. Row 0 of the grid is the southern edge. */
export function isophones(grid: Float64Array, r: Raster, thresholds = ISOPHONES): FeatureCollection<MultiPolygon, { db: number }> {
  const [w, s] = r.bbox;
  const values = Array.from(grid, (v) => (Number.isNaN(v) ? -999 : v));
  const gen = contours().size([r.nx, r.ny]).thresholds(thresholds);
  return {
    type: "FeatureCollection",
    features: gen(values).map((c) => ({
      type: "Feature",
      properties: { db: c.value },
      geometry: {
        type: "MultiPolygon",
        coordinates: c.coordinates.map((poly) =>
          poly.map((ring) => ring.map(([x, y]) => [round(w + (x - 0.5) * r.step_deg), round(s + (y - 0.5) * r.step_deg)])),
        ),
      },
    })),
  };
}

function round(v: number): number {
  return Math.round(v * 1e5) / 1e5;
}

/** Value at a lon/lat (nearest node), or null if masked/outside. */
export function sampleGrid(grid: Float64Array, r: Raster, lon: number, lat: number): number | null {
  const ix = Math.round((lon - r.bbox[0]) / r.step_deg);
  const iy = Math.round((lat - r.bbox[1]) / r.step_deg);
  if (ix < 0 || iy < 0 || ix >= r.nx || iy >= r.ny) return null;
  const v = grid[iy * r.nx + ix];
  return Number.isNaN(v) ? null : v;
}
