/** "Is it healthy / too loud here?": modelled air, measured noise and honest notes for one spot. */
import { useContext, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { AddressInput } from "../components/AddressInput";
import { Icon } from "../components/Icon";
import { Freshness, ModelledLabel, NaqiChip, PlaceMatchLine } from "../components/IndiaPanels";
import { Db, Skeleton } from "../components/ui";
import { ThemeCtx } from "../lib/city";
import { inIndia, LocateFailed, myPosition, reverseName, shortLabel, type GeoPlace, type LocateError } from "../lib/geo";
import { useLowData } from "../lib/lowData";
import { adviceText, airNote } from "../lib/airText";
import { anyGoodHour, bestHours, forecastHorizon, NAQI_COLORS, resolveCategory, upcomingHours, type NaqiCategory } from "../lib/naqi";
import { cellCount, INDIA_BBOX, joinAttribution, modelledCityAt, optional, placeDistance, pollutantLabel, type AirAt, type Optional, type PlaceAt } from "../lib/places";
import { NoiseMap } from "../map/NoiseMap";

/** The parts of /report this page uses: a city report (noise model + zone), or the India-wide shape
 * the API returns while a modelled city's noise model is still being built. */
type CityReport =
  | { kind?: "city"; zone: { class: string; limits: { day: number; night: number } }; night: { level_db: number | null; limit_db: number } }
  | { kind: "india"; city_note?: string | null };

export default function HerePage() {
  const { t } = useTranslation();
  const [params] = useSearchParams();
  const nav = useNavigate();
  const dark = useContext(ThemeCtx);
  const low = useLowData();
  const [locating, setLocating] = useState(false);
  const [locError, setLocError] = useState<LocateError | "outside" | null>(null);
  const [mapWanted, setMapWanted] = useState(false);
  /** Accuracy of the last GPS fix, for the point it produced (URL key), so a coarse fix is flagged. */
  const [fix, setFix] = useState<{ key: string; accuracy: number } | null>(null);
  const lat = Number(params.get("lat")), lon = Number(params.get("lon"));
  const valid = params.has("lat") && params.has("lon") && Number.isFinite(lat) && Number.isFinite(lon) && Math.abs(lat) <= 90 && Math.abs(lon) <= 180;
  const outside = valid && !inIndia(lat, lon);
  const has = valid && !outside;
  const given = params.get("name")?.trim().slice(0, 120) || null;
  const [found, setFound] = useState<{ key: string; label: string } | null>(null);
  const [air, setAir] = useState<Optional<AirAt> | null>(null);
  const [noise, setNoise] = useState<Optional<PlaceAt> | null>(null);
  const [report, setReport] = useState<Optional<CityReport> | null>(null);
  const city = has ? modelledCityAt(lon, lat) : null;
  const key = `${lat},${lon}`;
  const placeName = given ?? (found?.key === key ? found.label : null);

  // A readable name when the point came from GPS or a map tap. Rounded to ~100 m first.
  useEffect(() => {
    if (!has || given) return;
    let live = true;
    void reverseName(Math.round(lat * 1000) / 1000, Math.round(lon * 1000) / 1000).then((n) => {
      if (live && !/^-?\d/.test(n)) setFound({ key: `${lat},${lon}`, label: shortLabel(n) || n });
    });
    return () => { live = false; };
  }, [has, given, lat, lon]);

  useEffect(() => {
    if (!has) return;
    let live = true;
    setAir(null); setNoise(null); setReport(null);
    const q = `lat=${lat}&lon=${lon}`;
    void optional<AirAt>(`/air/at?${q}`).then((r) => live && setAir(r));
    void optional<PlaceAt>(`/places/at?${q}`).then((r) => live && setNoise(r));
    if (modelledCityAt(lon, lat)) void optional<CityReport>(`/report?${q}`).then((r) => live && setReport(r));
    return () => { live = false; };
  }, [has, lat, lon]);

  const go = (lo: number, la: number, name?: string): boolean => {
    if (!inIndia(la, lo)) { setLocError("outside"); return false; }
    setLocError(null);
    nav(`/here?lat=${la.toFixed(5)}&lon=${lo.toFixed(5)}${name ? `&name=${encodeURIComponent(name)}` : ""}`);
    return true;
  };
  const locate = async () => {
    setLocating(true); setLocError(null);
    try {
      const c = await myPosition();
      if (go(c.longitude, c.latitude)) setFix({ key: `${Number(c.latitude.toFixed(5))},${Number(c.longitude.toFixed(5))}`, accuracy: Math.round(c.accuracy) });
    } catch (e) {
      setLocError(e instanceof LocateFailed ? e.reason : "unavailable");
    } finally { setLocating(false); }
  };
  const typed = (p: GeoPlace | null) => { if (p) go(p.lon, p.lat, p.label); };
  const coarse = has && fix && fix.key === key && fix.accuracy > 100 ? fix.accuracy : null;
  const showMap = !low.on || mapWanted;

  return (
    <div className="page">
      <div className="split">
        <div>
          <span className="eyebrow">{t("nav.here")}</span>
          <h1>{t("here.title")}</h1>
          {has ? <>
            {placeName && <p className="here-place" style={{ marginBottom: 0 }}><Icon name="pin" /> <strong>{placeName}</strong></p>}
            <p className="mono small">{t("here.at", { lat: lat.toFixed(4), lon: lon.toFixed(4) })}</p>
          </> : <p>{t("here.lead")}</p>}
          {outside && <p className="small notice" role="alert">{t("here.outsideIndia")}</p>}
          <div className="row-wrap" style={{ marginBottom: 12 }}>
            <button className="btn" onClick={() => void locate()} disabled={locating}><Icon name="locate" />{locating ? t("here.locating") : t("here.useLocation")}</button>
            {!showMap && <button className="btn secondary" onClick={() => setMapWanted(true)}><Icon name="map" />{t("here.pickOnMap")}</button>}
          </div>
          <p className="small muted" style={{ marginTop: 0 }}>{t("here.locationNote")}</p>
          {coarse !== null && <p className="small notice warn" role="status">{t("here.coarse", { n: coarse })}</p>}
          {locError && <p className="small notice" role="alert">{locError === "outside" ? t("here.outsideIndia") : t(`addr.${locError}`)}</p>}
          <div style={{ marginBottom: 16 }}>
            <AddressInput label={has ? t("here.checkAnother") : t("here.checkPlace")} value={null} onChange={typed} allowMyLocation={false} />
          </div>
          {has && <>
            <AirSection air={air} />
            <NoiseSection noise={noise} report={report} cityName={city?.name ?? null} lat={lat} lon={lon} />
            <Honest air={air} noise={noise} />
            <p><Link className="btn secondary" to="/record"><Icon name="mic" />{t("here.helpMeasure")}</Link></p>
          </>}
          <p className="small muted rule-top">{t("app.disclaimer")}</p>
        </div>
        {showMap && <div className="here-map">
          <NoiseMap city="" bbox={has ? [lon - 0.3, lat - 0.3, lon + 0.3, lat + 0.3] : INDIA_BBOX} layers={{ contours: false }} dark={dark} still={low.on}
            pins={has ? [{ lon, lat, label: placeName ?? "" }] : []} onPick={(lo, la) => go(lo, la)} label={t("here.pickOnMap")} />
        </div>}
      </div>
    </div>
  );
}

function fmtHour(iso: string, lang: string, withDay = true): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return new Intl.DateTimeFormat(lang, withDay ? { weekday: "short", hour: "2-digit", minute: "2-digit" } : { hour: "2-digit", minute: "2-digit" }).format(d);
}

