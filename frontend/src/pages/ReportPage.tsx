import { useContext, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { Icon } from "../components/Icon";
import { Badge, Db, Empty, ErrorState, Meter, Skeleton, useToast } from "../components/ui";
import { api, post } from "../lib/api";
import { ThemeCtx, useCity } from "../lib/city";
import { useFetch } from "../lib/useFetch";
import { NoiseMap } from "../map/NoiseMap";

interface Period { level_db: number | null; uncertainty_db: number | null; limit_db: number; exceeds_by_db: number | null; confidence: string }
interface Near { kind?: string; name: string | null; distance_m: number; class?: string }
interface Report {
  city: string; point: { lat: number; lon: number };
  zone: { class: string; basis: string; limits: { day: number; night: number } };
  day: Period; night: Period;
  nearby_roads: Near[]; nearby_sources: Near[]; sensitive_sites: Near[];
  hotspots_nearby: { id: number; rank: number; label: string; laeq_night: number; exceed_night: number; distance_m: number }[];
  official_station: null | { name: string; zone: string; distance_m: number; readings_2020: Record<string, number>; location_note: string };
  evidence: { crowd_tracks_within_300m: number; samples_within_300m: number; first: string | null; last: string | null };
}
interface Place { lat: number; lon: number; label: string }

export default function ReportPage() {
  const { t } = useTranslation();
  const dark = useContext(ThemeCtx);
  const { city } = useCity();
  const [params] = useSearchParams();
  const { slug } = useParams();
  const nav = useNavigate();
  const [place, setPlace] = useState<Place | null>(null);
  const [q, setQ] = useState("");
  const [results, setResults] = useState<Place[] | null>(null);
  const [searchErr, setSearchErr] = useState<string | null>(null);

  useEffect(() => {
    if (slug) { api<Place>(`/reports/share/${slug}`).then(setPlace).catch(() => setPlace(null)); return; }
    const lat = Number(params.get("lat")), lon = Number(params.get("lon"));
    if (lat && lon) setPlace({ lat, lon, label: params.get("label") ?? `${lat.toFixed(4)}°N, ${lon.toFixed(4)}°E` });
  }, [slug, params]);

  const report = useFetch<Report>(place ? `/report?lat=${place.lat}&lon=${place.lon}` : null);

  const search = async (e: React.FormEvent) => {
    e.preventDefault();
    if (q.trim().length < 3) return;
    setSearchErr(null);
    try { setResults(await api<Place[]>(`/geocode?q=${encodeURIComponent(q)}&city=${city.id}`)); }
    catch (err) { setSearchErr((err as Error).message); }
  };
  const choose = (p: Place) => {
    const label = p.label.split(",").slice(0, 2).join(",");
    setResults(null);
    nav(`/report?lat=${p.lat.toFixed(5)}&lon=${p.lon.toFixed(5)}&label=${encodeURIComponent(label)}`);
  };

  return (
    <div className="page">
      <div className="split">
        <div>
          <span className="eyebrow">{t("nav.report")}</span>
          <h1>{place ? place.label : t("report.searchLabel", { city: city.name })}</h1>
          <form onSubmit={search} role="search" style={{ display: "flex", gap: 8, marginBottom: 8 }}>
            <label htmlFor="q" className="sr-only">{t("report.searchLabel", { city: city.name })}</label>
            <input id="q" value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("report.searchPlaceholder")} autoComplete="street-address" />
            <button className="btn" aria-label={t("common.search")}><Icon name="search" /></button>
          </form>
          <p className="small muted">{t("report.tapHint")}</p>
          {searchErr && <ErrorState message={searchErr} />}
          {results && (results.length ? (
            <ul className="list" aria-label={t("report.results")}>
              {results.map((r) => <li key={`${r.lat},${r.lon}`}><button className="btn ghost" style={{ textAlign: "left" }} onClick={() => choose(r)}>{r.label}</button></li>)}
            </ul>
          ) : <Empty title={t("report.noMatches")} icon="search"><p className="small">{t("report.noMatchesHint")}</p></Empty>)}

          {place && report.loading && <Skeleton lines={6} height={20} />}
          {place && report.error && <ErrorState message={report.error.includes("outside") ? t("report.outside") : report.error} onRetry={report.reload} />}
          {report.data && place && <ReportBody r={report.data} place={place} />}
        </div>
        <div style={{ position: "relative", height: 460, borderRadius: 3, overflow: "hidden", border: "1px solid var(--rule)" }}>
          <NoiseMap city={city.id} bbox={city.bbox} band="night" dark={dark} layers={{ contours: true, hotspots: true }}
            pins={place ? [{ lon: place.lon, lat: place.lat, label: place.label }] : []}
            onPick={(lon, lat) => nav(`/report?lat=${lat.toFixed(5)}&lon=${lon.toFixed(5)}`)} label="Report map" />
        </div>
      </div>
    </div>
  );
}

