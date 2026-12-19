import { useContext, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate } from "react-router-dom";
import { Icon } from "../components/Icon";
import { Badge, Db, Segmented } from "../components/ui";
import { ThemeCtx, useCity } from "../lib/city";
import { ISOPHONES } from "../lib/contours";
import { NoiseMap, type LayerKey, type PickedFeature } from "../map/NoiseMap";
import { ISO_COLORS, ISO_COLORS_DARK } from "../map/style";

const HOURS = ["00", "03", "06", "09", "12", "15", "18", "21"];
type Mode = "day" | "night" | "hour";
const NIGHT_LIMIT: Record<string, number> = { residential: 45, commercial: 55, industrial: 70, silence: 40 };
const DAY_LIMIT: Record<string, number> = { residential: 55, commercial: 65, industrial: 75, silence: 50 };

export default function MapPage() {
  const { t } = useTranslation();
  const dark = useContext(ThemeCtx);
  const { city, cities, setCity } = useCity();
  const nav = useNavigate();
  const [mode, setMode] = useState<Mode>("night");
  const [hour, setHour] = useState(7); // 21:00
  const [playing, setPlaying] = useState(false);
  const [missing, setMissing] = useState(false);
  const [layers, setLayers] = useState<Record<LayerKey, boolean>>({ contours: true, hotspots: true, stations: true, sensitive: false, cases: false });
  const [picked, setPicked] = useState<PickedFeature | null>(null);
  const band = mode === "hour" ? HOURS[hour] : mode;

  useEffect(() => {
    if (!playing) return;
    const id = setInterval(() => setHour((h) => (h + 1) % 8), 1400);
    return () => clearInterval(id);
  }, [playing]);

  const ramp = dark ? ISO_COLORS_DARK : ISO_COLORS;
  const toggles: [LayerKey, string][] = [["hotspots", "map.hotspots"], ["stations", "map.stations"], ["sensitive", "map.sensitive"], ["cases", "map.cases"]];

  return (
    <div className="mapview">
      <NoiseMap city={city.id} bbox={city.bbox} band={band} layers={layers} dark={dark} label={t("map.region")}
        onBandMissing={setMissing} onFeature={setPicked}
        onPick={(lon, lat) => nav(`/report?lat=${lat.toFixed(5)}&lon=${lon.toFixed(5)}`)} />

      <section className="panel controls" aria-label={t("map.time")}>
        <div style={{ display: "flex", justifyContent: "space-between", gap: 8, alignItems: "center" }}>
          <h2 style={{ fontSize: "1.2rem", margin: 0 }}>{t("map.title", { when: mode === "hour" ? `${HOURS[hour]}:00` : t(`common.${mode}`).toLowerCase() })}</h2>
          {cities.length > 1 && (
            <select aria-label={t("map.city")} value={city.id} onChange={(e) => setCity(e.target.value)} style={{ width: "auto", minHeight: 36, padding: "4px 8px" }}>
              {cities.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
          )}
        </div>
        <Segmented label={t("map.time")} value={mode} onChange={(m) => { setMode(m); setPlaying(false); }} options={[
          { value: "day", label: t("common.day"), icon: "sun" }, { value: "night", label: t("common.night"), icon: "moon" }, { value: "hour", label: t("common.byHour"), icon: "clock" },
        ]} />
        {mode === "hour" && (
          <div className="slider-row">
            <button className="btn ghost" aria-label={playing ? "Pause" : "Play through the day"} onClick={() => setPlaying(!playing)}>
              <Icon name={playing ? "pause" : "play"} />
            </button>
            <input type="range" min={0} max={7} step={1} value={hour} aria-label={t("map.time")} aria-valuetext={`${HOURS[hour]}:00 to ${(Number(HOURS[hour]) + 3) % 24}:00`}
              onChange={(e) => { setHour(Number(e.target.value)); setPlaying(false); }} />
            <span className="clock" aria-hidden="true">{HOURS[hour]}:00</span>
          </div>
        )}
        {missing && <p className="small muted" role="status" style={{ margin: 0 }}>{t("map.noBand")}</p>}
        <fieldset style={{ border: 0, padding: 0, margin: 0, display: "grid", gap: 6 }}>
          <legend className="eyebrow">{t("map.layers")}</legend>
          {toggles.map(([k, label]) => (
            <label key={k} style={{ display: "flex", gap: 8, alignItems: "center", fontSize: "0.9rem" }}>
              <input type="checkbox" checked={layers[k]} onChange={(e) => setLayers({ ...layers, [k]: e.target.checked })} />{t(label)}
            </label>
          ))}
        </fieldset>
        {city.model && <p className="small muted" style={{ margin: 0 }}>
          {t("map.tracks", { n: city.model.n_tracks })} · {city.model.date_range?.join(" → ")} · <Badge kind="crowd" />
        </p>}
      </section>

      <aside className="panel legend" aria-label={t("map.legend")}>
        <span className="eyebrow">{t("map.legend")}</span>
        <div className="ramp">{ramp.map((c) => <span key={c} style={{ background: c }} />)}</div>
        <div className="ticks">{ISOPHONES.map((v) => <span key={v}>{v}</span>)}</div>
        <div className="legend-notes">
          <p className="small muted" style={{ margin: "6px 0 0", maxWidth: 220 }}>{t("map.uncertainFade")}</p>
          <p className="small" style={{ margin: "4px 0 0" }}><span className="over">- - -</span> {t("map.hotspots")}</p>
        </div>
      </aside>

      {picked && <FeaturePanel f={picked} onClose={() => setPicked(null)} />}
    </div>
  );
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
