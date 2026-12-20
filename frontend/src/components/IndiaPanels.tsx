/** India-wide map pieces: place search, place and air details, list views and the air legend. */
import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { minutesSince, NAQI_CATEGORIES, NAQI_COLORS, NAQI_NONE, NAQI_RANGES, NAQI_TEXT, resolutionKm, resolveCategory } from "../lib/naqi";
import { coordsLabel, findAddress, findMe, ROUGH_FIX_M, shortLabel, type GeoPlace } from "../lib/geo";
import { airCityRows, cellCount, haversineKm, modelledCityAt, MODELLED_CITIES, nextTier, optional, placeDistance, pollutantLabel, searchPlaces, TIER_RULES, type AirAt, type AirGrid, type AirPoint, type AirSort, type Cell, type Optional, type Place, type PlaceAt, type PlaceList as PlaceListT } from "../lib/places";
import { formatWhen } from "../lib/sources";
import { Icon } from "./Icon";
import { Db, Skeleton } from "./ui";

/** "120 m" / "1.6 km" with the locale's unit strings. */
export function useDistance() {
  const { t } = useTranslation();
  return (m: number) => (m >= 1000 ? t("common.km", { n: (m / 1000).toFixed(m >= 10_000 ? 0 : 1) }) : t("common.m", { n: Math.round(m) }));
}

/** The published coverage rule in words: tiers need enough recordings AND enough measured squares. */
export function TierRule({ className = "small muted" }: { className?: string }) {
  const { t } = useTranslation();
  const [g, s] = TIER_RULES;
  return <p className={className} style={{ margin: "4px 0 0" }}>{t("place.rule", { gt: g.minTracks, gc: g.minCells, st: s.minTracks, sc: s.minCells })}</p>;
}

/** Why a place has its tier: what the next tier up needs, or (top tier) that coverage is not a model. */
export function TierWhy({ place }: { place: Pick<Place, "tier" | "stats"> }) {
  const { t } = useTranslation();
  const next = nextTier(place);
  if (!next) return <p className="small muted">{t("place.topNote")}</p>;
  return <p className="small muted">{t("place.whyNot", { next: t(`place.tier_${next.tier}`), needTracks: next.minTracks, needCells: next.minCells, tracks: next.tracks, cells: next.cells })}</p>;
}

/** The place a point was matched to: name, coverage, and how far its nearest recording is.
 *  The data has no district boundaries, so the distance is always shown rather than implying "you are in X". */
export function PlaceMatchLine({ name, state, tier, distanceM }: { name: string; state?: string | null; tier?: Place["tier"] | null; distanceM: number | null }) {
  const { t } = useTranslation();
  const dist = useDistance();
  return <p className="small" style={{ margin: "4px 0" }}><strong>{name}</strong>{state ? `, ${state}` : ""}
    {tier && <> · {t(`place.tier_${tier}`)}</>}{distanceM !== null && <> · {t("place.away", { d: dist(distanceM) })}</>}</p>;
}

/** AQI value with its CPCB category: colour swatch plus the text label, never colour alone. */
export function NaqiChip({ naqi, category }: { naqi: number | null | undefined; category?: string | null }) {
  const { t } = useTranslation();
  const cat = resolveCategory(category, naqi);
  const none = naqi === null || naqi === undefined;
  const label = cat ? t(`naqi.${cat}`) : none ? t("air.noData") : t("naqi.unknown");
  return (
    <span className="naqi-chip" style={cat ? { background: NAQI_COLORS[cat], color: NAQI_TEXT[cat] } : undefined}>
      <span className="db">{none ? "—" : Math.round(naqi)}</span> {label}
    </span>
  );
}

export function Freshness({ iso }: { iso?: string | null }) {
  const { t } = useTranslation();
  const m = minutesSince(iso);
  if (m === null) return null;
  const text = m < 1 ? t("common.justNow") : m < 120 ? t("common.minutesAgo", { n: m }) : t("common.hoursAgo", { n: Math.round(m / 60) });
  return <time className="small muted" dateTime={iso ?? undefined}>{text}</time>;
}

export function ModelledLabel({ model, resolutionDeg }: { model?: string | null; resolutionDeg?: number | null }) {
  const { t } = useTranslation();
  return <p className="small modelled-note"><Icon name="warn" width={16} height={16} /> {t("air.modelledLabel", { model: model || "CAMS", km: resolutionKm(resolutionDeg) })}</p>;
}

