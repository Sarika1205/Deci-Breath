/** Address report for any place in India: type an address or use your location (the map is optional).
 * Inside Chennai/Bengaluru it shows the noise model against the legal limits; everywhere it shows
 * measured phone noise nearby, modelled air now and its forecast, and what we don't know. */
import { useCallback, useContext, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { AddressInput } from "../components/AddressInput";
import { Icon } from "../components/Icon";
import { Freshness, ModelledLabel, NaqiChip } from "../components/IndiaPanels";
import { Badge, Db, ErrorState, Meter, Skeleton, useToast, WakeNotice } from "../components/ui";
import { api, ApiError, post } from "../lib/api";
import { ThemeCtx } from "../lib/city";
import { inIndia, reverseName, round3, type GeoPlace } from "../lib/geo";
import { useLowData } from "../lib/lowData";
import { looksCold, useServerWake } from "../lib/wake";
import { anyGoodHour, bestHours, forecastHorizon, NAQI_COLORS, resolveCategory, upcomingHours } from "../lib/naqi";
import { adviceText } from "../lib/airText";
import { INDIA_BBOX, joinAttribution, modelledCityAt, type Tier } from "../lib/places";
import { coordsLabel, placeFromParams, pollutantLabel } from "../lib/report";
import { NoiseMap } from "../map/NoiseMap";

interface Period { level_db: number | null; uncertainty_db: number | null; limit_db: number; exceeds_by_db: number | null; confidence: string }
interface Near { kind?: string; name: string | null; distance_m: number; class?: string }
interface HourValue { hour: string; naqi: number | null; category?: string | null }
interface MeasuredNoise {
  status: "ok" | "unavailable"; radius_m: number;
  cells: { lat: number; lon: number; distance_m: number; laeq_day: number | null; laeq_night: number | null; recordings: number }[];
  nearest_m: number | null;
  place: null | { id: string; name: string; name_local?: string | null; state?: string | null; tier: Tier | null; tracks: number; cells: number; date_range?: [string | null, string | null] | null; distance_m?: number | null };
  attribution?: string | null;
}
interface AirPart {
  status: "ok" | "warming_up" | "unavailable";
  modelled?: null | { naqi: number | null; category?: string | null; prominent?: string | null; distance_km?: number | null };
  forecast?: HourValue[];
  forecast_summary?: null | { hours: number; lowest: HourValue; highest: HourValue; best: HourValue[] };
  measured?: null | { name?: string; station?: string; distance_km?: number | null; max_reported_subindex?: number | null; max_reported_pollutant?: string | null };
  generated_at?: string | null; stale?: boolean; service_status?: string | null; attribution?: string | string[] | null;
}
interface Common { point: { lat: number; lon: number }; measured_noise: MeasuredNoise; air: AirPart; unknowns: string[] }
interface CityReport extends Common {
  kind: "city"; city: string;
  zone: { class: string; basis: string; basis_code?: "silence" | "osm" | "assumed"; basis_name?: string | null; known?: boolean; limits: { day: number; night: number } };
  day: Period; night: Period;
  nearby_roads: Near[]; nearby_sources: Near[]; sensitive_sites: Near[];
  hotspots_nearby: { id: number; rank: number; label: string; laeq_night: number; exceed_night: number; distance_m: number }[];
  official_station: null | { name: string; zone: string; distance_m: number; readings_2020: Record<string, number>; location_note: string };
  evidence: { crowd_tracks_within_300m: number; samples_within_300m: number; first: string | null; last: string | null };
}
interface IndiaReport extends Common {
  kind: "india"; city: string | null; city_note?: string | null;
  zone: { class: "unknown"; known: false; limits_reference: { zone: string; day: number; night: number }[] };
}
type Report = CityReport | IndiaReport;

type Problem = "outside" | "shareMissing" | "loadFailed" | "badParams" | null;

export default function ReportPage() {
  const { t } = useTranslation();
  const dark = useContext(ThemeCtx);
  const low = useLowData();
  const [params] = useSearchParams();
  const { slug } = useParams();
  const nav = useNavigate();
  const [place, setPlace] = useState<GeoPlace | null>(null);
  const [problem, setProblem] = useState<Problem>(null);
  const [report, setReport] = useState<Report | null>(null);
  const [loading, setLoading] = useState(false);
  const [tick, setTick] = useState(0);
  const [mapWanted, setMapWanted] = useState(false);

  // Where: a share slug, or ?lat&lon(&label) in the URL.
  useEffect(() => {
    let live = true;
    setProblem(null);
    if (slug) {
      setPlace(null);
      api<GeoPlace>(`/reports/share/${encodeURIComponent(slug)}`)
        .then((p) => { if (live) setPlace(p); })
        .catch((e) => { if (live) setProblem(e instanceof ApiError && e.status === 404 ? "shareMissing" : "loadFailed"); });
      return () => { live = false; };
    }
    const p = placeFromParams(params);
    setPlace(p);
    // A link with a location that isn't one (?lat=abc) should say so, not show a blank form.
    if (!p && (params.has("lat") || params.has("lon"))) setProblem("badParams");
    // A map tap has no name yet: look one up, and keep the coordinates if that fails.
    if (p && !params.get("label")?.trim()) {
      void reverseName(round3(p.lat), round3(p.lon)).then((label) => {
        if (live) setPlace((cur) => (cur && cur.lat === p.lat && cur.lon === p.lon ? { ...cur, label } : cur));
      });
    }
    return () => { live = false; };
  }, [slug, params]);

  // The free API host sleeps when idle: a gateway failure or a slow first answer means "waking", then retry.
  const again = useCallback(() => { setProblem(null); setTick((n) => n + 1); }, []);
  // Once awake, retry only a request that failed; one still on its way is left to finish.
  const failed = problem === "loadFailed";
  const wake = useServerWake(useCallback(() => { if (failed) again(); }, [failed, again]));
  const startWake = wake.start;
  useEffect(() => {
    if (!loading) return;
    const id = setTimeout(startWake, 6000);
    return () => clearTimeout(id);
  }, [loading, startWake]);

  // What: the report itself (refetched only when the point changes, not the label).
  const lat = place?.lat, lon = place?.lon;
  useEffect(() => {
    setReport(null);
    if (lat === undefined || lon === undefined) { setLoading(false); return; }
    if (!inIndia(lat, lon)) { setLoading(false); setProblem("outside"); return; }
    let live = true;
    setLoading(true); setProblem(null);
    api<Report>(`/report?lat=${lat.toFixed(5)}&lon=${lon.toFixed(5)}`)
      .then((r) => { if (live) setReport(r); })
      .catch((e) => {
        if (!live) return;
        setProblem(e instanceof ApiError && e.status === 422 ? "outside" : "loadFailed");
        if (!(e instanceof ApiError) || looksCold(e.status)) startWake();
      })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [lat, lon, tick, startWake]);

  const go = (p: GeoPlace | null) => {
    if (!p) { nav("/report"); return; }
    nav(`/report?lat=${p.lat.toFixed(5)}&lon=${p.lon.toFixed(5)}&label=${encodeURIComponent(p.label)}${p.accuracy_m ? `&acc=${p.accuracy_m}` : ""}`);
  };
  const pick = (pLon: number, pLat: number) => nav(`/report?lat=${pLat.toFixed(5)}&lon=${pLon.toFixed(5)}`);

  const city = place ? modelledCityAt(place.lon, place.lat) : null;
  const bbox: [number, number, number, number] = place
    ? (city ? city.bbox : [place.lon - 0.05, place.lat - 0.04, place.lon + 0.05, place.lat + 0.04])
    : INDIA_BBOX;
  const showMap = !low.on || mapWanted;
  // A rough phone fix (from "Use my location") is flagged: nearby noise may be for another street.
  const acc = Number(params.get("acc"));
  const coarse = !slug && place && Number.isFinite(acc) && acc > 100 ? Math.round(acc) : null;

  return (
    <div className="page">
      <div className="split">
        <div>
          <span className="eyebrow">{t("nav.here")}</span>
          <h1>{place ? place.label : t("report.title")}</h1>
          {!place && <p>{t("report.lead")}</p>}
          <AddressInput label={t("report.where")} value={place} onChange={go} autoFocus={!place && !slug} />
          {showMap ? <p className="small muted">{t("report.mapHint")}</p>
            : <p><button type="button" className="btn ghost" onClick={() => setMapWanted(true)}><Icon name="map" />{t("report.showMap")}</button></p>}

          {coarse !== null && <p className="small notice warn" role="status">{t("here.coarse", { n: coarse })}</p>}
          {problem === "outside" && <p className="notice warn" role="alert">{t("report.outsideIndia")}</p>}
          {problem === "shareMissing" && <p className="notice warn" role="alert">{t("report.shareMissing")}</p>}
          {problem === "badParams" && <p className="notice warn" role="alert">{t("report.badParams")}</p>}
          {wake.phase !== "idle" && !report && <WakeNotice phase={wake.phase} onRetry={startWake} />}
          {problem === "loadFailed" && wake.phase === "idle" && <ErrorState message={t("report.loadFailed")} onRetry={again} />}
          {place && loading && <Skeleton lines={6} height={20} />}
          {report && place && !loading && <ReportBody r={report} place={place} />}
          <p className="small muted rule-top">{t("app.disclaimer")}</p>
        </div>
        {showMap && <div className="here-map">
          <NoiseMap city={city?.id ?? ""} bbox={bbox} band="night" dark={dark} still={low.on}
            layers={city ? { contours: true, hotspots: true } : { contours: false }}
            focus={place ? { key: `${place.lat},${place.lon}`, bbox } : null}
            pins={place ? [{ lon: place.lon, lat: place.lat, label: place.label }] : []}
            onPick={pick} label={t("report.mapLabel")} />
        </div>}
      </div>
    </div>
  );
}

function PeriodBlock({ name, p, assumed }: { name: "day" | "night"; p: Period; assumed: boolean }) {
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
        {p.level_db === null ? t("report.periodMasked")
          : (p.exceeds_by_db ?? 0) > 0
            ? t("report.verdictOver", { period: label, limit: p.limit_db, level: p.level_db.toFixed(0), by: p.exceeds_by_db?.toFixed(0) })
            : t("report.verdictUnder", { period: label, limit: p.limit_db, level: p.level_db.toFixed(0) })}
        {p.level_db !== null && assumed && <> {t("report.assumedNote")}</>}
      </p>
      <span className="small muted">{t("common.limit")}: <span className="mono">{p.limit_db} dB(A)</span> · {t("common.confidence")}: {t(`common.${p.confidence}`, { defaultValue: p.confidence })}</span>
    </div>
  );
}

function ZoneLine({ zone }: { zone: CityReport["zone"] }) {
  const { t } = useTranslation();
  const name = t(`zone.${zone.class}`);
  const text = zone.basis_code === "silence" ? (zone.basis_name ? t("report.zoneSilence", { name: zone.basis_name }) : t("report.zoneSilenceUnnamed"))
    : zone.basis_code === "osm" ? t("report.zoneOsm", { zone: name })
    : zone.basis_code === "assumed" ? t("report.zoneAssumed")
    : `${name} — ${zone.basis}`;
  return <p className="small" style={{ marginTop: 16 }}><strong>{t("report.zoneBasis")}:</strong> {text}</p>;
}

function ReportBody({ r, place }: { r: Report; place: GeoPlace }) {
  const { t } = useTranslation();
  const toast = useToast();
  const [sharing, setSharing] = useState(false);
  const [shareUrl, setShareUrl] = useState<string | null>(null);
  const share = async () => {
    setSharing(true);
    let url: string;
    try {
      const s = await post<{ slug: string }>("/reports/share", { lat: Number(place.lat.toFixed(5)), lon: Number(place.lon.toFixed(5)), label: place.label.trim().slice(0, 200) || coordsLabel(place.lat, place.lon) });
      url = `${location.origin}/r/${s.slug}`;
    } catch { toast(t("report.shareFailed")); setSharing(false); return; }
    // The link is always shown too, for browsers without a share sheet or clipboard access.
    setShareUrl(url);
    try {
      if (navigator.share) await navigator.share({ title: t("report.shareTitle", { place: place.label }), url });
      else { await navigator.clipboard.writeText(url); toast(t("report.shared")); }
    } catch { /* cancelled or blocked: the link is on the page */ }
    finally { setSharing(false); }
  };
  const cityName = r.city ? t(`report.city_${r.city}`, { defaultValue: r.city }) : "";
  return (
    <article aria-live="polite">
      <p className="small muted">{r.kind === "city" ? t("report.kindCity", { city: cityName }) : t("report.kindIndia")}</p>
      {r.kind === "india" && r.city_note === "model_not_ready" && cityName && <p className="notice" role="status">{t("report.modelNotReady", { city: cityName })}</p>}
      {r.kind === "city" && <>
        {r.unknowns.includes("model_masked") && <p className="notice" role="status">{t("report.modelMasked")}</p>}
        <div className="verdict">
          <PeriodBlock name="night" p={r.night} assumed={r.zone.known === false} />
          <PeriodBlock name="day" p={r.day} assumed={r.zone.known === false} />
        </div>
        <ZoneLine zone={r.zone} />
        <p className="small muted">{t("report.modelNote")}</p>
      </>}

      <div className="row-wrap" style={{ margin: "16px 0 24px" }}>
        <button className="btn" onClick={share} disabled={sharing}><Icon name="share" />{t("report.share")}</button>
        <Link className="btn secondary" to="/record"><Icon name="mic" />{t("here.helpMeasure")}</Link>
        {r.kind === "city" && <Link className="btn secondary" to={`/routes?to=${place.lon},${place.lat}`}><Icon name="route" />{t("nav.routes")}</Link>}
        {r.kind === "city" && <Link className="btn secondary" to={`/complain?lat=${place.lat}&lon=${place.lon}`}><Icon name="megaphone" />{t("nav.complain")}</Link>}
      </div>
      {shareUrl && <p className="small" role="status">{t("report.shareLink")} <a href={shareUrl} className="mono" style={{ wordBreak: "break-all" }}>{shareUrl}</a></p>}

      <NoiseMeasured n={r.measured_noise} />
      <AirBlock a={r.air} />
      {r.kind === "india" && <LimitsReference rows={r.zone.limits_reference} />}
      {r.kind === "city" && <CityDetails r={r} />}

      <section className="rule-top" aria-labelledby="unk-h">
        <h2 id="unk-h">{t("report.unknownHeading")}</h2>
        <ul className="small honest">
          {r.unknowns.map((u) => <li key={u}>{t(`report.unk_${u}`, { defaultValue: "" }) || u}</li>)}
        </ul>
      </section>
    </article>
  );
}

function fmtHour(iso: string, lang: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return new Intl.DateTimeFormat(lang, { weekday: "short", hour: "2-digit", minute: "2-digit" }).format(d);
}

function NoiseMeasured({ n }: { n: MeasuredNoise }) {
  const { t, i18n } = useTranslation();
  const fmt = (v: number | null) => (v === null ? "—" : v.toFixed(0));
  const dist = (m: number) => (m >= 1000 ? t("common.km", { n: (m / 1000).toFixed(1) }) : t("common.m", { n: Math.round(m) }));
  const p = n.place;
  const placeName = p ? (i18n.language !== "en" && p.name_local ? `${p.name_local} (${p.name})` : p.name) : "";
  return (
    <section className="rule-top" aria-labelledby="noise-h">
      <h2 id="noise-h">{t("report.noiseHeading")}</h2>
      {n.status !== "ok" ? <p className="small notice" role="status">{t("here.noiseUnavailable")}</p> : <>
        {p && <p className="small"><strong>{placeName}</strong>{p.state ? `, ${p.state}` : ""}
          {p.tier && <> · {t(`place.tier_${p.tier}`)}</>} · {t("place.stats", { tracks: p.tracks, cells: p.cells })}
          {typeof p.distance_m === "number" && <> · {t("place.away", { d: dist(p.distance_m) })}</>}</p>}
        {n.cells.length ? <>
          <p className="small muted"><Badge kind="crowd" /> {t("report.noiseLead")}</p>
          <ul className="list" aria-label={t("report.noiseHeading")}>
            {n.cells.map((c) => <li key={`${c.lon},${c.lat}`}><span className="small">
              {t("here.cellLine", { d: dist(c.distance_m), day: fmt(c.laeq_day), night: fmt(c.laeq_night), n: c.recordings })}</span></li>)}
          </ul>
        </> : <p className="small">{t("report.noCells")} <Link to="/record">{t("here.helpMeasure")} →</Link></p>}
        {n.attribution && <p className="small muted">{t("here.attribution")}: {n.attribution}</p>}
      </>}
    </section>
  );
}

function AirBlock({ a }: { a: AirPart }) {
  const { t, i18n } = useTranslation();
  // Hours still ahead only; best hours only from a fresh forecast (an old snapshot's "best" may be long gone).
  const forecast = useMemo(() => upcomingHours(a.forecast ?? []), [a]);
  const best = useMemo(() => (a.stale ? [] : bestHours(forecast, 3)), [forecast, a.stale]);
  const horizon = forecastHorizon(forecast);
  // Lowest and highest of the hours still ahead (the server's summary may include hours already past).
  const range = useMemo(() => {
    const v = forecast.filter((f) => typeof f.naqi === "number");
    if (!v.length) return null;
    return { low: v.reduce((m, f) => ((f.naqi as number) < (m.naqi as number) ? f : m)), high: v.reduce((m, f) => ((f.naqi as number) > (m.naqi as number) ? f : m)) };
  }, [forecast]);
  if (a.status !== "ok") {
    return (
      <section className="rule-top" aria-labelledby="air-h">
        <h2 id="air-h">{t("here.airHeading")}</h2>
        <p className="small notice" role="status">{a.status === "warming_up" ? t("air.warming") : `${t("common.notAvailable")}. ${t("air.unavailable")}`}</p>
      </section>
    );
  }
  const m = a.modelled;
  const cat = resolveCategory(m?.category, m?.naqi);
  // CPCB's health statement and our suggestion are fixed per category, so they come from our translations.
  const adv = adviceText(null, cat, t);
  return (
    <section className="rule-top" aria-labelledby="air-h">
      <h2 id="air-h">{t("here.airHeading")}</h2>
      <p className="answer">{t(`here.answer_${cat ?? "unknown"}`)}</p>
      {adv && <p className="small">{adv.health} {adv.suggestion} <span className="muted">({adv.source}; {adv.disclaimer})</span></p>}
      <p><span className="small">{t("air.aqi")}: </span><NaqiChip naqi={m?.naqi} category={m?.category} />
        {m?.prominent && <span className="small"> · {t("air.prominent")}: <strong>{pollutantLabel(m.prominent)}</strong></span>}</p>
      <ModelledLabel model="CAMS" resolutionDeg={null} />
      {typeof m?.distance_km === "number" && <p className="small muted">{t("here.distance", { km: m.distance_km.toFixed(0) })}</p>}
      <Freshness iso={a.generated_at} />
      {a.stale && <p className="small notice warn" role="status">{t("air.stale")}</p>}
      {a.service_status === "degraded" && <p className="small notice warn" role="status">{t("air.degraded")}</p>}
      <h3>{forecast.length ? t("here.forecastUntil", { n: horizon, when: fmtHour(forecast[forecast.length - 1].hour, i18n.language) }) : t("here.forecastTitle")}</h3>
      {forecast.length ? <>
        <div className="forecast-strip" aria-hidden="true">
          {forecast.map((f) => { const c = resolveCategory(f.category, f.naqi); return <span key={f.hour} style={{ background: c ? NAQI_COLORS[c] : "var(--paper-3)" }} />; })}
        </div>
        {range && <p className="small">{t("report.forecastRange", { n: forecast.length, low: range.low.naqi, lowAt: fmtHour(range.low.hour, i18n.language), high: range.high.naqi, highAt: fmtHour(range.high.hour, i18n.language) })}</p>}
        <h3>{t("here.bestHours")}</h3>
        {a.stale ? <p className="small muted" role="note">{t("here.bestStale")}</p> : <>
          <p className="small muted">{anyGoodHour(best) ? t("here.bestHoursHint") : t("here.bestNone", { n: horizon })}</p>
          <ul className="list" aria-label={t("here.bestHours")}>
            {best.map((f) => <li key={f.hour}><span className="mono">{fmtHour(f.hour, i18n.language)}</span><NaqiChip naqi={f.naqi} category={f.category} /></li>)}
          </ul>
        </>}
      </> : <p className="small muted">{t("here.forecastNone")}</p>}
      <h3>{t("here.measuredNearby")}</h3>
      {a.measured ? <p className="small"><Badge kind="official" />{" "}{a.measured.name ?? a.measured.station}
        {typeof a.measured.max_reported_subindex === "number" && <> · {t("here.stationSubindex", { n: Math.round(a.measured.max_reported_subindex), p: pollutantLabel(a.measured.max_reported_pollutant) })}</>}
        {typeof a.measured.distance_km === "number" && <> · <span className="mono">{t("common.km", { n: a.measured.distance_km.toFixed(1) })}</span></>}</p>
        : <p className="small muted">{t("here.noStation")}</p>}
      {a.attribution && <p className="small muted">{t("here.attribution")}: {joinAttribution(a.attribution)}</p>}
    </section>
  );
}

function LimitsReference({ rows }: { rows: { zone: string; day: number; night: number }[] }) {
  const { t } = useTranslation();
  return (
    <section className="rule-top" aria-labelledby="lim-h">
      <h2 id="lim-h">{t("report.limitsHeading")}</h2>
      <p className="small">{t("report.limitsLead")}</p>
      <div className="table-wrap">
        <table className="data compact">
          <thead><tr><th scope="col">{t("sources.zoneCol")}</th><th scope="col" className="num">{t("common.day")}</th><th scope="col" className="num">{t("common.night")}</th></tr></thead>
          <tbody>{rows.map((z) => <tr key={z.zone}><th scope="row">{t(`zone.${z.zone}`, { defaultValue: z.zone })}</th><td className="num">{z.day} dB(A)</td><td className="num">{z.night} dB(A)</td></tr>)}</tbody>
        </table>
      </div>
    </section>
  );
}

function CityDetails({ r }: { r: CityReport }) {
  const { t } = useTranslation();
  const kind = (k?: string) => (k ? t(`poi.${k}`, { defaultValue: k.replace(/_/g, " ") }) : "");
  const road = (k?: string) => (k ? t(`road.${k}`, { defaultValue: k.replace(/_/g, " ") }) : "");
  const st = r.official_station;
  return <>
    {r.hotspots_nearby.length > 0 && <section className="rule-top">
      <h3>{t("map.hotspots")}</h3>
      <ul className="list">{r.hotspots_nearby.map((h) => (
        <li key={h.id}><span>#{h.rank} {h.label}</span><span><span className="db over">+{h.exceed_night.toFixed(1)} dB</span> · <span className="mono">{t("common.m", { n: h.distance_m })}</span></span></li>))}</ul>
    </section>}
    <NearList title={t("report.sources")} items={r.nearby_sources.map((s) => ({ ...s, label: `${s.name ?? t("report.unnamed")} (${kind(s.kind)})` }))} />
    <NearList title={t("report.roads")} items={r.nearby_roads.map((s) => ({ ...s, label: `${s.name ?? t("report.unnamedRoad")} (${road(s.class)})` }))} />
    <NearList title={t("report.sensitive")} items={r.sensitive_sites.map((s) => ({ ...s, label: `${s.name ?? t("report.unnamed")} (${kind(s.kind)})` }))} />
    {st && <section className="rule-top">
      <h3>{t("report.station")} <Badge kind="official" /></h3>
      <p>{st.name} · <span className="mono">{t("common.km", { n: (st.distance_m / 1000).toFixed(1) })}</span></p>
      {(st.readings_2020.day !== undefined || st.readings_2020.night !== undefined) &&
        <p className="small">{t("report.stationYear")}: {t("common.day")} <Db value={st.readings_2020.day} />, {t("common.night")} <Db value={st.readings_2020.night} /></p>}
      <p className="small muted">{t("map.stationNote")}</p>
    </section>}
    <section className="rule-top">
      <h3>{t("report.evidence")}</h3>
      <p className="small">{t("report.evidenceLine", { tracks: r.evidence.crowd_tracks_within_300m, samples: r.evidence.samples_within_300m })}
        {r.evidence.first && r.evidence.last && <> {t("report.evidenceDates", { from: r.evidence.first.slice(0, 10), to: r.evidence.last.slice(0, 10) })}</>}{" "}
        {t("report.evidenceSource")}</p>
    </section>
  </>;
}

function NearList({ title, items }: { title: string; items: { label: string; distance_m: number }[] }) {
  const { t } = useTranslation();
  if (!items.length) return null;
  const sorted = [...items].sort((a, b) => a.distance_m - b.distance_m);
  return (
    <section className="rule-top">
      <h3>{title}</h3>
      <ul className="list">{sorted.map((i) => <li key={i.label + i.distance_m}><span>{i.label}</span><span className="mono">{t("common.m", { n: i.distance_m })}</span></li>)}</ul>
    </section>
  );
}