function AirSection({ air }: { air: Optional<AirAt> | null }) {
  const { t, i18n } = useTranslation();
  // Only hours still ahead: a snapshot fetched hours ago also carries hours that have passed.
  const forecast = useMemo(() => (air?.kind === "ok" && Array.isArray(air.data.forecast) ? upcomingHours(air.data.forecast) : []), [air]);
  const fresh = air?.kind === "ok" && !air.data.stale;
  const best = useMemo(() => (fresh ? bestHours(forecast, 3) : []), [forecast, fresh]);
  const horizon = forecastHorizon(forecast);
  const last = forecast.length ? forecast[forecast.length - 1].hour : null;
  // Consecutive hours in the same category, so the strip can be read as text.
  const runs = useMemo(() => {
    const out: { from: string; to: string; cat: NaqiCategory | null; max: number | null }[] = [];
    for (const f of forecast) {
      const cat = resolveCategory(f.category, f.naqi);
      const last = out[out.length - 1];
      if (last && last.cat === cat) { last.to = f.hour; last.max = Math.max(last.max ?? 0, f.naqi ?? 0); }
      else out.push({ from: f.hour, to: f.hour, cat, max: f.naqi });
    }
    return out;
  }, [forecast]);
  const forecastTitle = last ? t("here.forecastUntil", { n: horizon, when: fmtHour(last, i18n.language) }) : t("here.forecastTitle");

  return (
    <section className="rule-top" aria-labelledby="air-h">
      <h2 id="air-h">{t("here.airHeading")}</h2>
      {!air ? <Skeleton lines={3} />
        : air.kind === "warming" ? <p className="notice" role="status">{t("air.warming")}</p>
        : air.kind === "unavailable" ? <p className="notice" role="status">{air.status === 422 ? t("here.outsideIndia") : `${t("common.notAvailable")}. ${t("air.unavailable")}`}</p>
        : (() => {
          const a = air.data;
          const cat = resolveCategory(a.modelled?.category, a.modelled?.naqi);
          // CPCB's statement and our suggestion are fixed per category, so they come from our translations.
          const adv = a.advice && typeof a.advice === "object" ? adviceText(a.advice, cat, t) : null;
          return <>
            <p className="answer">{t(`here.answer_${cat ?? "unknown"}`)}</p>
            {adv ? <p className="small">{adv.health} {adv.suggestion} <span className="muted">({adv.source}; {adv.disclaimer})</span></p>
              : typeof a.advice === "string" ? <p className="small">{a.advice}</p>
              : a.advice ? <p className="small">{[a.advice.health_statement, a.advice.suggestion].filter(Boolean).join(" ")}</p>
              : null}
            <p><span className="small">{t("air.aqi")}: </span><NaqiChip naqi={a.modelled?.naqi} category={a.modelled?.category} />
              {a.modelled?.prominent && <span className="small"> · {t("air.prominent")}: <strong>{pollutantLabel(a.modelled.prominent)}</strong></span>}</p>
            <ModelledLabel model="CAMS" resolutionDeg={null} />
            {typeof a.modelled?.distance_km === "number" && <p className="small muted">{t("here.distance", { km: a.modelled.distance_km.toFixed(0) })}</p>}
            <Freshness iso={a.generated_at} />
            {a.stale && <p className="small notice warn" role="status">{t("air.stale")}</p>}
            {a.status === "degraded" && <p className="small notice warn" role="status">{t("air.degraded")}</p>}

            <h3>{forecastTitle}</h3>
            {forecast.length ? <>
              <div className="forecast-strip" aria-hidden="true">
                {forecast.map((f, i) => { const c = resolveCategory(f.category, f.naqi); return <span key={i} style={{ background: c ? NAQI_COLORS[c] : "var(--paper-3)" }} />; })}
              </div>
              <h3>{t("here.bestHours")}</h3>
              {!fresh ? <p className="small muted" role="note">{t("here.bestStale")}</p> : best.length ? <>
                <p className="small muted">{anyGoodHour(best) ? t("here.bestHoursHint") : t("here.bestNone", { n: horizon })}</p>
                <ul className="list" aria-label={t("here.bestHours")}>
                  {best.map((f) => <li key={f.hour}><span className="mono">{fmtHour(f.hour, i18n.language)}</span><NaqiChip naqi={f.naqi} category={f.category} /></li>)}
                </ul>
              </> : <p className="small muted">{t("here.forecastNone")}</p>}
              <details className="forecast-details">
                <summary>{forecastTitle}</summary>
                <ul className="list forecast-runs" aria-label={forecastTitle}>
                  {runs.map((r, i) => <li key={i}><span className="mono">{fmtHour(r.from, i18n.language)} – {fmtHour(r.to, i18n.language, false)}</span>
                    <NaqiChip naqi={r.max} category={r.cat} /></li>)}
                </ul>
              </details>
            </> : <p className="small muted">{t("here.forecastNone")}</p>}

            <h3>{t("here.measuredNearby")}</h3>
            {a.measured ? <p className="small"><span className="badge official"><Icon name="station" />{t("common.official")}</span>{" "}
              {a.measured.name ?? a.measured.station}
              {typeof a.measured.max_reported_subindex === "number" && <> · {t("here.stationSubindex", { n: Math.round(a.measured.max_reported_subindex), p: pollutantLabel(a.measured.max_reported_pollutant) })}</>}
              {typeof a.measured.distance_km === "number" && <> · <span className="mono">{t("common.km", { n: a.measured.distance_km.toFixed(1) })}</span></>}</p>
              : <p className="small muted">{t("here.noStation")}</p>}
            {(a.notes ?? []).map((n, i) => <p key={i} className="small muted">{airNote(n, t)}</p>)}
            {a.attribution && <p className="small muted">{t("here.attribution")}: {joinAttribution(a.attribution)}</p>}
          </>;
        })()}
    </section>
  );
}

