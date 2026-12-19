import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

const KEY = "anila.lowData";
interface Conn { saveData?: boolean; effectiveType?: string; addEventListener?: (t: string, f: () => void) => void; removeEventListener?: (t: string, f: () => void) => void }

/** True when the browser reports Data Saver or a 2G/3G-class connection. */
export function connectionLooksSlow(conn: Conn | undefined): boolean {
  if (!conn) return false;
  return !!conn.saveData || ["slow-2g", "2g", "3g"].includes(conn.effectiveType ?? "");
}

/** Stored choice wins; with none stored, follow the connection. */
export function resolveLowData(stored: string | null, slow: boolean): { on: boolean; auto: boolean } {
  if (stored === "1") return { on: true, auto: false };
  if (stored === "0") return { on: false, auto: false };
  return { on: slow, auto: slow };
}

interface LowDataState { on: boolean; auto: boolean; set: (on: boolean) => void }
const Ctx = createContext<LowDataState>({ on: false, auto: false, set: () => undefined });
export const useLowData = () => useContext(Ctx);

const conn = () => (navigator as Navigator & { connection?: Conn }).connection;
const read = () => { try { return localStorage.getItem(KEY); } catch { return null; } };

export function LowDataProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState(() => resolveLowData(read(), connectionLooksSlow(conn())));
  useEffect(() => {
    const c = conn();
    if (!c?.addEventListener) return;
    const f = () => setState(resolveLowData(read(), connectionLooksSlow(c)));
    c.addEventListener("change", f);
    return () => c.removeEventListener?.("change", f);
  }, []);
  useEffect(() => { document.documentElement.dataset.lowData = state.on ? "on" : "off"; }, [state.on]);
  const set = (on: boolean) => {
    try { localStorage.setItem(KEY, on ? "1" : "0"); } catch { /* ignore */ }
    setState({ on, auto: false });
  };
  return <Ctx.Provider value={{ ...state, set }}>{children}</Ctx.Provider>;
}