export function AirStatus({ grid }: { grid: Optional<AirGrid> | null }) {
  const { t, i18n } = useTranslation();
  if (!grid) return <Skeleton lines={2} />;
  if (grid.kind === "warming") return <p className="small notice" role="status">{t("air.warming")}</p>;
  if (grid.kind === "unavailable") return <p className="small notice" role="status">{t("common.notAvailable")}. {t("air.unavailable")}</p>;
  const g = grid.data;
  const when = formatWhen(g.hour, i18n.language);
  return <>
    <ModelledLabel model={g.model} resolutionDeg={g.resolution_deg} />
    {when && <p className="small" style={{ margin: 0 }}>{t("air.forHour", { when })}</p>}
    <Freshness iso={g.generated_at} />
    {g.stale && <p className="small notice warn" role="status">{t("air.stale")}</p>}
    {g.status === "degraded" && <p className="small notice warn" role="status">{t("air.degraded")}</p>}
  </>;
}

export function AirLegend() {
  const { t } = useTranslation();
  return (
    <aside className="panel legend" aria-label={t("map.airLegend")}>
      <span className="eyebrow">{t("map.airLegend")}</span>
      <ul className="naqi-legend">
        {NAQI_CATEGORIES.map((c) => <li key={c}><span className="swatch" style={{ background: NAQI_COLORS[c] }} aria-hidden="true" />{t(`naqi.${c}`)} <span className="small muted db">{NAQI_RANGES[c]}</span></li>)}
        <li><span className="swatch" style={{ background: NAQI_NONE }} aria-hidden="true" />{t("air.noData")}</li>
      </ul>
      <p className="small muted legend-notes" style={{ margin: "6px 0 0", maxWidth: 220 }}>{t("air.legendNote")}</p>
    </aside>
  );
}

/** A point the person asked about: their own location, a searched address, or a map tap. */
export type Spot = GeoPlace & { kind: "me" | "search" | "tap" };

/** Map search: the 283 places with measurements match as you type; anything else (an address,
 * landmark or PIN code anywhere in India) goes to the address search; plus "use my location". */
export function PlaceSearch({ places, onSelect, onLocate }: {
  places: Optional<PlaceListT> | null; onSelect: (p: Place) => void; onLocate: (s: Spot) => void;
}) {
  const { t } = useTranslation();
  const [q, setQ] = useState("");
  const [addr, setAddr] = useState<GeoPlace[] | null>(null);
  const [busy, setBusy] = useState<"search" | "locate" | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const seq = useRef(0);
  const items = places?.kind === "ok" ? places.data.items : null;
  const hits = useMemo(() => searchPlaces(items ?? [], q), [items, q]);
  const text = q.trim();

  const reset = () => { seq.current++; setQ(""); setAddr(null); setMsg(null); setBusy(null); };
  const choose = (p: Place) => { onSelect(p); reset(); };
  const pick = (g: GeoPlace) => { onLocate({ ...g, label: shortLabel(g.label) || g.label, kind: "search" }); reset(); };
  const findAddresses = async () => {
    const n = ++seq.current;
    setBusy("search"); setMsg(null); setAddr(null);
    const r = await findAddress(text);
    if (n !== seq.current) return;
    setBusy(null);
    setAddr(r.hits?.length ? r.hits : null);
    setMsg(r.msg ? t(r.msg) : null);
  };
  const mine = async () => {
    const n = ++seq.current;
    setBusy("locate"); setMsg(null); setAddr(null);
    const r = await findMe();
    if (n !== seq.current) return;
    setBusy(null);
    if (r.place) { onLocate({ ...r.place, kind: "me" }); setQ(""); }
    else setMsg(t(r.msg ?? "addr.unavailable"));
  };
  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    if (hits[0]) choose(hits[0]);
    else void findAddresses();
  };

  return (
    <form role="search" className="place-search" onSubmit={submit}>
      <label htmlFor="india-q" className="sr-only">{t("search.label")}</label>
      <div className="row-input">
        <input id="india-q" type="search" value={q} maxLength={120} autoComplete="off" enterKeyHint="search" placeholder={t("loc.placeholder")}
          onChange={(e) => { setQ(e.target.value); setAddr(null); setMsg(null); }} />
        <button className="btn" disabled={busy === "search"} aria-label={t("common.search")}><Icon name="search" /></button>
      </div>
      <div className="row-wrap">
        <button type="button" className="btn ghost" onClick={mine} disabled={busy === "locate"}>
          <Icon name="locate" />{busy === "locate" ? t("addr.locating") : t("addr.useMine")}
        </button>
      </div>
      {places && places.kind !== "ok" && <p className="small muted" style={{ margin: 0 }}>{t("map.placesUnavailable")}</p>}
      {text.length >= 2 && hits.length > 0 && (
        <ul className="list results" aria-label={t("search.results")}>
          {hits.map((p) => <li key={p.id}><button type="button" className="btn ghost" onClick={() => choose(p)}>
            {p.name}{p.name_local ? ` (${p.name_local})` : ""}, {p.state} <span className="small muted">· {t(`place.tier_${p.tier}`)}</span></button></li>)}
        </ul>
      )}
      {text.length >= 3 && !addr && busy !== "search" && (
        <button type="button" className="linklike small" onClick={() => void findAddresses()}>{t("loc.findAddress", { q: text })}</button>
      )}
      {busy === "search" && <p className="small muted" role="status" style={{ margin: 0 }}>{t("common.loading")}</p>}
      {msg && <p className="small" role="alert" style={{ margin: 0 }}>{msg}</p>}
      {addr && (
        <ul className="list results" aria-label={t("addr.results")}>
          {addr.map((g, i) => <li key={`${g.lat},${g.lon},${i}`}><button type="button" className="btn ghost" onClick={() => pick(g)}>{shortLabel(g.label, 4) || g.label}</button></li>)}
        </ul>
      )}
    </form>
  );
}

