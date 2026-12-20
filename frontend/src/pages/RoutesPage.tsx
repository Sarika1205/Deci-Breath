/** Walk the quieter way, anywhere in India. From and To are typed (address, landmark, PIN) or
 * "my location"; the map is optional. Noise is modelled inside Chennai/Bengaluru and measured
 * (crowd phones) elsewhere, always with how much of each route has data. Air is modelled for the
 * whole trip and never used to pick a street. */
import type { FeatureCollection } from "geojson";
import { useContext, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { AddressInput } from "../components/AddressInput";
import { Icon } from "../components/Icon";
import { NaqiChip } from "../components/IndiaPanels";
import { Badge, Empty, ErrorState, Segmented, Skeleton } from "../components/ui";
import { api } from "../lib/api";
import { ThemeCtx } from "../lib/city";
import { inIndia, reverseName, type GeoPlace } from "../lib/geo";
import { useLowData } from "../lib/lowData";
import { INDIA_BBOX, modelledCityAt } from "../lib/places";
import { coordLabel, errorKey, fmtPt, MAX_KM, placeFromParam, routeProblem, type RouteAir, type RouteOut, type RoutesResponse } from "../lib/routes";
import { NoiseMap } from "../map/NoiseMap";

export default function RoutesPage() {
  const { t } = useTranslation();
  const dark = useContext(ThemeCtx);
  const low = useLowData();
  const [params] = useSearchParams();
  const nav = useNavigate();
  const location = useLocation();
  const [from, setFrom] = useState<GeoPlace | null>(() => placeFromParam(params.get("from")));
  const [to, setTo] = useState<GeoPlace | null>(() => placeFromParam(params.get("to")));
  const [when, setWhen] = useState<"day" | "night">("day");
  const [result, setResult] = useState<RoutesResponse | null>(null);
  const [sel, setSel] = useState(0);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [problem, setProblem] = useState<{ key: string; km?: number } | null>(null);
  const [mapWanted, setMapWanted] = useState(false);
  const req = useRef(0);

  /** Replace a place's coordinate label with a readable name once it arrives. */
  const nameLater = (p: GeoPlace) => {
    void reverseName(p.lat, p.lon).then((label) => {
      const swap = (q: GeoPlace | null) => (q && q.lat === p.lat && q.lon === p.lon && q.label === p.label ? { ...q, label } : q);
      setFrom(swap); setTo(swap);
    });
  };
  // Links such as /routes?to=lon,lat (from the address report) arrive with coordinates only.
  useEffect(() => {
    if (from) nameLater(from);
    if (to) nameLater(to);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Keep the URL shareable, and forget old results whenever an end or the time changes.
  useEffect(() => {
    req.current++;
    setResult(null); setErr(null); setProblem(null); setBusy(false);
    // Built by hand so the commas stay readable in shared links (URLSearchParams would encode them).
    const parts = [from && `from=${fmtPt(from)}`, to && `to=${fmtPt(to)}`].filter(Boolean);
    const search = parts.length ? `?${parts.join("&")}` : "";
    if (search !== location.search) nav({ search }, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [from?.lat, from?.lon, to?.lat, to?.lon, when]);

  const find = async () => {
    if (!from || !to) return;
    const p = routeProblem(from, to);
    setProblem(p);
    if (p) return;
    const id = ++req.current;
    setBusy(true); setErr(null); setResult(null);
    try {
      const r = await api<RoutesResponse>(`/routes/quiet?origin=${fmtPt(from)}&destination=${fmtPt(to)}&when=${when}`);
      if (id !== req.current) return;
      setResult({ ...r, routes: Array.isArray(r?.routes) ? r.routes : [] }); setSel(0);
    } catch (e) {
      if (id === req.current) setErr(t(errorKey(e)));
    } finally {
      if (id === req.current) setBusy(false);
    }
  };

  const swapEnds = () => { setFrom(to); setTo(from); };

  const pick = (lon: number, lat: number) => {
    if (!inIndia(lat, lon)) { setProblem({ key: "routes.outsideIndia" }); return; }
    const place: GeoPlace = { lon, lat, label: coordLabel(lat, lon) };
    // Fill whichever end is missing; with both set, a tap starts over from a new "From".
    if (!from) setFrom(place);
    else if (!to) setTo(place);
    else { setFrom(place); setTo(null); }
    nameLater(place);
  };

  const routes = result?.routes ?? null;
  const fc = useMemo<FeatureCollection | null>(() => routes && {
    type: "FeatureCollection",
    features: routes.map((r, i) => ({ type: "Feature", properties: { primary: i === sel }, geometry: r.geometry })),
  }, [routes, sel]);
  const pins = useMemo(() => [from && { lon: from.lon, lat: from.lat, label: "A" }, to && { lon: to.lon, lat: to.lat, label: "B" }]
    .filter(Boolean) as { lon: number; lat: number; label: string }[], [from, to]);
  const cityA = from ? modelledCityAt(from.lon, from.lat) : null;
  const city = cityA && to && modelledCityAt(to.lon, to.lat)?.id === cityA.id ? cityA : null;
  const focus = useMemo(() => {
    const pts = routes?.length ? routes.flatMap((r) => r.geometry.coordinates) : pins.map((p) => [p.lon, p.lat]);
    if (pts.length < 2) return null;
    const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
    const bbox: [number, number, number, number] = [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
    return { key: bbox.map((v) => v.toFixed(4)).join(","), bbox };
  }, [routes, pins]);
  const near = from ?? to;
  const startBbox: [number, number, number, number] = near ? [near.lon - 0.05, near.lat - 0.05, near.lon + 0.05, near.lat + 0.05] : INDIA_BBOX;
  const showMap = !low.on || mapWanted;
  const measured = result?.basis === "measured";
  const anyNoise = !!routes?.some((r) => r.exposure_leq_db !== null);

  return (
    <div className="page">
      <div className="split">
        <div>
          <span className="eyebrow">{t("nav.routes")}</span>
          <h1>{t("routes.title")}</h1>
          <p>{t("routes.lead")}</p>
          <section aria-label={t("routes.ends")} className="routes-ends">
            <AddressInput label={t("routes.from")} value={from} onChange={setFrom} />
            <button type="button" className="btn ghost" onClick={swapEnds} disabled={!from && !to} aria-label={t("routes.swap")}>
              <span aria-hidden="true">⇅</span>{t("routes.swapShort")}
            </button>
            <AddressInput label={t("routes.to")} value={to} onChange={setTo} allowMyLocation={false} />
          </section>
          <div className="row-wrap" style={{ margin: "var(--s3) 0" }}>
            <Segmented label={t("map.time")} value={when} onChange={setWhen} options={[{ value: "day", label: t("common.day"), icon: "sun" }, { value: "night", label: t("common.night"), icon: "moon" }]} />
            <button className="btn" disabled={!from || !to || busy} onClick={find}><Icon name="route" />{t("routes.find")}</button>
          </div>
          {(!from || !to) && <p className="small muted">{t("routes.needBoth")}</p>}
          {problem && <p className="notice warn" role="alert">{t(problem.key, { km: problem.km, max: MAX_KM })}</p>}
          {busy && <div role="status" aria-label={t("common.loading")}><Skeleton lines={3} /></div>}
          {err && <ErrorState message={err} onRetry={find} />}
          {routes && routes.length === 0 && <Empty title={t("routes.none")}>{t("routes.noneHint")}</Empty>}
          {routes && routes.length > 0 && <>
            <p className="small notice">
              {measured ? t("routes.basisMeasured") : t("routes.basisModelled", { city: city?.name ?? "" })}
              {measured && !anyNoise && <><br /><strong>{t("routes.noNoiseAny")}</strong></>}
            </p>
            <ol className="route-list" aria-label={t("routes.results")}>
              {routes.map((r, i) => <RouteCard key={i} r={r} i={i} selected={i === sel} onSelect={() => setSel(i)} />)}
            </ol>
            <AirSummary air={result?.air ?? null} />
            {measured && <p><Link className="btn secondary" to="/record"><Icon name="mic" />{t("routes.helpMeasure")}</Link></p>}
            <p className="small muted"><Badge kind="crowd" /> {measured ? t("routes.crowdNote") : t("routes.modelNote")}</p>
          </>}
        </div>
        <div>
          {showMap ? <div className="here-map">
            <NoiseMap city={city?.id ?? ""} bbox={startBbox} layers={{ contours: !!city }} band={when} dark={dark} still={low.on}
              pins={pins} routes={fc} focus={focus} label={t("routes.mapLabel")} onPick={pick} />
          </div> : <button className="btn secondary" onClick={() => setMapWanted(true)}><Icon name="map" />{t("routes.showMap")}</button>}
          <p className="small muted">{t("routes.pick", { which: !from || to ? t("routes.from") : t("routes.to") })}</p>
        </div>
      </div>
    </div>
  );
}

function RouteCard({ r, i, selected, onSelect }: { r: RouteOut; i: number; selected: boolean; onSelect: () => void }) {
  const { t } = useTranslation();
  const measured = r.basis === "measured";
  const pct = Math.round(r.coverage * 100);
  const comparable = r.comparable ?? (r.exposure_leq_db !== null && r.coverage >= 0.5);
  const title = r.tags.map((x) => t(`routes.${x}`)).join(" · ") || t("routes.route", { n: i + 1 });
  const quieter = (r.quieter_by_db ?? 0) > 0 ? t("routes.quieterBy", { n: r.quieter_by_db }) : null;
  const extra = r.extra_minutes > 0 ? t("routes.extra", { n: r.extra_minutes }) : null;
  return (
    <li>
      <button type="button" className="route-card" aria-pressed={selected} onClick={onSelect}>
        <span className="route-head"><strong>{title}</strong>
          <span className="mono">{t("routes.walk", { min: Math.max(1, Math.round(r.duration_s / 60)), km: (r.distance_m / 1000).toFixed(1) })}</span></span>
        {r.exposure_leq_db === null ? <span className="small">{measured ? t("routes.noNoise") : t("routes.noModel")}</span> : <>
          <span className="small">{t(measured ? "routes.measuredAvg" : "routes.modelledAvg", { db: r.exposure_leq_db.toFixed(1) })}
            {" · "}{t(measured ? "routes.measuredOn" : "routes.modelledOn", { p: pct })}</span>
          {r.loud_share !== null && r.loud_share > 0 && <span className="small">{t("routes.loud", { p: Math.round(r.loud_share * 100) })}</span>}
          {!comparable && <span className="small muted">{t("routes.tooThin")}</span>}
        </>}
        {(quieter || extra) && <span className="small">{[quieter, extra].filter(Boolean).join(" · ")}</span>}
        {measured && (r.measured_cells ?? 0) > 0 && <span className="small muted">{t("routes.cells", { n: r.measured_cells })}</span>}
      </button>
    </li>
  );
}

function AirSummary({ air }: { air: RouteAir | null }) {
  const { t } = useTranslation();
  if (!air) return null;
  return (
    <section className="rule-top" aria-label={t("routes.airTitle")}>
      <h2 style={{ fontSize: "1.05rem", margin: "0 0 4px" }}>{t("routes.airTitle")}</h2>
      {air.status === "ok" ? <>
        <p style={{ margin: "0 0 4px" }}><NaqiChip naqi={air.naqi} category={air.category} /></p>
        <p className="small muted" style={{ margin: 0 }}>{t("routes.airNote")}</p>
      </> : <p className="small">{air.status === "warming_up" ? t("air.warming") : t("air.unavailable")}</p>}
    </section>
  );
}
