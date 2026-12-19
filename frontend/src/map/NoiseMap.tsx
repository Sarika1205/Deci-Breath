import maplibregl, { type GeoJSONSource, type Map as MLMap } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import type { FeatureCollection } from "geojson";
import { useEffect, useRef, useState } from "react";
import { api } from "../lib/api";
import { ISOPHONES, isophones, lerpGrid, toGrid, type Raster } from "../lib/contours";
import { ISO_COLORS, ISO_COLORS_DARK, paperStyle } from "./style";

export type LayerKey = "contours" | "hotspots" | "stations" | "sensitive" | "cases";
export interface Pin { lon: number; lat: number; label: string }
export interface PickedFeature { layer: LayerKey; props: Record<string, unknown> }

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
  onBandMissing?: (missing: boolean) => void;
  label?: string;
}

const EMPTY: FeatureCollection = { type: "FeatureCollection", features: [] };
const surfaceCache = new Map<string, Promise<Raster | null>>();

function getSurface(city: string, band: string): Promise<Raster | null> {
  const key = `${city}/${band}`;
  if (!surfaceCache.has(key)) surfaceCache.set(key, api<Raster>(`/cities/${city}/surface/${band}`).catch(() => null));
  return surfaceCache.get(key)!;
}

function setData(map: MLMap, id: string, data: FeatureCollection) {
  (map.getSource(id) as GeoJSONSource | undefined)?.setData(data);
}

export function NoiseMap({ city, bbox, band = "night", layers = {}, dark, pins = [], routes, onPick, onFeature, onBandMissing, label = "Noise map" }: Props) {
  const el = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MLMap | null>(null);
  const [loaded, setLoaded] = useState(false);
  const gridRef = useRef<{ grid: Float64Array; raster: Raster } | null>(null);
  const handlers = useRef({ onPick, onFeature, onBandMissing });
  handlers.current = { onPick, onFeature, onBandMissing };

  // create map (re-created on theme switch so the basemap repaints cleanly)
  useEffect(() => {
    if (!el.current) return;
    const map = new maplibregl.Map({
      container: el.current, style: paperStyle(dark), bounds: bbox, fitBoundsOptions: { padding: 20 },
      attributionControl: { compact: true }, maxPitch: 0, dragRotate: false,
      // MapLibre labels its focusable canvas as the map region; give it our name so there is exactly one.
      locale: { "Map.Title": label },
    });
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "bottom-right");
    map.addControl(new maplibregl.GeolocateControl({ positionOptions: { enableHighAccuracy: true } }), "bottom-right");
    map.touchZoomRotate.disableRotation();
    map.on("load", () => {
      const ramp = dark ? ISO_COLORS_DARK : ISO_COLORS;
      const ink = dark ? "#efe8d8" : "#1d1b16";
      const signal = dark ? "#ff6a45" : "#c2381a";
      for (const id of ["iso", "hotspots", "stations", "sensitive", "cases", "pins", "routes"]) map.addSource(id, { type: "geojson", data: EMPTY });
      map.addLayer({ id: "iso-fill", type: "fill", source: "iso", paint: {
        "fill-color": ["step", ["get", "db"], ramp[0], ...ISOPHONES.slice(1).flatMap((v, i) => [v, ramp[i + 1]])],
        "fill-opacity": 0.55 } }, "road-label");
      map.addLayer({ id: "iso-line", type: "line", source: "iso", paint: {
        "line-color": ink, "line-opacity": ["interpolate", ["linear"], ["get", "db"], 45, 0.25, 80, 0.8],
        "line-width": ["case", ["==", ["%", ["get", "db"], 10], 0], 1.2, 0.6] } });
      map.addLayer({ id: "iso-label", type: "symbol", source: "iso", filter: ["==", ["%", ["get", "db"], 10], 0], minzoom: 12,
        layout: { "symbol-placement": "line", "text-field": ["concat", ["to-string", ["get", "db"]], " dB"], "text-font": ["Noto Sans Regular"], "text-size": 10 },
        paint: { "text-color": ink, "text-halo-color": dark ? "#17150f" : "#f4efe4", "text-halo-width": 1.5 } });
      map.addLayer({ id: "hotspots-fill", type: "fill", source: "hotspots", paint: { "fill-color": signal, "fill-opacity": 0.08 } });
      map.addLayer({ id: "hotspots-line", type: "line", source: "hotspots", paint: { "line-color": signal, "line-width": 2, "line-dasharray": [4, 2] } });
      map.addLayer({ id: "hotspots-rank", type: "symbol", source: "hotspots",
        layout: { "text-field": ["concat", "#", ["to-string", ["get", "rank"]]], "text-font": ["Noto Sans Bold"], "text-size": 12 },
        paint: { "text-color": signal, "text-halo-color": dark ? "#17150f" : "#f4efe4", "text-halo-width": 2 } });
      map.addLayer({ id: "routes-line", type: "line", source: "routes", layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": ink, "line-width": ["case", ["get", "primary"], 5, 2.5], "line-opacity": ["case", ["get", "primary"], 1, 0.45],
          "line-dasharray": ["case", ["get", "primary"], ["literal", [1, 0]], ["literal", [2, 1.5]]] } });
      map.addLayer({ id: "cases-circle", type: "circle", source: "cases", paint: {
        "circle-radius": ["interpolate", ["linear"], ["get", "complaint_count"], 1, 5, 20, 14],
        "circle-color": "transparent", "circle-stroke-color": ink, "circle-stroke-width": 1.5 } });
      map.addLayer({ id: "sensitive-circle", type: "circle", source: "sensitive", paint: {
        "circle-radius": 6, "circle-color": signal, "circle-stroke-color": dark ? "#17150f" : "#f4efe4", "circle-stroke-width": 2 } });
      map.addLayer({ id: "stations-circle", type: "circle", source: "stations", paint: {
        "circle-radius": 7, "circle-color": dark ? "#17150f" : "#f4efe4", "circle-stroke-color": ink, "circle-stroke-width": 2.5 } });
      map.addLayer({ id: "stations-dot", type: "circle", source: "stations", paint: { "circle-radius": 2.5, "circle-color": ink } });
      map.addLayer({ id: "pins", type: "circle", source: "pins", paint: {
        "circle-radius": 8, "circle-color": ink, "circle-stroke-color": dark ? "#17150f" : "#f4efe4", "circle-stroke-width": 3 } });
      setLoaded(true);
    });
    const clickable: [string, LayerKey][] = [["stations-circle", "stations"], ["sensitive-circle", "sensitive"], ["cases-circle", "cases"], ["hotspots-fill", "hotspots"]];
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
    return () => { map.remove(); mapRef.current = null; setLoaded(false); };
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
    getSurface(city, band).then((r) => {
      if (cancelled) return;
      handlers.current.onBandMissing?.(r === null);
      if (!r) return;
      const target = toGrid(r);
      const prev = gridRef.current;
      const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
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
    if (map && loaded && pins.length === 1) map.easeTo({ center: [pins[0].lon, pins[0].lat], zoom: Math.max(map.getZoom(), 14) });
  }, [pins, loaded]);

  return <div ref={el} className="map" />;
}