const kmText = (km: number) => (km < 10 ? km.toFixed(1) : String(Math.round(km)));

/** What we know at one point anywhere in India: modelled air, measured noise nearby (or the
 * nearest place that has some), and where to go next. Never claims a legal limit outside the
 * modelled cities. */
export function SpotDetail({ spot, places, onSelectPlace, onClose }: {
  spot: Spot; places: Place[]; onSelectPlace: (p: Place) => void; onClose: () => void;
}) {
  const { t } = useTranslation();
  const [air, setAir] = useState<Optional<AirAt> | null>(null);
  const [noise, setNoise] = useState<Optional<PlaceAt> | null>(null);
  const { lat, lon } = spot;
  useEffect(() => {
    let live = true;
    setAir(null); setNoise(null);
    const q = `lat=${lat.toFixed(5)}&lon=${lon.toFixed(5)}`;
    void optional<AirAt>(`/air/at?${q}`).then((r) => live && setAir(r));
    void optional<PlaceAt>(`/places/at?${q}`).then((r) => live && setNoise(r));
    return () => { live = false; };
  }, [lat, lon]);

  const city = modelledCityAt(lon, lat);
  const cells = noise?.kind === "ok" && Array.isArray(noise.data.nearest_cells) ? noise.data.nearest_cells : [];
  const inside = noise?.kind === "ok" ? noise.data.place : null;
  const insideDist = noise?.kind === "ok" ? placeDistance(noise.data) : null;
  const insideHasData = !!inside && cellCount(inside) > 0;
  const nearest = useMemo(() => {
    let best: { p: Place; km: number } | null = null;
    for (const p of places) {
      if (cellCount(p) <= 0 || !Array.isArray(p.centroid)) continue;
      const km = haversineKm([lon, lat], p.centroid);
      if (!best || km < best.km) best = { p, km };
    }
    return best;
  }, [places, lat, lon]);
  const rough = spot.accuracy_m !== undefined && spot.accuracy_m > ROUGH_FIX_M;
  const q = `lat=${lat.toFixed(5)}&lon=${lon.toFixed(5)}`;
  const title = shortLabel(spot.label) || coordsLabel(lat, lon);
  const a = air?.kind === "ok" ? air.data : null;

  return (
    <aside className="panel detail" aria-live="polite" aria-labelledby="spot-title">
      <button className="btn ghost close" onClick={onClose} aria-label={t("loc.close")}><Icon name="close" /></button>
      <span className="eyebrow">{t(`loc.kind_${spot.kind}`)}{spot.accuracy_m ? ` · ${t("addr.accuracy", { n: spot.accuracy_m })}` : ""}</span>
      <h2 id="spot-title">{title}</h2>
      {rough && <p className="small notice warn" role="status">{t("addr.rough")}</p>}

      <h3 className="eyebrow" style={{ marginTop: 12 }}>{t("loc.airHere")}</h3>
      {!air ? <Skeleton lines={1} />
        : air.kind === "warming" ? <p className="small notice" role="status">{t("air.warming")}</p>
        : !a?.modelled ? <p className="small notice" role="status">{t("common.notAvailable")}. {t("air.unavailable")}</p>
        : <>
          <p style={{ margin: "4px 0" }}><span className="small">{t("air.aqi")}: </span><NaqiChip naqi={a.modelled.naqi} category={a.modelled.category} /></p>
          <p className="small modelled-note"><Icon name="warn" width={16} height={16} /> {typeof a.modelled.distance_km === "number" && a.modelled.distance_km >= 1
            ? t("loc.airNote", { km: kmText(a.modelled.distance_km) }) : t("loc.airNoteNear")}</p>
          <Freshness iso={a.generated_at} />
        </>}
      {a?.measured && <p className="small" style={{ margin: "4px 0" }}>
        <span className="badge official"><Icon name="station" />{t("common.official")}</span>{" "}{t("here.measuredNearby")}: {a.measured.name ?? a.measured.station}
        {typeof a.measured.max_reported_subindex === "number" && <> · {t("here.stationSubindex", { n: Math.round(a.measured.max_reported_subindex), p: (a.measured.max_reported_pollutant ?? "").toUpperCase() })}</>}
        {typeof a.measured.distance_km === "number" && <> · <span className="mono">{t("common.km", { n: kmText(a.measured.distance_km) })}</span></>}
      </p>}

      <h3 className="eyebrow" style={{ marginTop: 12 }}>{t("loc.noiseHere")}</h3>
      {!noise ? <Skeleton lines={1} />
        : noise.kind !== "ok" ? <p className="small notice" role="status">{t("loc.noiseUnavailable")}</p>
        : <>{inside && <PlaceMatchLine name={inside.name} state={inside.state} tier={inside.tier} distanceM={insideDist} />}{cells.length > 0 ? <>
          <p className="small" style={{ margin: "4px 0" }}>{t("loc.cellsNear", { n: cells.length, m: Math.round(cells[0].distance_m ?? 0) })}</p>
          <ul className="list" aria-label={t("loc.nearestSquare")}>
            <li><span>{t("common.day")}</span><Db value={cells[0].laeq_day} /></li>
            <li><span>{t("common.night")}</span><Db value={cells[0].laeq_night} /></li>
          </ul>
          <p className="small muted"><span className="badge crowd"><Icon name="mic" />{t("common.crowd")}</span> {t("loc.crowdNote")}</p>
        </> : <p className="small" style={{ margin: "4px 0" }}>{t("loc.noNoise")}</p>}</>}
      {inside && insideHasData && <p><button className="btn secondary" onClick={() => onSelectPlace(places.find((p) => p.id === inside.id) ?? inside)}>
        <Icon name="contour" />{t("loc.showPlace", { name: inside.name })}</button></p>}
      {!insideHasData && cells.length === 0 && nearest && <p><button className="btn secondary" onClick={() => onSelectPlace(nearest.p)}>
        <Icon name="pin" />{t("loc.nearestPlace", { name: nearest.p.name, km: kmText(nearest.km) })}</button></p>}

      {city ? <p><Link to={`/report?${q}`}>{t("loc.reportLink", { city: city.name })} →</Link></p>
        : <><p className="small muted">{t("place.noLimit")}</p><p><Link to={`/report?${q}`}>{t("loc.fullPicture")} →</Link></p></>}
      <p><Link to="/record">{t("here.helpMeasure")} →</Link></p>
    </aside>
  );
}

