/** Data page helpers: the GET /sources and GET /legal shapes, grouping and date formatting. */

/** One row of GET /sources. Fields after `record_count` were added in v2 and may be missing on older servers. */
export interface Source {
  id: string; name: string; publisher?: string | null; url?: string | null; licence: string; licence_url?: string | null;
  provenance: string; status: string; notes?: string | null; retrieved_at?: string | null; record_count?: number | null;
  kind?: string; coverage?: string | null; updates?: string | null;
  live?: { status?: string; stale?: boolean; generated_at?: string | null; latest_hour?: string | null; points_total?: number; points_with_data?: number | null; configured?: boolean };
}
export interface NaaqsRow { pollutant: string; label: string; unit: string; annual: number | null; day24: number | null; hour8: number | null; hour1: number | null; annual_sensitive_area: number | null; modelled_here: boolean }
export interface NaqiBand { key: string; label: string; colour: string; lower: number; upper: number; health: string }
export interface Legal {
  limits: Record<string, { day: number; night: number }>; instrument?: string; day?: string; night?: string; unit?: string;
  air?: {
    naaqs: { instrument: string; url: string; limits: NaaqsRow[] };
    naqi: { instrument: string; url: string; categories: NaqiBand[]; breakpoints: Record<string, { ranges: string[] }> };
  };
}

export const GROUPS = ["air", "noise", "standard", "service"] as const;
export type Group = (typeof GROUPS)[number];
/** Statuses the Data page has words for (data.status.*). */
export const STATUS_KEYS = ["live", "verified", "degraded", "stale", "warming-up", "error", "not-configured", "reference", "in-use", "validation-only", "unavailable"] as const;
export const WARN_STATUSES = new Set(["degraded", "stale", "error", "not-configured", "unavailable"]);
/** Checked but not shown to anyone: listed separately so they are never mistaken for map data. */
const NOT_USED = new Set(["unavailable", "validation-only"]);

/** Rows without a kind (servers before v2) were all noise datasets; base data sits with the services. */
export function groupOf(s: Pick<Source, "kind">): Group {
  if (s.kind === "base") return "service";
  return (GROUPS as readonly string[]).includes(s.kind ?? "") ? (s.kind as Group) : "noise";
}

export function splitSources(rows: unknown): { groups: [Group, Source[]][]; notUsed: Source[] } {
  const list = Array.isArray(rows) ? (rows as Source[]).filter((r) => r && typeof r.id === "string") : [];
  const used = list.filter((r) => !NOT_USED.has(r.status));
  return {
    groups: GROUPS.map((g) => [g, used.filter((r) => groupOf(r) === g)] as [Group, Source[]]).filter(([, xs]) => xs.length > 0),
    notUsed: list.filter((r) => NOT_USED.has(r.status)),
  };
}

/** "20 Dec 2026, 10:46 am IST" in the reader's language, or null if missing or unparseable. */
export function formatWhen(iso: string | null | undefined, lang: string): string | null {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  try {
    return `${d.toLocaleString(lang, { dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Kolkata" })} IST`;
  } catch {
    return `${d.toISOString().slice(0, 16).replace("T", " ")} UTC`;
  }
}