function PeriodBlock({ name, p }: { name: "day" | "night"; p: Period }) {
  const { t } = useTranslation();
  const label = name === "day" ? t("report.dayScore") : t("report.nightScore");
  return (
    <div className="period" role="group" aria-labelledby={`period-${name}`}>
      <span className="eyebrow" id={`period-${name}`}>{label}</span>
      <div className="stat">
        <span className={`value ${p.exceeds_by_db !== null && p.exceeds_by_db > 0 ? "over" : ""}`}>
          {p.level_db === null ? "—" : p.level_db.toFixed(0)}<small>dB(A)</small>
        </span>
        {p.uncertainty_db !== null && p.level_db !== null && <span className="label mono">± {p.uncertainty_db.toFixed(1)} dB</span>}
      </div>
      {p.level_db !== null && <Meter level={p.level_db} limit={p.limit_db} />}
      <p className="small">
        {p.level_db === null ? t("report.noData")
          : (p.exceeds_by_db ?? 0) > 0
            ? t("report.verdictOver", { period: label, limit: p.limit_db, level: p.level_db.toFixed(0), by: p.exceeds_by_db?.toFixed(0) })
            : t("report.verdictUnder", { period: label, limit: p.limit_db, level: p.level_db.toFixed(0) })}
      </p>
      <span className="small muted">{t("common.limit")}: <span className="mono">{p.limit_db} dB(A)</span> · {t("common.confidence")}: {t(`common.${p.confidence}`)}</span>
    </div>
  );
}

function ReportBody({ r, place }: { r: Report; place: Place }) {
  const { t } = useTranslation();
  const toast = useToast();
  const share = async () => {
    try {
      const s = await post<{ slug: string }>("/reports/share", { lat: place.lat, lon: place.lon, label: place.label });
      const url = `${location.origin}/r/${s.slug}`;
      if (navigator.share) await navigator.share({ title: `Noise at ${place.label}`, url }).catch(() => undefined);
      else await navigator.clipboard.writeText(url);
      toast(t("report.shared"));
    } catch (e) { toast((e as Error).message); }
  };
  return (
    <article aria-live="polite">
      <div className="verdict">
        <PeriodBlock name="night" p={r.night} />
        <PeriodBlock name="day" p={r.day} />
      </div>
      <p className="small" style={{ marginTop: 16 }}>
        <strong>{t("report.zoneBasis")}:</strong> {t(`zone.${r.zone.class}`)} — {r.zone.basis}. <Badge kind="crowd" />
      </p>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", margin: "16px 0 24px" }}>
        <button className="btn" onClick={share}><Icon name="share" />{t("report.share")}</button>
        <Link className="btn secondary" to={`/routes?to=${place.lon},${place.lat}`}><Icon name="route" />{t("nav.routes")}</Link>
        <Link className="btn secondary" to={`/complain?lat=${place.lat}&lon=${place.lon}`}><Icon name="megaphone" />{t("nav.complain")}</Link>
      </div>

      {r.hotspots_nearby.length > 0 && <section className="rule-top">
        <h3>{t("map.hotspots")}</h3>
        <ul className="list">{r.hotspots_nearby.map((h) => (
          <li key={h.id}><span>#{h.rank} {h.label}</span><span><span className="db over">+{h.exceed_night.toFixed(1)} dB</span> · <span className="mono">{h.distance_m} m</span></span></li>))}</ul>
      </section>}
      <NearList title={t("report.sources")} items={r.nearby_sources.map((s) => ({ ...s, label: `${s.name ?? "Unnamed"} (${s.kind?.replace("_", " ")})` }))} />
      <NearList title={t("report.roads")} items={r.nearby_roads.map((s) => ({ ...s, label: `${s.name ?? "Unnamed road"} (${s.class})` }))} />
      <NearList title={t("report.sensitive")} items={r.sensitive_sites.map((s) => ({ ...s, label: `${s.name ?? "Unnamed"} (${s.kind})` }))} />
      {r.official_station && <section className="rule-top">
        <h3>{t("report.station")} <Badge kind="official" /></h3>
        <p>{r.official_station.name} · <span className="mono">{(r.official_station.distance_m / 1000).toFixed(1)} km</span></p>
        <p className="small">2020: {t("common.day")} <Db value={r.official_station.readings_2020.day} />, {t("common.night")} <Db value={r.official_station.readings_2020.night} /></p>
        <p className="small muted">{r.official_station.location_note}</p>
      </section>}
      <section className="rule-top">
        <h3>{t("report.evidence")}</h3>
        <p className="small">{r.evidence.crowd_tracks_within_300m} phone recordings ({r.evidence.samples_within_300m} one-second samples) within 300 m
          {r.evidence.first && `, ${r.evidence.first.slice(0, 10)} to ${r.evidence.last?.slice(0, 10)}`}. Source: NoiseCapture (ODbL). Phone microphones are uncalibrated; treat levels as ±5 dB.</p>
      </section>
    </article>
  );
}

function NearList({ title, items }: { title: string; items: { label: string; distance_m: number }[] }) {
  if (!items.length) return null;
  return (
    <section className="rule-top">
      <h3>{title}</h3>
      <ul className="list">{items.map((i) => <li key={i.label + i.distance_m}><span>{i.label}</span><span className="mono">{i.distance_m} m</span></li>)}</ul>
    </section>
  );
}
