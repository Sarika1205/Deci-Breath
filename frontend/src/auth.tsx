import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api, hasSessionHint, post } from "./lib/api";

export type Role = "citizen" | "contributor" | "official" | "admin";
export interface User { id: string; email: string; display_name: string; role: Role; organisation: string | null; email_verified: boolean; locale: string; /** false for accounts made with Google sign-in only. */ has_password?: boolean }

interface AuthState { user: User | null; ready: boolean; setUser: (u: User | null) => void; refresh: () => Promise<void>; signOut: () => Promise<void> }
const Ctx = createContext<AuthState>({ user: null, ready: false, setUser: () => undefined, refresh: async () => undefined, signOut: async () => undefined });
export const useAuth = () => useContext(Ctx);

const RANK: Record<Role, number> = { citizen: 0, contributor: 1, official: 2, admin: 3 };
export const atLeast = (u: User | null, r: Role) => !!u && u.email_verified && RANK[u.role] >= RANK[r];

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [ready, setReady] = useState(false);
  const refresh = useCallback(async () => {
    if (!hasSessionHint()) { setUser(null); setReady(true); return; }
    try { setUser(await api<User>("/auth/me")); } catch { setUser(null); } finally { setReady(true); }
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);
  const signOut = async () => { await post("/auth/logout").catch(() => undefined); setUser(null); };
  return <Ctx.Provider value={{ user, ready, setUser, refresh, signOut }}>{children}</Ctx.Provider>;
}