function TierBadge({ tier }: { tier: Place["tier"] }) {
  const { t } = useTranslation();
  return <span className={`badge tier-${tier}`}>{t(`place.tier_${tier}`)}</span>;
}

type CellState = { status: "idle" | "loading" | "unavailable" } | { status: "ok"; cells: Cell[] };

/** Day or night levels of the loaded cells, for describing them in words when there is no map. */
function levelSummary(cells: Cell[], period: "day" | "night") {
  const v = cells.map((c) => (period === "day" ? c.laeq_day : c.laeq_night)).filter((x): x is number => typeof x === "number" && Number.isFinite(x)).sort((a, b) => a - b);
  if (!v.length) return null;
  const mid = v.length % 2 ? v[(v.length - 1) / 2] : (v[v.length / 2 - 1] + v[v.length / 2]) / 2;
  return { n: v.length, min: v[0].toFixed(1), max: v[v.length - 1].toFixed(1), median: mid.toFixed(1) };
}

export function PlaceDetail({ place, cells, period, onClose, onLoadCells, onOpenCity, mapless = false }: {
  place: Place; cells: CellState; period: "day" | "night"; onClose: () => void; onLoadCells: () => void; onOpenCity: (id: string) => void;
  /** No map on screen (low-bandwidth or no WebGL): describe the cells in words instead of "shown". */
  mapless?: boolean;
}) {
  const { t } = useTranslation();
  const [lon, lat] = place.centroid;
  const city = MODELLED_CITIES.find((c) => c.id === place.id || c.name.toLowerCase() === place.name.toLowerCase());
  const dr = place.stats?.date_range;
  const shown = cells.status === "ok" ? cells.cells.filter((c) => (period === "day" ? c.laeq_day : c.laeq_night) !== null).length : 0;
  const summary = mapless && cells.status === "ok" ? levelSummary(cells.cells, period) : null;
  return (
    <aside className="panel detail" aria-live="polite" aria-labelledby="place-title">
      <button className="btn ghost close" onClick={onClose} aria-label={t("common.close")}><Icon name="close" /></button>
      <span className="eyebrow">{place.state}{place.kind ? ` · ${place.kind}` : ""}</span>
      <h2 id="place-title">{place.name}{place.name_local ? <span className="muted"> {place.name_local}</span> : null}</h2>
      <p><TierBadge tier={place.tier} /> <span className="badge crowd"><Icon name="mic" />{t("common.crowd")}</span></p>
      <p className="small">{t("place.stats", { tracks: place.stats?.tracks ?? 0, cells: cellCount(place) })}</p>
      <TierWhy place={place} />
      {dr?.[0] && <p className="small muted">{t("place.dates", { from: dr[0]?.slice(0, 10), to: dr[1]?.slice(0, 10) ?? "…" })}</p>}
      {cells.status === "idle" && <button className="btn secondary" onClick={onLoadCells}><Icon name="download" />{t("place.loadCells")}</button>}
      {cells.status === "loading" && <p className="small" role="status">{t("place.cellsLoading")}</p>}
      {cells.status === "unavailable" && <p className="small notice" role="status">{t("place.cellsUnavailable")}</p>}
      {cells.status === "ok" && <p className="small" role="status">{!shown ? t("place.cellsNone")
        : summary ? t("loc.cellsSummary", { ...summary, period: t(`common.${period}`) })
        : t("place.cellsShown", { n: shown, period: t(`common.${period}`).toLowerCase() })}</p>}
      {city ? <p><button className="btn secondary" onClick={() => onOpenCity(city.id)}><Icon name="contour" />{t("place.openCity", { city: city.name })}</button></p>
        : <p className="small muted">{t("place.noLimit")}</p>}
      <p><Link to={`/report?lat=${lat.toFixed(5)}&lon=${lon.toFixed(5)}`}>{t("place.checkHere")} →</Link></p>
    </aside>
  );
}

