import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { api } from "./api";

export interface City {
  id: string; name: string; name_ta: string; state: string; bbox: [number, number, number, number];
  model: null | { run_id: number; built_at: string; n_points: number; n_tracks: number; n_cells: number; n_hotspots: number; bands: string[]; date_range: [string, string] };
}

/** Shipped so the map can draw before the API answers; the API remains the source of truth. */
const FALLBACK: City[] = [
  { id: "chennai", name: "Chennai", name_ta: "சென்னை", state: "Tamil Nadu", bbox: [80.1, 12.85, 80.33, 13.2], model: null },
  { id: "bengaluru", name: "Bengaluru", name_ta: "பெங்களூரு", state: "Karnataka", bbox: [77.45, 12.83, 77.78, 13.14], model: null },
];

interface CityState { cities: City[]; city: City; setCity: (id: string) => void }
const Ctx = createContext<CityState>({ cities: FALLBACK, city: FALLBACK[0], setCity: () => undefined });
export const useCity = () => useContext(Ctx);

export function CityProvider({ children }: { children: ReactNode }) {
  const [cities, setCities] = useState<City[]>(FALLBACK);
  const [id, setId] = useState(() => localStorage.getItem("maunam.city") ?? "chennai");
  useEffect(() => { api<City[]>("/cities").then(setCities).catch(() => undefined); }, []);
  const city = cities.find((c) => c.id === id) ?? cities[0];
  const setCity = (v: string) => { localStorage.setItem("maunam.city", v); setId(v); };
  return <Ctx.Provider value={{ cities, city, setCity }}>{children}</Ctx.Provider>;
}

export const ThemeCtx = createContext(false);
