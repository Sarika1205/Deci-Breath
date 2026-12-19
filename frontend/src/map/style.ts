import type { StyleSpecification } from "maplibre-gl";

/** Basemap: OpenFreeMap vector tiles (OpenMapTiles schema), restyled as a printed paper map. */
export function paperStyle(dark: boolean): StyleSpecification {
  const c = dark
    ? { paper: "#14172E", land: "#181B36", water: "#1F2C4A", park: "#1B2338", road: "#2D3258", major: "#434A7A", building: "#1E2240", label: "#D3D6EA", halo: "#14172E", rail: "#3E4470" }
    : { paper: "#F4EFE6", land: "#EFE9DE", water: "#CBD5E6", park: "#E2E5D6", road: "#FBF8F2", major: "#E3DCD0", building: "#E6DFD3", label: "#3A3F5C", halo: "#F4EFE6", rail: "#B1ACBB" };
  return {
    version: 8,
    glyphs: "https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf",
    sources: {
      omt: { type: "vector", url: "https://tiles.openfreemap.org/planet", attribution: '© <a href="https://openfreemap.org">OpenFreeMap</a> © <a href="https://www.openmaptiles.org/">OpenMapTiles</a> © <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>' },
    },
    layers: [
      { id: "bg", type: "background", paint: { "background-color": c.paper } },
      { id: "landuse", type: "fill", source: "omt", "source-layer": "landuse", paint: { "fill-color": c.land } },
      { id: "park", type: "fill", source: "omt", "source-layer": "park", paint: { "fill-color": c.park } },
      { id: "water", type: "fill", source: "omt", "source-layer": "water", paint: { "fill-color": c.water } },
      { id: "waterway", type: "line", source: "omt", "source-layer": "waterway", paint: { "line-color": c.water, "line-width": 1.2 } },
      { id: "building", type: "fill", source: "omt", "source-layer": "building", minzoom: 14, paint: { "fill-color": c.building } },
      { id: "road-minor", type: "line", source: "omt", "source-layer": "transportation", filter: ["in", ["get", "class"], ["literal", ["minor", "service", "track"]]], minzoom: 13,
        paint: { "line-color": c.road, "line-width": ["interpolate", ["linear"], ["zoom"], 13, 0.6, 17, 6] } },
      { id: "road-mid", type: "line", source: "omt", "source-layer": "transportation", filter: ["in", ["get", "class"], ["literal", ["secondary", "tertiary"]]],
        paint: { "line-color": c.road, "line-width": ["interpolate", ["linear"], ["zoom"], 10, 0.8, 17, 10] } },
      { id: "road-major", type: "line", source: "omt", "source-layer": "transportation", filter: ["in", ["get", "class"], ["literal", ["primary", "trunk", "motorway"]]],
        paint: { "line-color": c.major, "line-width": ["interpolate", ["linear"], ["zoom"], 8, 1, 17, 14] } },
      { id: "rail", type: "line", source: "omt", "source-layer": "transportation", filter: ["==", ["get", "class"], "rail"],
        paint: { "line-color": c.rail, "line-width": 1, "line-dasharray": [3, 2] } },
      { id: "boundary", type: "line", source: "omt", "source-layer": "boundary", filter: ["<=", ["get", "admin_level"], 4], paint: { "line-color": c.rail, "line-dasharray": [2, 2] } },
      { id: "road-label", type: "symbol", source: "omt", "source-layer": "transportation_name", minzoom: 14,
        layout: { "symbol-placement": "line", "text-field": ["coalesce", ["get", "name:en"], ["get", "name"]], "text-font": ["Noto Sans Regular"], "text-size": 11 },
        paint: { "text-color": c.label, "text-halo-color": c.halo, "text-halo-width": 1.5 } },
      { id: "place", type: "symbol", source: "omt", "source-layer": "place", filter: ["in", ["get", "class"], ["literal", ["city", "town", "suburb", "neighbourhood"]]],
        layout: { "text-field": ["coalesce", ["get", "name:en"], ["get", "name"]], "text-font": ["Noto Sans Italic"], "text-size": ["match", ["get", "class"], "city", 16, "town", 14, 12], "text-letter-spacing": 0.04 },
        paint: { "text-color": c.label, "text-halo-color": c.halo, "text-halo-width": 2 } },
    ],
  };
}

/** Isophone fill ramp — ochre-to-umber, never vermilion. */
export const ISO_COLORS = ["#e9e0cc", "#ddcfb1", "#cfbb93", "#bfa577", "#a98a5c", "#8d6f45", "#6d5333", "#4d3a24"];
export const ISO_COLORS_DARK = ["#2a261d", "#352f23", "#463d2b", "#5a4c33", "#725e3c", "#8f7547", "#ad8f57", "#cdb07a"];