const POLLUTANTS: (keyof AirPoint & string)[] = ["pm25", "pm10", "no2", "o3", "so2", "co"];
const DEFAULT_UNITS: Record<string, string> = { pm25: "µg/m³", pm10: "µg/m³", no2: "µg/m³", o3: "µg/m³", so2: "µg/m³", co: "mg/m³" };

export function AirDetail({ grid, point, onClose }: { grid: AirGrid; point: AirPoint; onClose: () => void }) {
  const { t, i18n } = useTranslation();
  const name = point.name || t("here.at", { lat: point.lat.toFixed(2), lon: point.lon.toFixed(2) });
  const when = formatWhen(grid.hour, i18n.language);
  const units = { ...DEFAULT_UNITS, ...(grid.units ?? {}) };
  const values = POLLUTANTS.filter((k) => typeof point[k] === "number" && Number.isFinite(point[k] as number));
  return (
    <aside className="panel detail" aria-live="polite" aria-labelledby="air-title">
      <button className="btn ghost close" onClick={onClose} aria-label={t("common.close")}><Icon name="close" /></button>
      <span className="eyebrow">{point.name ? t("air.cityPoint") : t("air.point")} · {t("common.modelled")}</span>
      <h2 id="air-title">{name}</h2>
      <p><span className="small">{t("air.aqi")}: </span><NaqiChip naqi={point.naqi} category={point.category} /></p>
      <ModelledLabel model={grid.model} resolutionDeg={grid.resolution_deg} />
      <Freshness iso={grid.generated_at} />
      {point.prominent && <p className="small">{t("air.prominent")}: <strong>{pollutantLabel(point.prominent)}</strong></p>}
      {values.length > 0 && <>
        <table className="data compact"><caption className="small muted">{when ? t("air.forHour", { when }) : t("air.pollutants")}</caption><tbody>
          {values.map((k) => <tr key={k}><th scope="row">{pollutantLabel(k)}</th>
            <td className="db">{(point[k] as number).toFixed(k === "co" ? 2 : 1)} <span className="small muted">{units[k]}</span></td></tr>)}
        </tbody></table>
        <p className="small muted">{t("air.hourlyNote")}</p>
      </>}
      {grid.attribution && <p className="small muted">{grid.attribution}</p>}
      <p><Link to={`/report?lat=${point.lat.toFixed(4)}&lon=${point.lon.toFixed(4)}`}>{t("place.checkHere")} →</Link></p>
    </aside>
  );
}

