import type { GeoJSONSource, Map as MLMap } from "maplibre-gl";
import type { FeatureCollection } from "geojson";
import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "../lib/api";
import { ISOPHONES, isophones, lerpGrid, toGrid, type Raster } from "../lib/contours";
import { NAQI_CATEGORIES, NAQI_COLORS, NAQI_NONE, resolveCategory } from "../lib/naqi";
import type { AirPoint, Cell, Place } from "../lib/places";
import { ISO_COLORS, ISO_COLORS_DARK, paperStyle } from "./style";

/** MapLibre (and its CSS) load on first use, in their own chunk, so pages without a map never pay for it. */
let maplibreOnce: Promise<typeof import("maplibre-gl")> | null = null;
function loadMaplibre() {
  maplibreOnce ??= Promise.all([import("maplibre-gl"), import("maplibre-gl/dist/maplibre-gl.css")])
    // The UMD bundle arrives as a default export under Vite; the types only declare named ones.
    .then(([m]) => (m as unknown as { default?: typeof m }).default ?? m)
    .catch((e) => { maplibreOnce = null; throw e; }); // a failed download may be retried
  return maplibreOnce;
}

export type LayerKey = "contours" | "hotspots" | "stations" | "sensitive" | "cases";
export type ExtraKey = "place" | "air";
export interface Pin { lon: number; lat: number; label: string }
export interface PickedFeature { layer: LayerKey | ExtraKey; props: Record<string, unknown> }

interface Props {
  city: string;
  bbox: [number, number, number, number];
  band?: string;
  layers?: Partial<Record<LayerKey, boolean>>;
  dark: boolean;
  pins?: Pin[];
  routes?: FeatureCollection | null;
  onPick?: (lon: number, lat: number) => void;
  onFeature?: (f: PickedFeature) => void;
  /** Why no contours were drawn: false (drawn), "band" (too few measurements at this hour) or
   *  "model" (the city's model is not built yet: the API answers 503). */
  onBandMissing?: (missing: false | "band" | "model") => void;
  label?: string;
  /** India-wide noise coverage points, styled by tier. */
  places?: Place[];
  /** Measured cells for the selected place, coloured by the chosen period's Leq. */
  cells?: Cell[];
  cellPeriod?: "day" | "night";
  /** Modelled air-quality grid points, coloured by NAQI category. */
  air?: AirPoint[];
  /** Fit the map to this box whenever `key` changes. */
  focus?: { key: string; bbox: [number, number, number, number] } | null;
  /** Low-bandwidth: no animated transitions. */
  still?: boolean;
  /** The map cannot be shown here (no WebGL, or the map code failed to download). */
  onFail?: () => void;
  /** MapLibre's own locate button (default on). Off where the page has its own "use my location". */
  geolocate?: boolean;
}

const EMPTY: FeatureCollection = { type: "FeatureCollection", features: [] };
const surfaceCache = new Map<string, Promise<Raster | "model" | null>>();

/** A city's surface for one band; "model" when the city has no model yet (503), null when the band is missing. */
function getSurface(city: string, band: string): Promise<Raster | "model" | null> {
  const key = `${city}/${band}`;
  if (!surfaceCache.has(key)) surfaceCache.set(key, api<Raster>(`/cities/${city}/surface/${band}`).catch((e) => {
    if (e instanceof ApiError && e.status === 503) { surfaceCache.delete(key); return "model" as const; } // may be built later
    return null;
  }));
  return surfaceCache.get(key)!;
}

function setData(map: MLMap, id: string, data: FeatureCollection) {
  (map.getSource(id) as GeoJSONSource | undefined)?.setData(data);
}

const fc = (features: FeatureCollection["features"]): FeatureCollection => ({ type: "FeatureCollection", features });
const point = (lon: number, lat: number, properties: Record<string, unknown>) =>
  ({ type: "Feature" as const, properties, geometry: { type: "Point" as const, coordinates: [lon, lat] } });

