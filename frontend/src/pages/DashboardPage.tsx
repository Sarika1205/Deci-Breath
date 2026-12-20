import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, Navigate } from "react-router-dom";
import { atLeast, useAuth } from "../auth";
import { Icon } from "../components/Icon";
import { LineChart, type Series } from "../components/LineChart";
import { Badge, Db, Empty, ErrorState, Skeleton, useToast } from "../components/ui";
import { patch } from "../lib/api";
import { useCity } from "../lib/city";
import { localStamp } from "../lib/dates";
import { errorText } from "../lib/errors";
import { useFetch } from "../lib/useFetch";

interface Overview {
  run: { id: number; built_at: string; metrics: Record<string, unknown> };
  cases_by_status: Record<string, number>;
  complaints_weekly: { week: string; n: number }[];
  sensitive_sites_in_hotspots: number;
}
interface Hot { id: number; rank: number; label: string; zone_class: string | null; laeq_night: number | null; exceed_night: number | null; open_cases: number; complaints: number }
interface Case { id: number; ref: string; category: string; status: string; priority: number; complaint_count: number; last_at: string }
interface CaseDetail extends Case { allowed_next: string[]; complaints: { id: string; description: string; occurred_at: string }[]; events: { at: string; from: string | null; to: string; note: string | null; by: string }[] }
interface Trends { official_stations: { name: string; zone_class: string; year: number; period: string; leq_db: number }[] }
interface Moved { previous: string; can_undo?: boolean }

const OPEN = ["new", "triaged", "investigating", "action_taken"];
const STATUSES = [...OPEN, "resolved", "rejected"];