function NoiseSection({ noise, report, cityName, lat, lon }: { noise: Optional<PlaceAt> | null; report: Optional<CityReport> | null; cityName: string | null; lat: number; lon: number }) {
  const { t, i18n } = useTranslation();
  const fmtDist = (m?: number) => (m === undefined ? "" : m >= 1000 ? t("common.km", { n: (m / 1000).toFixed(1) }) : t("common.m", { n: Math.round(m) }));
  const fmt = (v: number | null) => (v === null || v === undefined ? "—" : v.toFixed(0));
  const reportLink = <Link to={`/report?lat=${lat.toFixed(5)}&lon=${lon.toFixed(5)}`}>{t("here.cityReport")} →</Link>;
  // Link to the address report only when it has something to show; say plainly when the city model isn't built.
  const r = report?.kind === "ok" ? report.data : null;
  const cityLine = !cityName || !report ? null
    : r && r.kind !== "india" && r.night ? (r.night.level_db !== null && r.night.level_db !== undefined
      ? <p>{t("here.cityNight", { level: r.night.level_db.toFixed(0), zone: t(`zone.${r.zone.class}`).toLowerCase(), limit: r.night.limit_db })} {reportLink}</p>
      : <p className="small">{t("here.levelUnknown", { city: cityName })} {reportLink}</p>)
    : r?.kind === "india" ? <p className="small notice" role="status">{t("here.cityModelPending", { city: cityName })} {reportLink}</p>
    : report.kind === "warming" ? <p className="small notice" role="status">{t("here.cityModelPending", { city: cityName })}</p>
    : null;
  const place = noise?.kind === "ok" ? noise.data.place : null;
  const placeName = place ? (i18n.language !== "en" && place.name_local ? `${place.name_local} (${place.name})` : place.name) : "";
  return (
    <section className="rule-top" aria-labelledby="noise-h">
      <h2 id="noise-h">{t("here.noiseHeading")}</h2>
      {cityLine}
      {!noise ? <Skeleton lines={2} />
        : noise.kind !== "ok" ? <p className="small notice" role="status">{t("here.noiseUnavailable")}</p>
        : <>
          {place && noise.kind === "ok" && <PlaceMatchLine name={placeName} state={place.state} tier={place.tier} distanceM={placeDistance(noise.data)} />}
          {noise.data.nearest_cells?.length ? <>
            <ul className="list" aria-label={t("here.noiseHeading")}>
              {noise.data.nearest_cells.slice(0, 5).map((c, i) => <li key={i}><span className="small">
                {t("here.cellLine", { d: fmtDist(c.distance_m), day: fmt(c.laeq_day), night: fmt(c.laeq_night), n: (c.n_tracks_day ?? 0) + (c.n_tracks_night ?? 0) })}</span>
                <span><Db value={c.laeq_night} /></span></li>)}
            </ul>
            <p className="small muted">{t("loc.crowdNote")}</p>
          </> : <p className="small muted">{t("here.noiseNone")}</p>}
        </>}
      {!cityName && <p className="small muted">{t("place.noLimit")}</p>}
    </section>
  );
}

function Honest({ air, noise }: { air: Optional<AirAt> | null; noise: Optional<PlaceAt> | null }) {
  const { t } = useTranslation();
  const place = noise?.kind === "ok" ? noise.data.place : null;
  return (
    <section className="rule-top" aria-labelledby="honest-h">
      <h2 id="honest-h">{t("here.honest")}</h2>
      <ul className="small honest">
        <li>{t("here.honestAir", { km: 45 })}</li>
        {air?.kind === "ok" && air.data.measured && <li>{t("here.honestStation")}</li>}
        <li>{t("here.honestNoise")}</li>
        {place && <li>{t("here.honestTier", { place: place.name, tier: t(`place.tier_${place.tier}`) })} {t("place.stats", { tracks: place.stats?.tracks ?? 0, cells: cellCount(place) })}</li>}
      </ul>
    </section>
  );
}
