import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { api } from "./api";

export interface City {
  id: string; name: string; state: string; bbox: [number, number, number, number];
  model: null | { run_id: number; built_at: string; n_points: number; n_tracks: number; n_cells: number; n_hotspots: number; bands: string[]; date_range: [string, string] };
}

/** Shipped so the map can draw before the API answers; the API remains the source of truth. */
const FALLBACK: City[] = [
  { id: "chennai", name: "Chennai", state: "Tamil Nadu", bbox: [80.1, 12.85, 80.33, 13.2], model: null },
  { id: "bengaluru", name: "Bengaluru", state: "Karnataka", bbox: [77.45, 12.83, 77.78, 13.14], model: null },
];

/** `city` is the modelled city for city-only features (contours, address report, routes).
 * `chosen` says whether the person picked it; India-wide views should not assume Chennai otherwise. */
interface CityState { cities: City[]; city: City; setCity: (id: string) => void; chosen: boolean }
const Ctx = createContext<CityState>({ cities: FALLBACK, city: FALLBACK[0], setCity: () => undefined, chosen: false });
export const useCity = () => useContext(Ctx);

export function CityProvider({ children }: { children: ReactNode }) {
  const [cities, setCities] = useState<City[]>(FALLBACK);
  const [saved, setSaved] = useState<string | null>(() => { try { return localStorage.getItem("decibreath.city"); } catch { return null; } });
  const id = saved ?? "chennai";
  useEffect(() => { api<City[]>("/cities").then(setCities).catch(() => undefined); }, []);
  const city = cities.find((c) => c.id === id) ?? cities[0];
  const setCity = (v: string) => { try { localStorage.setItem("decibreath.city", v); } catch { /* private mode */ } setSaved(v); };
  return <Ctx.Provider value={{ cities, city, setCity, chosen: saved !== null }}>{children}</Ctx.Provider>;
}

export const ThemeCtx = createContext(false);