export default function DashboardPage() {
  const { t, i18n } = useTranslation();
  const stamp = (iso: string) => localStamp(iso, i18n.language);
  const { user, ready } = useAuth();
  const { cities, city, setCity } = useCity();
  const toast = useToast();
  const [status, setStatus] = useState("");
  const [sort, setSort] = useState("priority");
  const [open, setOpen] = useState<number | null>(null);
  const [note, setNote] = useState("");
  const [moving, setMoving] = useState(false);
  const ok = atLeast(user, "official");
  const ov = useFetch<Overview>(ok ? `/dashboard/${city.id}/overview` : null);
  const hot = useFetch<Hot[]>(ok ? `/dashboard/${city.id}/hotspots` : null);
  const cases = useFetch<Case[]>(ok ? `/dashboard/${city.id}/cases?sort=${sort}${status ? `&status=${status}` : ""}` : null);
  const detail = useFetch<CaseDetail>(ok && open !== null ? `/dashboard/cases/${open}` : null);
  const trends = useFetch<Trends>(ok ? `/dashboard/${city.id}/trends` : null);
  // A case from another city must not stay open after switching cities.
  useEffect(() => { setOpen(null); setNote(""); }, [city.id]);

  if (!ready) return <div className="page"><Skeleton lines={8} /></div>;
  if (!ok) return <Navigate to="/signin?next=/dashboard" replace />;

  const move = async (c: CaseDetail, next: string) => {
    setMoving(true);
    try {
      const r = await patch<Moved>(`/dashboard/cases/${c.id}`, { status: next, note });
      setNote(""); cases.reload(); detail.reload();
      const undo = r.can_undo ? async () => {
        try { await patch(`/dashboard/cases/${c.id}`, { status: r.previous, note: t("dash.undoNote") }); }
        catch (e) { toast(errorText(e, t)); }
        finally { cases.reload(); detail.reload(); }
      } : undefined;
      toast(`${c.ref}: ${t(`status.${next}`)}`, undo);
    } catch (e) { toast(errorText(e, t)); cases.reload(); detail.reload(); }
    finally { setMoving(false); }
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

  // 503 = this city's noise model hasn't been built yet: say so plainly instead of showing an error.
  const noModel = ov.status === 503 || hot.status === 503 || !city.model;
  const stats: [string, number][] = ov.data ? [
    [t("dash.openCases"), OPEN.reduce((n, s) => n + (ov.data!.cases_by_status[s] ?? 0), 0)],
    [t("dash.complaints12w"), ov.data.complaints_weekly.reduce((n, w) => n + w.n, 0)],
    ...(typeof ov.data.run.metrics.n_hotspots === "number" ? [[t("dash.hotspots"), ov.data.run.metrics.n_hotspots] as [string, number]] : []),
    [t("dash.sensitive"), ov.data.sensitive_sites_in_hotspots],
  ] : [];

  return (
    <div className="page wide">
      <span className="eyebrow">{city.name}{user?.organisation ? ` · ${user.organisation}` : ""}</span>
      <h1>{t("dash.title")}</h1>
      <div className="field" style={{ maxWidth: 360 }}>
        <label htmlFor="dash-city">{t("dash.city")}</label>
        <select id="dash-city" value={city.id} onChange={(e) => setCity(e.target.value)} aria-describedby="dash-city-hint">
          {cities.map((c) => <option key={c.id} value={c.id}>{c.model ? c.name : t("dash.cityNoModel", { city: c.name })}</option>)}
        </select>
        <span className="hint" id="dash-city-hint">{t("dash.cityHint")}</span>
      </div>

      {noModel && <div className="card" role="note"><p style={{ margin: 0 }}><Icon name="warn" /> {t("dash.noModel", { city: city.name })}</p></div>}
      {ov.error && ov.status !== 503 && <ErrorState message={ov.error} onRetry={ov.reload} />}
      {stats.length > 0 && <div className="stats">{stats.map(([label, v]) =>
        <div className="stat" key={label}><span className="value">{v}</span><span className="label">{label}</span></div>)}</div>}

      <section>
        <h2>{t("dash.hotspotsTitle")} <Badge kind="crowd" /></h2>
        {hot.loading ? <Skeleton lines={5} />
          : hot.status === 503 ? <Empty title={t("dash.noHotspotsYet")} icon="contour" />
          : hot.error ? <ErrorState message={hot.error} onRetry={hot.reload} />
          : !hot.data?.length ? <Empty title={t("dash.noHotspots")} /> : (
          <div className="table-wrap"><table className="data">
            <caption className="sr-only">{t("dash.hotspotsTitle")}</caption>
            <thead><tr><th scope="col">#</th><th scope="col">{t("dash.area")}</th><th scope="col">{t("dash.zone")}</th><th scope="col">{t("dash.nightLevel")}</th><th scope="col">{t("dash.overLimit")}</th><th scope="col">{t("dash.casesCol")}</th><th scope="col">{t("dash.evidence")}</th></tr></thead>
            <tbody>{hot.data.map((h) => <tr key={h.id}><td className="mono">{h.rank}</td><td>{h.label}</td><td>{h.zone_class ? t(`zone.${h.zone_class}`, { defaultValue: h.zone_class }) : "—"}</td><td><Db value={h.laeq_night} /></td>
              <td className={`db${h.exceed_night !== null && h.exceed_night > 0 ? " over" : ""}`}>{h.exceed_night === null ? "—" : `${h.exceed_night > 0 ? "+" : ""}${h.exceed_night.toFixed(1)}`}</td>
              <td className="mono">{t("dash.casesCell", { open: h.open_cases, total: h.complaints })}</td>
              <td className="nowrap"><a href={`/api/v1/dashboard/hotspots/${h.id}/evidence.pdf`} download>PDF</a> · <a href={`/api/v1/dashboard/hotspots/${h.id}/evidence.csv`} download>CSV</a></td></tr>)}</tbody>
          </table></div>)}
      </section>

      <section className="split">
        <div>
          <h2>{t("dash.queue")}</h2>
          <div style={{ display: "flex", gap: 8, marginBottom: 8, flexWrap: "wrap" }}>
            <select aria-label={t("dash.statusFilter")} value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="">{t("dash.allOpen")}</option>{STATUSES.map((s) => <option key={s} value={s}>{t(`status.${s}`)}</option>)}
            </select>
            <select aria-label={t("dash.sort")} value={sort} onChange={(e) => setSort(e.target.value)}>
              <option value="priority">{t("dash.sortPriority")}</option><option value="recent">{t("dash.sortRecent")}</option><option value="reports">{t("dash.sortReports")}</option>
            </select>
          </div>
          {cases.loading ? <Skeleton lines={5} /> : cases.error ? <ErrorState message={cases.error} onRetry={cases.reload} /> : !cases.data?.length ? <Empty title={t("dash.queueClear")} icon="check" /> : (
            <ul className="list">{cases.data.map((c) => <li key={c.id}>
              <button className="btn ghost" style={{ textAlign: "left", minWidth: 0 }} aria-expanded={open === c.id} aria-controls="case-detail" onClick={() => { setOpen(open === c.id ? null : c.id); setNote(""); }}>
                <span className="mono">{c.ref}</span> {t(`cat.${c.category}`)} · {t("dash.reports", { count: c.complaint_count })}</button>
              <span className="badge">{t(`status.${c.status}`)}</span></li>)}</ul>)}
        </div>
        <div>
          {open !== null && <div id="case-detail">{detail.loading && !detail.data ? <Skeleton lines={6} />
            : detail.error ? <ErrorState message={detail.error} onRetry={detail.reload} />
            : detail.data && <article className="card">
            <h3><span className="mono">{detail.data.ref}</span> · {t(`status.${detail.data.status}`)}</h3>
            <div className="field"><label htmlFor="case-note">{t("dash.note")}</label>
              <textarea id="case-note" rows={2} maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} /></div>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }} role="group" aria-label={t("dash.moveTo")}>{detail.data.allowed_next.map((n) =>
              <button key={n} className="btn secondary" disabled={moving} onClick={() => void move(detail.data!, n)}>{t(`status.${n}`)}</button>)}</div>
            <h4>{t("dash.complaintsTitle")}</h4>
            <ul className="list">{detail.data.complaints.map((c) => <li key={c.id}><span>{c.description || <em className="muted">{t("dash.noDescription")}</em>}</span><span className="mono small">{stamp(c.occurred_at)}</span></li>)}</ul>
            <h4>{t("dash.history")}</h4>
            <ul className="list">{detail.data.events.map((e, i) => <li key={i}><span>{e.from ? `${t(`status.${e.from}`)} → ` : ""}{t(`status.${e.to}`)}{e.note ? ` — ${e.note}` : ""}</span><span className="mono small">{stamp(e.at)}</span></li>)}</ul>
          </article>}</div>}
          <h2>{t("dash.stationsTitle")} <Badge kind="official" /></h2>
          {trends.loading ? <Skeleton /> : trends.error ? <ErrorState message={trends.error} onRetry={trends.reload} /> : series.length ? <>
            <LineChart series={series} limit={45} />
            <p className="small muted">{t("dash.stationsCaption")}</p>
            <ul className="small" aria-label={t("dash.stationsList")}>{series.map((s) => { const last = [...s.points].sort((a, b) => b.x - a.x)[0];
              return <li key={s.label}>{s.label}: {last.y.toFixed(1)} dB ({last.x})</li>; })}</ul>
          </> : <Empty title={t("dash.noStations")} icon="station" />}
        </div>
      </section>
      <p className="small muted"><Icon name="download" /> {t("dash.evidenceNote")}</p>
      <p className="small muted">{t("dash.elsewhere")} <Link to="/sources">{t("nav.sources")}</Link></p>
    </div>
  );
}