export function NoiseMap({ city, bbox, band = "night", layers = {}, dark, pins = [], routes, onPick, onFeature, onBandMissing, label = "Noise map",
  places, cells, cellPeriod = "night", air, focus, still = false, onFail, geolocate = true }: Props) {
  const el = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MLMap | null>(null);
  const [loaded, setLoaded] = useState(false);
  const gridRef = useRef<{ grid: Float64Array; raster: Raster } | null>(null);
  const handlers = useRef({ onPick, onFeature, onBandMissing, onFail });
  handlers.current = { onPick, onFeature, onBandMissing, onFail };
  const stillRef = useRef(still);
  stillRef.current = still;

  // create map (re-created on theme switch so the basemap repaints cleanly)
  useEffect(() => {
    if (!el.current) return;
    let cancelled = false;
    let created: MLMap | null = null;
    void loadMaplibre().then((maplibregl) => {
    if (cancelled || !el.current) return;
    let map: MLMap;
    try {
      map = new maplibregl.Map({
        container: el.current, style: paperStyle(dark), bounds: bbox, fitBoundsOptions: { padding: 20 },
        attributionControl: { compact: true }, maxPitch: 0, dragRotate: false,
        // MapLibre labels its focusable canvas as the map region; give it our name so there is exactly one.
        locale: { "Map.Title": label },
      });
    } catch {
      handlers.current.onFail?.(); // typically "Failed to initialize WebGL"
      return;
    }
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "bottom-right");
    if (geolocate) map.addControl(new maplibregl.GeolocateControl({ positionOptions: { enableHighAccuracy: true } }), "bottom-right");
    map.touchZoomRotate.disableRotation();
    map.on("load", () => {
      const ramp = dark ? ISO_COLORS_DARK : ISO_COLORS;
      const ink = dark ? "#F4EFE6" : "#14172E";
      const signal = dark ? "#ff6a45" : "#c2381a";
      for (const id of ["iso", "hotspots", "stations", "sensitive", "cases", "pins", "routes", "places", "cells", "air"]) map.addSource(id, { type: "geojson", data: EMPTY });
      map.addLayer({ id: "iso-fill", type: "fill", source: "iso", paint: {
        "fill-color": ["step", ["get", "db"], ramp[0], ...ISOPHONES.slice(1).flatMap((v, i) => [v, ramp[i + 1]])],
        "fill-opacity": 0.55 } }, "road-label");
      map.addLayer({ id: "iso-line", type: "line", source: "iso", paint: {
        "line-color": ink, "line-opacity": ["interpolate", ["linear"], ["get", "db"], 45, 0.25, 80, 0.8],
        "line-width": ["case", ["==", ["%", ["get", "db"], 10], 0], 1.2, 0.6] } });
      map.addLayer({ id: "iso-label", type: "symbol", source: "iso", filter: ["==", ["%", ["get", "db"], 10], 0], minzoom: 12,
        layout: { "symbol-placement": "line", "text-field": ["concat", ["to-string", ["get", "db"]], " dB"], "text-font": ["Noto Sans Regular"], "text-size": 10 },
        paint: { "text-color": ink, "text-halo-color": dark ? "#14172E" : "#F4EFE6", "text-halo-width": 1.5 } });
      map.addLayer({ id: "hotspots-fill", type: "fill", source: "hotspots", paint: { "fill-color": signal, "fill-opacity": 0.08 } });
      map.addLayer({ id: "hotspots-line", type: "line", source: "hotspots", paint: { "line-color": signal, "line-width": 2, "line-dasharray": [4, 2] } });
      map.addLayer({ id: "hotspots-rank", type: "symbol", source: "hotspots",
        layout: { "text-field": ["concat", "#", ["to-string", ["get", "rank"]]], "text-font": ["Noto Sans Bold"], "text-size": 12 },
        paint: { "text-color": signal, "text-halo-color": dark ? "#14172E" : "#F4EFE6", "text-halo-width": 2 } });
      map.addLayer({ id: "routes-line", type: "line", source: "routes", layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": ink, "line-width": ["case", ["get", "primary"], 5, 2.5], "line-opacity": ["case", ["get", "primary"], 1, 0.45],
          "line-dasharray": ["case", ["get", "primary"], ["literal", [1, 0]], ["literal", [2, 1.5]]] } });
      map.addLayer({ id: "cases-circle", type: "circle", source: "cases", paint: {
        "circle-radius": ["interpolate", ["linear"], ["get", "complaint_count"], 1, 5, 20, 14],
        "circle-color": "transparent", "circle-stroke-color": ink, "circle-stroke-width": 1.5 } });
      map.addLayer({ id: "sensitive-circle", type: "circle", source: "sensitive", paint: {
        "circle-radius": 6, "circle-color": signal, "circle-stroke-color": dark ? "#14172E" : "#F4EFE6", "circle-stroke-width": 2 } });
      map.addLayer({ id: "stations-circle", type: "circle", source: "stations", paint: {
        "circle-radius": 7, "circle-color": dark ? "#14172E" : "#F4EFE6", "circle-stroke-color": ink, "circle-stroke-width": 2.5 } });
      map.addLayer({ id: "stations-dot", type: "circle", source: "stations", paint: { "circle-radius": 2.5, "circle-color": ink } });
      const halo = dark ? "#14172E" : "#F4EFE6";
      map.addLayer({ id: "cells-circle", type: "circle", source: "cells", paint: {
        "circle-radius": ["interpolate", ["linear"], ["zoom"], 8, 2, 12, 5, 16, 10],
        "circle-color": ["step", ["get", "db"], ramp[0], ...ISOPHONES.slice(1).flatMap((v, i) => [v, ramp[i + 1]])],
        "circle-stroke-color": ink, "circle-stroke-width": 0.5, "circle-opacity": 0.9 } });
      map.addLayer({ id: "places-circle", type: "circle", source: "places", paint: {
        "circle-radius": ["interpolate", ["linear"], ["get", "logt"], 0, 4, 6, 13],
        "circle-color": ["match", ["get", "tier"], "modelled", dark ? "#9DB4FF" : "#3A3F8F", "measured", dark ? "#B8A1FF" : "#9DB4FF", "rgba(0,0,0,0)"],
        "circle-stroke-color": ["match", ["get", "tier"], "sparse", dark ? "#B8A1FF" : "#3A3F8F", halo],
        "circle-stroke-width": ["match", ["get", "tier"], "sparse", 2, 1.5] } });
      map.addLayer({ id: "air-circle", type: "circle", source: "air", paint: {
        "circle-radius": ["interpolate", ["linear"], ["zoom"], 3, 4, 6, 9, 9, 16],
        "circle-color": ["match", ["get", "cat"], NAQI_CATEGORIES[0], NAQI_COLORS.good, ...NAQI_CATEGORIES.slice(1).flatMap((c) => [c, NAQI_COLORS[c]]), NAQI_NONE],
        "circle-opacity": 0.85, "circle-stroke-color": ink, "circle-stroke-width": 0.6 } });
      map.addLayer({ id: "pins", type: "circle", source: "pins", paint: {
        "circle-radius": 8, "circle-color": ink, "circle-stroke-color": dark ? "#14172E" : "#F4EFE6", "circle-stroke-width": 3 } });
      setLoaded(true);
    });
    const clickable: [string, LayerKey | ExtraKey][] = [["air-circle", "air"], ["places-circle", "place"], ["stations-circle", "stations"], ["sensitive-circle", "sensitive"], ["cases-circle", "cases"], ["hotspots-fill", "hotspots"]];
    map.on("click", (e) => {
      const hit = map.queryRenderedFeatures(e.point, { layers: clickable.map(([id]) => id).filter((id) => map.getLayer(id)) })[0];
      if (hit && handlers.current.onFeature) {
        const layer = clickable.find(([id]) => id === hit.layer.id)![1];
        handlers.current.onFeature({ layer, props: hit.properties as Record<string, unknown> });
        return;
      }
      handlers.current.onPick?.(e.lngLat.lng, e.lngLat.lat);
    });
    for (const [id] of clickable) {
      map.on("mouseenter", id, () => (map.getCanvas().style.cursor = "pointer"));
      map.on("mouseleave", id, () => (map.getCanvas().style.cursor = ""));
    }
    mapRef.current = map;
    created = map;
    }).catch(() => { if (!cancelled) handlers.current.onFail?.(); });
    return () => { cancelled = true; created?.remove(); mapRef.current = null; setLoaded(false); };
    // bbox is stable per city; theme recreates the map
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dark, city]);

  useEffect(() => { mapRef.current?.getCanvas().setAttribute("aria-label", label); }, [label, loaded]);

  // contours: fetch band, morph from the previous grid over 700 ms
  useEffect(() => {
    const map = mapRef.current;
    if (!loaded || !map || layers.contours === false) {
      if (map && loaded) setData(map, "iso", EMPTY);
      return;
    }
    let raf = 0, cancelled = false;
    getSurface(city, band).then((got) => {
      if (cancelled) return;
      handlers.current.onBandMissing?.(got === "model" ? "model" : got === null ? "band" : false);
      if (!got || got === "model") { setData(map, "iso", EMPTY); gridRef.current = null; return; }
      const r = got;
      const target = toGrid(r);
      const prev = gridRef.current;
      const reduce = stillRef.current || matchMedia("(prefers-reduced-motion: reduce)").matches;
      if (!prev || prev.grid.length !== target.length || reduce) {
        setData(map, "iso", isophones(target, r));
        gridRef.current = { grid: target, raster: r };
        return;
      }
      const t0 = performance.now();
      const frame = (now: number) => {
        const t = Math.min(1, (now - t0) / 700);
        const eased = t < 0.5 ? 2 * t * t : 1 - (-2 * t + 2) ** 2 / 2;
        const g = lerpGrid(prev.grid, target, eased);
        setData(map, "iso", isophones(g, r));
        if (t < 1 && !cancelled) raf = requestAnimationFrame(frame);
        else gridRef.current = { grid: target, raster: r };
      };
      raf = requestAnimationFrame(frame);
    });
    return () => { cancelled = true; cancelAnimationFrame(raf); };
  }, [city, band, loaded, layers.contours]);

  // overlay layers
  useEffect(() => {
    const map = mapRef.current;
    if (!loaded || !map) return;
    const urls: Record<Exclude<LayerKey, "contours">, string> = {
      hotspots: `/cities/${city}/hotspots`, stations: `/stations?city=${city}`,
      sensitive: `/cities/${city}/sensitive-alerts`, cases: `/cities/${city}/cases`,
    };
    for (const [key, url] of Object.entries(urls) as [Exclude<LayerKey, "contours">, string][]) {
      if (layers[key]) api<FeatureCollection>(url).then((fc) => setData(map, key, fc)).catch(() => setData(map, key, EMPTY));
      else setData(map, key, EMPTY);
    }
  }, [city, loaded, layers.hotspots, layers.stations, layers.sensitive, layers.cases]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const map = mapRef.current;
    if (!loaded || !map) return;
    setData(map, "pins", { type: "FeatureCollection", features: pins.map((p) => ({ type: "Feature", properties: { label: p.label }, geometry: { type: "Point", coordinates: [p.lon, p.lat] } })) });
  }, [pins, loaded]);

  useEffect(() => {
    const map = mapRef.current;
    if (!loaded || !map) return;
    setData(map, "routes", routes ?? EMPTY);
  }, [routes, loaded]);

  useEffect(() => {
    const map = mapRef.current;
    if (map && loaded && pins.length === 1) map.easeTo({ center: [pins[0].lon, pins[0].lat], zoom: Math.max(map.getZoom(), 14), animate: !stillRef.current });
  }, [pins, loaded]);

  useEffect(() => {
    const map = mapRef.current;
    if (!loaded || !map) return;
    setData(map, "places", fc((places ?? []).map((p) => point(p.centroid[0], p.centroid[1], { id: p.id, name: p.name, tier: p.tier, logt: Math.log10(1 + (p.stats?.tracks ?? 0)) }))));
  }, [places, loaded]);

  useEffect(() => {
    const map = mapRef.current;
    if (!loaded || !map) return;
    setData(map, "cells", fc((cells ?? []).flatMap((c) => {
      const db = cellPeriod === "day" ? c.laeq_day : c.laeq_night;
      return db === null || db === undefined ? [] : [point(c.lon, c.lat, { db })];
    })));
  }, [cells, cellPeriod, loaded]);

  useEffect(() => {
    const map = mapRef.current;
    if (!loaded || !map) return;
    setData(map, "air", fc((air ?? []).map((a, i) => point(a.lon, a.lat, { i, cat: resolveCategory(a.category, a.naqi) ?? "unknown" }))));
  }, [air, loaded]);

  const focusKey = focus?.key;
  useEffect(() => {
    const map = mapRef.current;
    if (!loaded || !map || !focus) return;
    map.fitBounds(focus.bbox, { padding: 30, maxZoom: 13, animate: !stillRef.current });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusKey, loaded]);

  return <div ref={el} className="map" />;
}