/** The named city points of the air grid, worst first or by name, with a filter. The unnamed grid
 *  points between cities are on the map; for any other spot the list points to "Air & noise here". */
export function AirList({ grid, points, onSelect }: { grid: Optional<AirGrid> | null; points: AirPoint[]; onSelect: (i: number) => void }) {
  const { t } = useTranslation();
  const [sort, setSort] = useState<AirSort>("worst");
  const [q, setQ] = useState("");
  const all = useMemo(() => airCityRows(points, sort), [points, sort]);
  const rows = useMemo(() => (q.trim() ? airCityRows(points, sort, q) : all), [points, sort, q, all]);
  if (!grid || grid.kind !== "ok") return <AirStatus grid={grid} />;
  const between = points.length - all.length;
  return <>
    <div className="row-wrap air-list-tools">
      <label className="small">{t("air.sortLabel")}{" "}
        <select className="compact-select" value={sort} onChange={(e) => setSort(e.target.value as AirSort)}>
          <option value="worst">{t("air.sortWorst")}</option><option value="name">{t("air.sortName")}</option>
        </select>
      </label>
      <label htmlFor="air-filter" className="sr-only">{t("air.filter")}</label>
      <input id="air-filter" type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("air.filter")} autoComplete="off" />
    </div>
    {rows.length === 0 ? <p className="small muted" role="status">{t("air.noMatch")}</p> : (
      <div className="table-wrap">
        <table className="data">
          <caption className="small">{t("air.listTitle")} · {t("air.cities", { n: rows.length })} · {t("common.modelled")}</caption>
          <thead><tr><th scope="col">{t("air.name")}</th><th scope="col">{t("air.aqi")} · {t("air.category")}</th><th scope="col">{t("air.prominent")}</th></tr></thead>
          <tbody>{rows.map(({ p, i }) => <tr key={i}>
            <td><button className="linklike" onClick={() => onSelect(i)} aria-label={t("air.show", { name: p.name })}>{p.name}</button></td>
            <td><NaqiChip naqi={p.naqi} category={p.category} /></td>
            <td className="small">{pollutantLabel(p.prominent) || "—"}</td>
          </tr>)}</tbody>
        </table>
      </div>
    )}
    <p className="small">{between > 0 ? t("air.listNote", { n: between }) : null} <Link to="/report">{t("nav.here")} →</Link></p>
  </>;
}

export function PlaceList({ places, onSelect }: { places: Optional<PlaceListT> | null; onSelect: (p: Place) => void }) {
  const { t } = useTranslation();
  const rows = useMemo(() => {
    if (places?.kind !== "ok") return [];
    const rank = { modelled: 0, measured: 1, sparse: 2 };
    return [...places.data.items].sort((a, b) => rank[a.tier] - rank[b.tier] || (b.stats?.tracks ?? 0) - (a.stats?.tracks ?? 0)).slice(0, 200);
  }, [places]);
  if (!places) return <Skeleton lines={3} />;
  if (places.kind !== "ok") return <p className="small notice" role="status">{t("map.placesUnavailable")}</p>;
  return (
    <div className="table-wrap">
      <table className="data">
        <caption className="small">{t("place.list")}</caption>
        <thead><tr><th scope="col">{t("air.name")}</th><th scope="col">{t("place.tier")}</th><th scope="col">{t("place.tracksCells")}</th></tr></thead>
        <tbody>{rows.map((p) => <tr key={p.id}>
          <td><button className="linklike" onClick={() => onSelect(p)} aria-label={t("place.show", { name: p.name })}>{p.name}</button> <span className="small muted">{p.state}</span></td>
          <td><TierBadge tier={p.tier} /></td>
          <td className="db">{p.stats?.tracks ?? 0} / {cellCount(p)}</td>
        </tr>)}</tbody>
      </table>
      <TierRule />
    </div>
  );
}
