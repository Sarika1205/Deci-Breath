import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Navigate } from "react-router-dom";
import { atLeast, useAuth } from "../auth";
import { Icon } from "../components/Icon";
import { LineChart, type Series } from "../components/LineChart";
import { Badge, Db, Empty, ErrorState, Skeleton, useToast } from "../components/ui";
import { patch } from "../lib/api";
import { useCity } from "../lib/city";
import { useFetch } from "../lib/useFetch";

interface Overview { [k: string]: number | string | null }
interface Hot { id: number; rank: number; label: string; zone_class: string | null; laeq_night: number; exceed_night: number; open_cases: number; complaints: number; provenance: string }
interface Case { id: string; ref: string; category: string; status: string; priority: number; complaint_count: number; last_at: string; zone?: string }
interface CaseDetail extends Case { allowed_next: string[]; complaints: { id: string; description: string; occurred_at: string }[]; events: { at: string; from: string | null; to: string; note: string | null; by: string }[] }
interface Trends { official_stations: { name: string; zone_class: string; year: number; period: string; leq_db: number }[]; crowd_monthly: { month: string; period: string; leq_db: number }[] }

export default function DashboardPage() {
  const { t } = useTranslation();
  const { user, ready } = useAuth();
  const { city } = useCity();
  const toast = useToast();
  const [status, setStatus] = useState("");
  const [sort, setSort] = useState("priority");
  const [open, setOpen] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const ok = atLeast(user, "official");
  const ov = useFetch<Overview>(ok ? `/dashboard/${city.id}/overview` : null);
  const hot = useFetch<Hot[]>(ok ? `/dashboard/${city.id}/hotspots` : null);
  const cases = useFetch<Case[]>(ok ? `/dashboard/${city.id}/cases?sort=${sort}${status ? `&status=${status}` : ""}` : null);
  const detail = useFetch<CaseDetail>(open ? `/dashboard/cases/${open}` : null);
  const trends = useFetch<Trends>(ok ? `/dashboard/${city.id}/trends` : null);

  if (!ready) return <div className="page"><Skeleton lines={8} /></div>;
  if (!ok) return <Navigate to="/signin?next=/dashboard" replace />;

  const move = async (c: Case, next: string) => {
    try {
      const r = await patch<{ previous: string }>(`/dashboard/cases/${c.id}`, { status: next, note });
      setNote(""); cases.reload(); detail.reload();
      toast(`${c.ref}: ${t(`status.${next}`)}`, async () => { try { await patch(`/dashboard/cases/${c.id}`, { status: r.previous, note: "Undo" }); } catch (e) { toast((e as Error).message); } finally { cases.reload(); detail.reload(); } });
    } catch (e) { toast((e as Error).message); }
  };

  const series: Series[] = [];
  if (trends.data) {
    const by = new Map<string, Series>();
    for (const s of trends.data.official_stations.filter((x) => x.period === "night")) {
      if (!by.has(s.name)) by.set(s.name, { label: s.name, points: [] });
      by.get(s.name)!.points.push({ x: s.year, y: s.leq_db });
    }
    series.push(...[...by.values()].slice(0, 5));
  }

  return (
    <div className="page wide">
      <span className="eyebrow">{city.name} · {user?.organisation}</span>
      <h1>Noise cell dashboard</h1>
      {ov.data && <div className="stats">{Object.entries(ov.data).filter(([, v]) => typeof v === "number").slice(0, 6).map(([k, v]) =>
        <div className="stat" key={k}><span className="value">{v}</span><span className="label">{k.replace(/_/g, " ")}</span></div>)}</div>}

      <section>
        <h2>Ranked hotspots <Badge kind="crowd" /></h2>
        {hot.loading ? <Skeleton lines={5} /> : hot.error ? <ErrorState message={hot.error} onRetry={hot.reload} /> : !hot.data?.length ? <Empty title="No hotspots computed for this city yet" /> : (
          <div className="table-wrap"><table className="data">
            <thead><tr><th>#</th><th>Area</th><th>Zone</th><th>Night LAeq</th><th>Over limit</th><th>Open cases</th><th>Evidence</th></tr></thead>
            <tbody>{hot.data.map((h) => <tr key={h.id}><td className="mono">{h.rank}</td><td>{h.label}</td><td>{h.zone_class ? t(`zone.${h.zone_class}`, { defaultValue: h.zone_class }) : "—"}</td><td><Db value={h.laeq_night} /></td>
              <td className="db over">+{h.exceed_night.toFixed(1)}</td><td className="mono">{h.open_cases} / {h.complaints}</td>
              <td className="nowrap"><a href={`/api/v1/dashboard/hotspots/${h.id}/evidence.pdf`} download>PDF</a> · <a href={`/api/v1/dashboard/hotspots/${h.id}/evidence.csv`} download>CSV</a></td></tr>)}</tbody>
          </table></div>)}
      </section>

      <section className="split">
        <div>
          <h2>Triage queue</h2>
          <div style={{ display: "flex", gap: 8, marginBottom: 8 }}>
            <select aria-label="Status filter" value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="">All open</option>{["new", "triaged", "investigating", "action_taken", "resolved", "rejected"].map((s) => <option key={s} value={s}>{t(`status.${s}`)}</option>)}
            </select>
            <select aria-label="Sort" value={sort} onChange={(e) => setSort(e.target.value)}>
              <option value="priority">Priority</option><option value="recent">Most recent</option><option value="reports">Most reports</option>
            </select>
          </div>
          {cases.loading ? <Skeleton lines={5} /> : cases.error ? <ErrorState message={cases.error} onRetry={cases.reload} /> : !cases.data?.length ? <Empty title="Queue is clear" icon="check" /> : (
            <ul className="list">{cases.data.map((c) => <li key={c.id}>
              <button className="btn ghost" style={{ textAlign: "left" }} aria-expanded={open === c.id} onClick={() => { setOpen(open === c.id ? null : c.id); setNote(""); }}>
                <span className="mono">{c.ref}</span> {t(`cat.${c.category}`)} · {c.complaint_count} reports</button>
              <span className="badge">{t(`status.${c.status}`)}</span></li>)}</ul>)}
        </div>
        <div>
          {open && (detail.loading ? <Skeleton lines={6} /> : detail.data && <article className="card">
            <h3><span className="mono">{detail.data.ref}</span> · {t(`status.${detail.data.status}`)}</h3>
            <div className="field"><label htmlFor="case-note">Note for the case history (optional)</label>
              <textarea id="case-note" rows={2} maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} /></div>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }} role="group" aria-label="Move case to">{detail.data.allowed_next.map((n) =>
              <button key={n} className="btn secondary" onClick={() => move(detail.data!, n)}>{t(`status.${n}`)}</button>)}</div>
            <h4>Complaints</h4>
            <ul className="list">{detail.data.complaints.map((c) => <li key={c.id}><span>{c.description}</span><span className="mono small">{c.occurred_at.slice(0, 16).replace("T", " ")}</span></li>)}</ul>
            <h4>History</h4>
            <ul className="list">{detail.data.events.map((e, i) => <li key={i}><span>{e.from ? `${t(`status.${e.from}`)} → ` : ""}{t(`status.${e.to}`)}{e.note ? ` — ${e.note}` : ""}</span><span className="mono small">{e.at.slice(0, 16).replace("T", " ")}</span></li>)}</ul>
          </article>)}
          <h2>Night levels at CPCB stations <Badge kind="official" /></h2>
          {trends.loading ? <Skeleton /> : series.length ? <LineChart series={series} limit={45} /> : <Empty title="No station trend data" icon="station" />}
        </div>
      </section>
      <p className="small muted"><Icon name="download" /> Evidence packs combine crowd measurements, the noise model, nearby sensitive sites and complaints for one hotspot.</p>
    </div>
  );
}
