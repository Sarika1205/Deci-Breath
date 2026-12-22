import { useCallback, useContext, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { Icon } from "../components/Icon";
import { Badge, Db, Segmented, WakeNotice } from "../components/ui";
import { AirDetail, AirLegend, AirList, AirStatus, PlaceDetail, PlaceList, PlaceSearch, SpotDetail, TierRule, type Spot } from "../components/IndiaPanels";
import { ThemeCtx, useCity } from "../lib/city";
import { ISOPHONES } from "../lib/contours";
import { coordsLabel, inIndia, reverseName } from "../lib/geo";
import { useLowData } from "../lib/lowData";
import { readKey, writeKey } from "../lib/storage";
import { looksCold, useServerWake } from "../lib/wake";
import { cellCount, cellsToObjects, INDIA_BBOX, loadPlaces, optional, type AirGrid, type Cell, type Cells, type Optional, type Place, type PlaceList as PlaceListT } from "../lib/places";
import { NoiseMap, type LayerKey, type PickedFeature } from "../map/NoiseMap";
import { ISO_COLORS, ISO_COLORS_DARK } from "../map/style";

const HOURS = ["00", "03", "06", "09", "12", "15", "18", "21"];
type Mode = "day" | "night" | "hour";
type MapLayer = "noise" | "air";
const NIGHT_LIMIT: Record<string, number> = { residential: 45, commercial: 55, industrial: 70, silence: 40 };
const DAY_LIMIT: Record<string, number> = { residential: 55, commercial: 65, industrial: 75, silence: 50 };
type Focus = { key: string; bbox: [number, number, number, number] };
type CellState = { status: "idle" | "loading" | "unavailable" } | { status: "ok"; cells: Cell[] };
/** The layer the map opens on: the last one used, else air (it covers all of India; noise is one tap away). */
function storedLayer(): MapLayer {
  return readKey("mapLayer") === "noise" ? "noise" : "air";
}
/** A spot with a modelled noise level (high confidence), a ranked hotspot and live air: the best first look. */
export const SAMPLE_REPORT = "/report?lat=12.96847&lon=77.53873&label=Hosahalli%2C%20Bengaluru";
type Detail = { kind: "feature"; f: PickedFeature } | { kind: "place"; place: Place } | { kind: "air"; index: number } | { kind: "spot" } | null;


export default function MapPage() {
  const { t } = useTranslation();
  const dark = useContext(ThemeCtx);
  const low = useLowData();
  const { city, cities, setCity, chosen } = useCity();
  const [layer, setLayer] = useState<MapLayer>(storedLayer);
  const [mode, setMode] = useState<Mode>("night");
  const [hour, setHour] = useState(7); // 21:00
  const [playing, setPlaying] = useState(false);
  const [missing, setMissing] = useState<false | "band" | "model">(false);
  const [layers, setLayers] = useState<Record<LayerKey | "places", boolean>>({ contours: true, hotspots: true, stations: true, sensitive: false, cases: false, places: true });
  const [detail, setDetail] = useState<Detail>(null);
  const [focus, setFocus] = useState<Focus | null>(null);
  const [listOpen, setListOpen] = useState(false);
  /** Phones: the time and layer options fold away so the panel leaves most of the map visible. */
  const [optionsOpen, setOptionsOpen] = useState(false);
  const [mapWanted, setMapWanted] = useState(false);
  const [places, setPlaces] = useState<Optional<PlaceListT> | null>(null);
  const [air, setAir] = useState<Optional<AirGrid> | null>(null);
  const [cells, setCells] = useState<CellState>({ status: "idle" });
  const [spot, setSpot] = useState<Spot | null>(null);
  const [mapFailed, setMapFailed] = useState(false);
  const [tapNote, setTapNote] = useState(false);
  const band = mode === "hour" ? HOURS[hour] : mode;
  const cellPeriod: "day" | "night" = mode === "hour" ? (hour >= 2 && hour <= 6 ? "day" : "night") : mode;
  const showMap = (!low.on || mapWanted) && !mapFailed;

  useEffect(() => {
    if (!playing || low.on) return;
    const id = setInterval(() => setHour((h) => (h + 1) % 8), 1400);
    return () => clearInterval(id);
  }, [playing, low.on]);

  // The free API host sleeps when idle: say so, wait for it, then load again (never a bare "not available").
  const [gen, setGen] = useState(0);
  const anyFailed = air?.kind === "unavailable" || places?.kind === "unavailable";
  // Once awake, load again what failed; requests still on their way are left to finish.
  const reloadFailed = useCallback(() => {
    if (!anyFailed) return;
    setAir((a) => (a?.kind === "unavailable" ? null : a));
    setPlaces((p) => (p?.kind === "unavailable" ? null : p));
    setGen((g) => g + 1);
  }, [anyFailed]);
  const wake = useServerWake(reloadFailed);
  const startWake = wake.start;
  useEffect(() => { void loadPlaces().then(setPlaces); }, [gen]);
  useEffect(() => { writeKey("mapLayer", layer); }, [layer]);
  // Fetched when the air layer is shown and again after the server wakes; a failure is not retried in a loop.
  const airOk = air?.kind === "ok";
  useEffect(() => {
    if (layer !== "air" || airOk) return;
    let live = true;
    void optional<AirGrid>("/air/grid").then((r) => live && setAir(r));
    return () => { live = false; };
  }, [layer, airOk, gen]);
  const coldFailure = [air, places].some((r) => r?.kind === "unavailable" && looksCold(r.status));
  useEffect(() => { if (coldFailure) startWake(); }, [coldFailure, startWake]);
  // No answer within 6 s on first load also means a sleeping host.
  const pending = places === null || (layer === "air" && air === null);
  useEffect(() => {
    if (!pending) return;
    const id = setTimeout(startWake, 6000);
    return () => clearTimeout(id);
  }, [pending, startWake]);
  const waking = wake.phase !== "idle" && !(airOk && places?.kind === "ok");

  const placeItems = useMemo(() => (places?.kind === "ok" ? places.data.items : []), [places]);
  const airPoints = useMemo(() => (air?.kind === "ok" && Array.isArray(air.data.points) ? air.data.points : []), [air]);
  // India-wide until the person picks a modelled city: never assume Chennai.
  const homeBox = chosen ? city.bbox : INDIA_BBOX;
  // Keyed on the point only: a name arriving later must not re-centre the map.
  const spotLat = spot?.lat, spotLon = spot?.lon;
  const pins = useMemo(() => (spotLat !== undefined && spotLon !== undefined ? [{ lon: spotLon, lat: spotLat, label: "" }] : []), [spotLat, spotLon]);

  const loadCells = (p: Place) => {
    setCells({ status: "loading" });
    void optional<Cells>(`/places/${encodeURIComponent(p.id)}/cells`).then((r) =>
      setCells(r.kind === "ok" && Array.isArray(r.data.rows) ? { status: "ok", cells: cellsToObjects(r.data) } : { status: "unavailable" }));
  };
  const selectPlace = (p: Place) => {
    setLayer("noise");
    setDetail({ kind: "place", place: p });
    setFocus({ key: `place:${p.id}`, bbox: p.bbox });
    setCells({ status: "idle" });
    if (showMap && (p.stats ? cellCount(p) : 1) > 0) loadCells(p);
  };
  /** Show what we know at a point: from "use my location", an address search or a map tap. */
  const goToSpot = (s: Spot) => {
    setTapNote(false);
    setSpot(s);
    setDetail({ kind: "spot" });
    const r = layer === "air" ? 0.6 : 0.01;
    setFocus({ key: `spot:${s.lat},${s.lon}:${Date.now()}`, bbox: [s.lon - r, s.lat - r, s.lon + r, s.lat + r] });
  };
  const switchLayer = (l: MapLayer) => {
    setLayer(l);
    setDetail((d) => (d?.kind === "spot" ? d : null));
    if (l === "air") setFocus(spot ? { key: `spot-air:${Date.now()}`, bbox: around(spot.lon, spot.lat) } : { key: `india:${Date.now()}`, bbox: INDIA_BBOX });
  };
  const onFeature = (f: PickedFeature) => {
    if (f.layer === "place") {
      const p = placeItems.find((x) => x.id === f.props.id);
      if (p) selectPlace(p);
    } else if (f.layer === "air") setDetail({ kind: "air", index: Number(f.props.i) });
    else setDetail({ kind: "feature", f });
  };
  const onPick = (lon: number, lat: number) => {
    if (!inIndia(lat, lon)) { setTapNote(true); return; }
    const s: Spot = { lat, lon, label: coordsLabel(lat, lon), kind: "tap" };
    goToSpot(s);
    // Name the point when we can; keep the coordinates if the person has moved on meanwhile.
    void reverseName(lat, lon).then((label) => setSpot((cur) => (cur && cur.lat === lat && cur.lon === lon ? { ...cur, label } : cur)));
  };

  const ramp = dark ? ISO_COLORS_DARK : ISO_COLORS;
  const toggles: [LayerKey | "places", string][] = [["places", "map.places"], ["hotspots", "map.hotspots"], ["stations", "map.stations"], ["sensitive", "map.sensitive"], ["cases", "map.cases"]];
  // Contours, hotspots, school/hospital alerts and cases exist only for a chosen modelled city.
  const noiseLayers = layer !== "noise" ? { contours: false } : chosen ? layers : { ...layers, contours: false, hotspots: false, sensitive: false, cases: false };
  const shownToggles = chosen ? toggles : toggles.filter(([k]) => k === "places" || k === "stations");
  const selectedPlace = detail?.kind === "place" ? detail.place : null;

  const list = layer === "air"
    ? <AirList grid={air} points={airPoints} onSelect={(i) => { setDetail({ kind: "air", index: i }); if (showMap) setFocus({ key: `air:${i}`, bbox: around(airPoints[i].lon, airPoints[i].lat) }); }} />
    : <PlaceList places={places} onSelect={selectPlace} />;

  const controls = (
    <section className={`panel controls${showMap && !optionsOpen ? " folded" : ""}`} aria-label={t("map.layers")}>
      <Segmented label={t("layer.label")} value={layer} onChange={switchLayer} options={[
        { value: "noise", label: t("layer.noise"), icon: "contour" }, { value: "air", label: t("layer.air"), icon: "globe" },
      ]} />
      {waking && wake.phase !== "idle" && <WakeNotice phase={wake.phase} onRetry={startWake} />}
      {/* While the server wakes, search shows "loading" rather than "places not available". */}
      <PlaceSearch places={waking && places?.kind !== "ok" ? null : places} onSelect={selectPlace} onLocate={goToSpot} />
      <Link className="sample-link" to={SAMPLE_REPORT} title={t("home.sampleWhere")}><Icon name="locate" />{t("home.sample")} →</Link>
      {tapNote && <p className="small notice" role="status" style={{ margin: 0 }}>{t("loc.tapOutside")}</p>}
      {layer === "noise" ? <>
        <div className="row-between">
          <h2 className="map-title">{!chosen ? t("map.indiaTitle") : mode === "hour" ? t("map.titleHour", { time: `${HOURS[hour]}:00` }) : t("map.title", { when: t(`common.${mode}`).toLowerCase() })}</h2>
          {cities.length > 1 && (
            <select aria-label={t("map.city")} value={chosen ? city.id : ""} onChange={(e) => { if (e.target.value) { setCity(e.target.value); setFocus(null); setDetail(null); } }} className="compact-select">
              {/* India-wide until a city is picked: no city is pre-selected (the contours exist only for the modelled cities). */}
              {!chosen && <option value="" disabled>{t("loc.pickCity")}</option>}
              {cities.map((c) => <option key={c.id} value={c.id}>{t(`report.city_${c.id}`, { defaultValue: c.name })}</option>)}
            </select>
          )}
        </div>
        {showMap && <button type="button" className="btn ghost mobile-only options-toggle" aria-expanded={optionsOpen} aria-controls="map-options" onClick={() => setOptionsOpen(!optionsOpen)}>
          <Icon name="clock" />{t("map.options")}</button>}
        <div className="map-options" id="map-options">
        {!chosen && <p className="small notice" role="status" style={{ margin: 0 }}>{t("map.pickCityHint")}</p>}
        {/* Day/night also colours the India-wide measured squares; hour-by-hour exists only in a city model. */}
        <Segmented label={t("map.time")} value={chosen ? mode : mode === "hour" ? "night" : mode} onChange={(m) => { setMode(m); setPlaying(false); }} options={[
          { value: "day", label: t("common.day"), icon: "sun" }, { value: "night", label: t("common.night"), icon: "moon" },
          ...(chosen ? [{ value: "hour" as const, label: t("common.byHour"), icon: "clock" as const }] : []),
        ]} />
        {chosen && <>
        {mode === "hour" && (
          <div className="slider-row">
            {!low.on && <button className="btn ghost" aria-label={playing ? t("common.pause") : t("common.play")} onClick={() => setPlaying(!playing)}>
              <Icon name={playing ? "pause" : "play"} />
            </button>}
            <input type="range" min={0} max={7} step={1} value={hour} aria-label={t("map.time")} aria-valuetext={`${HOURS[hour]}:00 to ${(Number(HOURS[hour]) + 3) % 24}:00`}
              onChange={(e) => { setHour(Number(e.target.value)); setPlaying(false); }} />
            <span className="clock" aria-hidden="true">{HOURS[hour]}:00</span>
          </div>
        )}
        {/* "Not built" (the surface answers 503: no model for this city yet) is not "too few measurements". */}
        {missing === "model"
          ? <p className="small notice" role="status" style={{ margin: 0 }}>{t("map.modelNotBuilt", { city: city.name })}</p>
          : missing && <p className="small muted" role="status" style={{ margin: 0 }}>{t("map.noBand")}</p>}
        </>}
        <fieldset className="layer-toggles">
          <legend className="eyebrow">{t("map.layers")}</legend>
          {shownToggles.map(([k, label]) => (
            <label key={k} className="check">
              <input type="checkbox" checked={layers[k]} onChange={(e) => setLayers({ ...layers, [k]: e.target.checked })} />{t(label)}
            </label>
          ))}
        </fieldset>
        {chosen && city.model && <p className="small muted row-wrap" style={{ margin: 0 }}>
          <span>{[t("map.tracks", { n: city.model.n_tracks }), city.model.date_range?.filter(Boolean).join(" → ")].filter(Boolean).join(" · ")}</span>
          <Badge kind="crowd" />
        </p>}
        </div>
      </> : <>
        <h2 className="map-title">{t("map.airTitle")}</h2>
        {!waking && <AirStatus grid={air} />}
      </>}
      <div className="row-wrap">
        <button className="btn secondary" aria-pressed={listOpen} onClick={() => setListOpen(!listOpen)}><Icon name="ledger" />{listOpen ? t("map.mapView") : t("map.listView")}</button>
        {showMap && <button className="btn ghost" onClick={() => setFocus({ key: `india:${Date.now()}`, bbox: INDIA_BBOX })}><Icon name="map" />{t("map.india")}</button>}
      </div>
    </section>
  );

  const legend = layer === "air" ? <AirLegend /> : (
    <aside className="panel legend" aria-label={t("map.legend")}>
      {/* Not upper-cased: "DB(A)" would misspell the unit. */}
      <span className="eyebrow keep-case">{t("map.legend")}</span>
      <div className="ramp">{ramp.map((c) => <span key={c} style={{ background: c }} />)}</div>
      <div className="ticks">{ISOPHONES.map((v) => <span key={v}>{v}</span>)}</div>
      {layers.places && placeItems.length > 0 && <>
        {/* Tiers are coverage levels: every India cell is a measured phone value, so never "modelled" here. */}
        <span className="eyebrow" style={{ marginTop: 8 }}>{t("place.legend")}</span>
        <ul className="tier-key">
          {(["modelled", "measured", "sparse"] as const).map((tier) => <li key={tier}><span className={`dot tier-${tier}`} aria-hidden="true" />{t(`place.tier_${tier}`)}</li>)}
        </ul>
        <details className="small"><summary>{t("place.ruleTitle")}</summary><TierRule /></details>
      </>}
      <div className="legend-notes">
        <p className="small muted" style={{ margin: "6px 0 0", maxWidth: 220 }}>{t("map.uncertainFade")}</p>
        <p className="small" style={{ margin: "4px 0 0" }}><span className="over">- - -</span> {t("map.hotspots")}</p>
      </div>
    </aside>
  );

  const detailPanel = detail === null ? null
    : detail.kind === "feature" ? <FeaturePanel f={detail.f} onClose={() => setDetail(null)} />
    : detail.kind === "spot" ? (spot ? <SpotDetail spot={spot} places={placeItems} onSelectPlace={selectPlace} onClose={() => { setDetail(null); setSpot(null); }} /> : null)
    : detail.kind === "place" ? <PlaceDetail place={detail.place} cells={cells} period={cellPeriod} mapless={!showMap} onClose={() => setDetail(null)} onLoadCells={() => loadCells(detail.place)}
        onOpenCity={(id) => { setCity(id); setFocus(null); setDetail(null); }} />
    : air?.kind === "ok" && airPoints[detail.index] ? <AirDetail grid={air.data} point={airPoints[detail.index]} onClose={() => setDetail(null)} /> : null;

  if (!showMap) {
    // Low-bandwidth: MapLibre and tiles are not downloaded until asked for; the list carries the same data.
    return (
      <div className="page mapless">
        {controls}
        {mapFailed ? <>
          <p className="small notice warn" role="note">{t("loc.mapFailed")}</p>
          <button className="btn secondary" onClick={() => { setMapFailed(false); setMapWanted(true); }}><Icon name="map" />{t("loc.retryMap")}</button>
        </> : <>
          <p className="small muted" role="note">{t("map.mapOff")}</p>
          <button className="btn" onClick={() => setMapWanted(true)}><Icon name="map" />{t("map.showMap")}</button>
        </>}
        {detailPanel}
        {list}
      </div>
    );
  }

  return (
    <div className="mapview">
      <NoiseMap city={city.id} bbox={homeBox} band={band} layers={noiseLayers} dark={dark}
        label={layer === "air" ? t("map.airRegion") : t("map.region")}
        places={layer === "noise" && layers.places ? placeItems : undefined}
        cells={layer === "noise" && cells.status === "ok" && selectedPlace ? cells.cells : undefined} cellPeriod={cellPeriod}
        air={layer === "air" ? airPoints : undefined} focus={focus} still={low.on}
        pins={pins} geolocate={false} onFail={() => setMapFailed(true)}
        onBandMissing={setMissing} onFeature={onFeature} onPick={onPick} />
      {/* One column down the left edge: the controls shrink and scroll so they never cover the legend. */}
      <div className="map-side">
        {controls}
        {legend}
      </div>
      {listOpen && <section className="panel listpanel" aria-label={layer === "air" ? t("air.listTitle") : t("place.list")}>
        <button className="btn ghost close" onClick={() => setListOpen(false)} aria-label={t("common.close")}><Icon name="close" /></button>
        {list}
      </section>}
      {detailPanel}
    </div>
  );
}

/** A small box around a point (about ±0.6°), for fitting the map to an air grid point. */
function around(lon: number, lat: number): [number, number, number, number] {
  return [lon - 0.6, lat - 0.6, lon + 0.6, lat + 0.6];
}

function FeaturePanel({ f, onClose }: { f: PickedFeature; onClose: () => void }) {
  const { t } = useTranslation();
  const p = f.props;
  const num = (k: string) => (typeof p[k] === "number" ? (p[k] as number) : p[k] ? Number(p[k]) : null);
  let body;
  if (f.layer === "hotspots") {
    const zone = String(p.zone);
    body = <>
      <span className="eyebrow">#{String(p.rank)} · {t(`zone.${zone}`)}</span>
      <h2>{String(p.label)}</h2>
      <p>{t("map.hotspotLine", { zone: t(`zone.${zone}`), limit: NIGHT_LIMIT[zone], level: num("laeq_night")?.toFixed(1) })}{" "}
        <strong className="over">+{num("exceed_night")?.toFixed(1)} dB</strong></p>
      <ul className="list">
        <li><span>{t("common.day")}</span><span><Db value={num("laeq_day")} /> / {DAY_LIMIT[zone]}</span></li>
        <li><span>{t("common.night")}</span><span><Db value={num("laeq_night")} /> / {NIGHT_LIMIT[zone]}</span></li>
        <li><span>{t("map.sensitive")}</span><span className="db">{String(p.sensitive_sites)}</span></li>
      </ul>
      <p className="small muted">{t("map.tracks", { n: num("n_tracks") })}</p>
      <Badge kind="crowd" />
    </>;
  } else if (f.layer === "stations") {
    const readings = typeof p.readings === "string" ? JSON.parse(p.readings) : (p.readings as Record<string, number>);
    const zone = String(p.zone);
    const night = readings?.["2020_night"];
    body = <>
      <span className="eyebrow">{String(p.city)} · {t(`zone.${zone}`)}</span>
      <h2>{String(p.name)}</h2>
      {night !== undefined && <p>{t("map.hotspotLine", { zone: t(`zone.${zone}`), limit: NIGHT_LIMIT[zone], level: night })}</p>}
      <ul className="list">
        {Object.entries(readings ?? {}).filter(([k]) => k.startsWith("20")).sort().reverse().slice(0, 6).map(([k, v]) => (
          <li key={k}><span className="mono">{k.replace("_", " ")}</span><span className={Number(v) > (k.endsWith("night") ? NIGHT_LIMIT[zone] : DAY_LIMIT[zone]) ? "db over" : "db"}>{Number(v).toFixed(1)} dB</span></li>
        ))}
      </ul>
      <p className="small muted">{t("map.stationNote")}</p>
      <Badge kind="official" />
    </>;
  } else if (f.layer === "sensitive") {
    body = <>
      <span className="eyebrow">{String(p.kind)} · {t("zone.silence")}</span>
      <h2>{String(p.name ?? "Unnamed")}</h2>
      <p>{t("map.hotspotLine", { zone: t("zone.silence"), limit: 40, level: num("laeq_night")?.toFixed(1) ?? "—" })}</p>
      {p.hotspot_rank ? <p className="small">{t("map.hotspots")}: #{String(p.hotspot_rank)} {String(p.hotspot_label)}</p> : null}
      <Badge kind="violation" /> <Badge kind="crowd" />
    </>;
  } else {
    body = <>
      <span className="eyebrow">{String(p.ref)}</span>
      <h2>{t(`cat.${String(p.category)}`)}</h2>
      <p><span className="db">{String(p.complaint_count)}</span> · {t(`status.${String(p.status)}`)}</p>
    </>;
  }
  return (
    <aside className="panel detail" aria-live="polite">
      <button className="btn ghost" onClick={onClose} aria-label={t("common.close")} style={{ float: "right" }}><Icon name="close" /></button>
      {body}
      {f.layer === "hotspots" && <p style={{ marginTop: 12 }}><Link to="/report">{t("map.openReport")} →</Link></p>}
    </aside>
  );
}
