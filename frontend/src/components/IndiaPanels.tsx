/** India-wide map pieces: place search, place and air details, list views and the air legend. */
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { minutesSince, NAQI_CATEGORIES, NAQI_COLORS, NAQI_NONE, NAQI_RANGES, NAQI_TEXT, resolutionKm, resolveCategory } from "../lib/naqi";
import { airCityRows, cellCount, MODELLED_CITIES, pollutantLabel, searchPlaces, type AirGrid, type AirPoint, type AirSort, type Cell, type Optional, type Place, type PlaceList as PlaceListT } from "../lib/places";
import { formatWhen } from "../lib/sources";
import { Icon } from "./Icon";
import { Skeleton } from "./ui";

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
      <p className="small muted" style={{ margin: "6px 0 0", maxWidth: 220 }}>{t("air.legendNote")}</p>
    </aside>
  );
}

export function PlaceSearch({ places, onSelect }: { places: Optional<PlaceListT> | null; onSelect: (p: Place) => void }) {
  const { t } = useTranslation();
  const [q, setQ] = useState("");
  const hits = useMemo(() => searchPlaces(places?.kind === "ok" ? places.data.items : [], q), [places, q]);
  if (places && places.kind !== "ok") return <p className="small muted" style={{ margin: 0 }}>{t("map.placesUnavailable")}</p>;
  const choose = (p: Place) => { onSelect(p); setQ(""); };
  return (
    <form role="search" className="place-search" onSubmit={(e) => { e.preventDefault(); if (hits[0]) choose(hits[0]); }}>
      <label htmlFor="india-q" className="sr-only">{t("search.label")}</label>
      <div className="row-input">
        <input id="india-q" type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("search.placeholder")} autoComplete="off" />
        <button className="btn" aria-label={t("common.search")}><Icon name="search" /></button>
      </div>
      {q.trim().length >= 2 && (hits.length ? (
        <ul className="list results" aria-label={t("search.results")}>
          {hits.map((p) => <li key={p.id}><button type="button" className="btn ghost" onClick={() => choose(p)}>
            {p.name}{p.name_local ? ` (${p.name_local})` : ""}, {p.state} <span className="small muted">· {t(`place.tier_${p.tier}`)}</span></button></li>)}
        </ul>
      ) : <p className="small muted" role="status" style={{ margin: 0 }}>{t("search.none")}</p>)}
    </form>
  );
}

function TierBadge({ tier }: { tier: Place["tier"] }) {
  const { t } = useTranslation();
  return <span className={`badge tier-${tier}`}>{t(`place.tier_${tier}`)}</span>;
}

type CellState = { status: "idle" | "loading" | "unavailable" } | { status: "ok"; cells: Cell[] };

export function PlaceDetail({ place, cells, period, onClose, onLoadCells, onOpenCity }: {
  place: Place; cells: CellState; period: "day" | "night"; onClose: () => void; onLoadCells: () => void; onOpenCity: (id: string) => void;
}) {
  const { t } = useTranslation();
  const [lon, lat] = place.centroid;
  const city = MODELLED_CITIES.find((c) => c.id === place.id || c.name.toLowerCase() === place.name.toLowerCase());
  const dr = place.stats?.date_range;
  const shown = cells.status === "ok" ? cells.cells.filter((c) => (period === "day" ? c.laeq_day : c.laeq_night) !== null).length : 0;
  return (
    <aside className="panel detail" aria-live="polite" aria-labelledby="place-title">
      <button className="btn ghost close" onClick={onClose} aria-label={t("common.close")}><Icon name="close" /></button>
      <span className="eyebrow">{place.state}{place.kind ? ` · ${place.kind}` : ""}</span>
      <h2 id="place-title">{place.name}{place.name_local ? <span className="muted"> {place.name_local}</span> : null}</h2>
      <p><TierBadge tier={place.tier} /> <span className="badge crowd"><Icon name="mic" />{t("common.crowd")}</span></p>
      <p className="small">{t("place.stats", { tracks: place.stats?.tracks ?? 0, cells: cellCount(place) })}</p>
      {dr?.[0] && <p className="small muted">{t("place.dates", { from: dr[0]?.slice(0, 10), to: dr[1]?.slice(0, 10) ?? "…" })}</p>}
      {cells.status === "idle" && <button className="btn secondary" onClick={onLoadCells}><Icon name="download" />{t("place.loadCells")}</button>}
      {cells.status === "loading" && <p className="small" role="status">{t("place.cellsLoading")}</p>}
      {cells.status === "unavailable" && <p className="small notice" role="status">{t("place.cellsUnavailable")}</p>}
      {cells.status === "ok" && <p className="small" role="status">{shown ? t("place.cellsShown", { n: shown, period: t(`common.${period}`).toLowerCase() }) : t("place.cellsNone")}</p>}
      {city ? <p><button className="btn secondary" onClick={() => onOpenCity(city.id)}><Icon name="contour" />{t("place.openCity", { city: city.name })}</button></p>
        : <p className="small muted">{t("place.noLimit")}</p>}
      <p><Link to={`/here?lat=${lat.toFixed(5)}&lon=${lon.toFixed(5)}`}>{t("place.checkHere")} →</Link></p>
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
      <p><Link to={`/here?lat=${point.lat.toFixed(4)}&lon=${point.lon.toFixed(4)}`}>{t("place.checkHere")} →</Link></p>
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
    <p className="small">{between > 0 ? t("air.listNote", { n: between }) : null} <Link to="/here">{t("nav.here")} →</Link></p>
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
        <thead><tr><th scope="col">{t("air.name")}</th><th scope="col">{t("place.tier")}</th><th scope="col">{t("place.tracks")}</th></tr></thead>
        <tbody>{rows.map((p) => <tr key={p.id}>
          <td><button className="linklike" onClick={() => onSelect(p)} aria-label={t("place.show", { name: p.name })}>{p.name}</button> <span className="small muted">{p.state}</span></td>
          <td><TierBadge tier={p.tier} /></td>
          <td className="db">{p.stats?.tracks ?? 0}</td>
        </tr>)}</tbody>
      </table>
    </div>
  );
}
