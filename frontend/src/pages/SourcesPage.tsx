import { useTranslation } from "react-i18next";
import { DISCLAIMER, NAME, NOISE_LAYER, TAGLINE_EN, TAGLINE_HI } from "../brand";
import { Icon } from "../components/Icon";
import { Freshness } from "../components/IndiaPanels";
import { Badge, ErrorState, Skeleton } from "../components/ui";
import { NAQI_CATEGORIES, NAQI_COLORS, normaliseCategory } from "../lib/naqi";
import { formatWhen, splitSources, STATUS_KEYS, WARN_STATUSES, type Legal, type NaaqsRow, type Source } from "../lib/sources";
import { useFetch } from "../lib/useFetch";

/** Plain-language "what we use it for", translated, for the datasets we know. Others show only the server's notes. */
const USE: Record<string, string> = {
  "cams-openmeteo-air": "cams", "cpcb-aqi-realtime": "cpcbAir", "noisecapture-india": "noisecapture", "cpcb-nanmn-2019-2020": "nanmn",
  "cpcb-nanmn-2015": "nanmnTrend", "cpcb-nanmn-2011-2014": "nanmnTrend", "maunam-contributions": "contributions", "osm-overpass": "osm",
  "naqi-2014": "naqi", "naaqs-2009": "naaqs", "noise-rules-2000": "noiseRules", nominatim: "nominatim", "osrm-foot": "osrm",
  openfreemap: "openfreemap", "geoboundaries-india": "geoboundaries",
};
const BADGE: Record<string, "official" | "crowd" | "simulated" | "modelled"> = { official: "official", crowd: "crowd", simulated: "simulated", modelled: "modelled" };
const DELHI = "lat=28.61&lon=77.21";
/** Public, read-only endpoints anyone can open to check a number: [i18n key, URL, download file name]. */
const VERIFY: [string, string, string][] = [
  ["airAt", `/api/v1/air/at?${DELHI}`, "anila-air-new-delhi.json"],
  ["airGrid", "/api/v1/air/grid", "anila-air-india-grid.json"],
  ["airStations", "/api/v1/air/stations", "anila-air-cpcb-stations.json"],
  ["places", "/api/v1/places?limit=500", "anila-noise-places.json"],
  ["placeAt", `/api/v1/places/at?${DELHI}`, "anila-noise-new-delhi.json"],
  ["noiseStations", "/api/v1/stations", "anila-noise-cpcb-stations.json"],
  ["sources", "/api/v1/sources", "anila-sources.json"],
  ["legal", "/api/v1/legal", "anila-limits.json"],
];
const SUB: Record<string, string> = { pm25: "PM2.5", pm10: "PM10", no2: "NO₂", so2: "SO₂", o3: "O₃", co: "CO", nh3: "NH₃" };
const AQI_RANGES = ["0–50", "51–100", "101–200", "201–300", "301–400", "401–500"];
const SECTIONS: [string, string][] = [["data-air-now", "data.liveTitle"], ["data-datasets", "sources.datasets"], ["data-verify", "data.verifyTitle"], ["data-naqi", "data.naqiTitle"], ["data-limits", "data.limitsTitle"]];

export default function SourcesPage() {
  const { t } = useTranslation();
  const s = useFetch<Source[]>("/sources");
  const l = useFetch<Legal>("/legal");
  const { groups, notUsed } = splitSources(s.data);
  const rows = Array.isArray(s.data) ? s.data : [];
  const cams = rows.find((x) => x.id === "cams-openmeteo-air");
  const cpcb = rows.find((x) => x.id === "cpcb-aqi-realtime");
  return (
    <div className="page" style={{ maxWidth: 900 }}>
      <section aria-labelledby="about-h" className="card" style={{ marginBottom: 24 }}>
        <h2 id="about-h">{t("about.title", { name: NAME })}</h2>
        <p><strong>{TAGLINE_EN}</strong><br /><span lang="hi">{TAGLINE_HI}</span></p>
        <p>{t("about.noiseLayer", { name: NAME, noise: NOISE_LAYER })}</p>
        <p>{t("about.airLayer")}</p>
        <p className="small" role="note"><strong>{DISCLAIMER}</strong></p>
      </section>
      <h1>{t("sources.title")}</h1>
      <p>{t("sources.lead")}</p>
      <p className="row-wrap"><Badge kind="official" /> <Badge kind="crowd" /> <Badge kind="modelled" /> <Badge kind="simulated" /></p>
      <nav aria-label={t("data.jump")} className="small">
        <span className="eyebrow">{t("data.jump")}</span>
        <ul className="row-wrap" style={{ listStyle: "none", padding: 0, margin: 0 }}>
          {SECTIONS.map(([id, k]) => <li key={id}><a href={`#${id}`}>{t(k)}</a></li>)}
        </ul>
      </nav>

      <section aria-labelledby="data-air-now" className="card" style={{ margin: "24px 0" }}>
        <h2 id="data-air-now">{t("data.liveTitle")}</h2>
        {s.loading ? <Skeleton lines={3} /> : s.error ? <ErrorState message={t("data.loadFailed")} onRetry={s.reload} /> : <>
          <LiveRow label={t("data.liveModel")} src={cams} />
          <LiveRow label={t("data.liveStations")} src={cpcb} />
          <p className="small muted" style={{ margin: 0 }}>{t("data.liveNote")}</p>
        </>}
      </section>

      <h2 id="data-datasets">{t("sources.datasets")}</h2>
      {s.loading ? <Skeleton lines={6} /> : s.error ? <ErrorState message={t("data.loadFailed")} onRetry={s.reload} /> : <>
        {groups.map(([g, items]) => <section key={g} aria-labelledby={`data-group-${g}`}>
          <h3 id={`data-group-${g}`}>{t(`data.kind.${g}`)}</h3>
          <ul className="list">{items.map((x) => <SourceItem key={x.id} x={x} />)}</ul>
        </section>)}
        {notUsed.length > 0 && <details style={{ marginTop: 16 }}>
          <summary>{t("data.notUsed", { n: notUsed.length })}</summary>
          <p className="small">{t("data.notUsedLead")}</p>
          <ul className="list">{notUsed.map((x) => <SourceItem key={x.id} x={x} />)}</ul>
        </details>}
      </>}

      <section aria-labelledby="data-verify" style={{ marginTop: 32 }}>
        <h2 id="data-verify">{t("data.verifyTitle")}</h2>
        <p>{t("data.verifyLead")}</p>
        <ul className="list" aria-label={t("data.verifyTitle")}>
          {VERIFY.map(([k, href, file]) => <li key={k}>
            <span><span>{t(`data.verify.${k}`)}</span><br /><code className="small mono">{href}</code></span>
            <span className="row-wrap" style={{ flex: "none" }}>
              <a href={href} target="_blank" rel="noreferrer" aria-label={`${t("data.open")}: ${t(`data.verify.${k}`)}`}>{t("data.open")}</a>
              <a href={href} download={file} aria-label={`${t("data.download")}: ${t(`data.verify.${k}`)}`}><Icon name="download" width={16} height={16} aria-hidden="true" /> {t("data.download")}</a>
            </span>
          </li>)}
          <li><span>{t("data.verify.docs")}<br /><code className="small mono">/api/docs</code></span><a href="/api/docs" target="_blank" rel="noreferrer" style={{ flex: "none" }}>{t("data.open")}</a></li>
        </ul>
        <p className="small">{t("data.verifyCompare")} <a href="https://airquality.cpcb.gov.in/AQI_India/" target="_blank" rel="noreferrer">{t("data.cpcbPortal")}</a></p>
      </section>

      <section aria-labelledby="data-naqi" style={{ marginTop: 32 }}>
        <h2 id="data-naqi">{t("data.naqiTitle")}</h2>
        <p>{t("data.naqiLead")}</p>
        <NaqiTable legal={l.data} />
        {l.data?.air && <p className="small muted"><a href={l.data.air.naqi.url} target="_blank" rel="noreferrer">{l.data.air.naqi.instrument}</a></p>}
      </section>

      <section aria-labelledby="data-limits" style={{ marginTop: 32 }}>
        <h2 id="data-limits">{t("data.limitsTitle")}</h2>
        {l.loading ? <Skeleton /> : l.error ? <ErrorState message={t("data.loadFailed")} onRetry={l.reload} /> : l.data && <>
          <h3>{t("data.noiseLimits")}</h3>
          <div className="table-wrap">
            <table className="data"><thead><tr><th scope="col">{t("sources.zoneCol")}</th><th scope="col">{t("common.day")} {l.data.day ?? "06:00–22:00"}</th><th scope="col">{t("common.night")} {l.data.night ?? "22:00–06:00"}</th></tr></thead>
              <tbody>{Object.entries(l.data.limits ?? {}).map(([z, v]) => <tr key={z}><td>{t(`zone.${z}`)}</td><td className="db">{v.day} dB(A)</td><td className="db">{v.night} dB(A)</td></tr>)}</tbody>
              <caption className="small muted" style={{ captionSide: "bottom", textAlign: "left" }}>{l.data.instrument ?? "Noise Pollution (Regulation and Control) Rules, 2000 — Schedule"} · {l.data.unit ?? "Leq dB(A)"}</caption></table>
          </div>
          <p className="small">{t("data.silenceZone")}</p>
          <p className="small notice">{t("data.noiseWhere")}</p>
          <h3>{t("data.airLimits")}</h3>
          {l.data.air ? <AirLimits rows={l.data.air.naaqs.limits} instrument={l.data.air.naaqs.instrument} url={l.data.air.naaqs.url} />
            : <p className="small notice" role="status">{t("data.airTablesMissing")}</p>}
        </>}
      </section>
    </div>
  );
}

function StatusChip({ status }: { status: string }) {
  const { t } = useTranslation();
  const known = (STATUS_KEYS as readonly string[]).includes(status);
  return <span className={`badge ${WARN_STATUSES.has(status) ? "violation" : "official"}`} data-status={status}>{known ? t(`data.status.${status}`) : status}</span>;
}

function LiveRow({ label, src }: { label: string; src?: Source }) {
  const { t, i18n } = useTranslation();
  if (!src) return <p className="small"><strong>{label}</strong>: {t("data.liveMissing")}</p>;
  const live = src.live ?? {};
  const fetched = live.generated_at ?? src.retrieved_at;
  const when = formatWhen(fetched, i18n.language);
  const hour = formatWhen(live.latest_hour, i18n.language);
  return (
    <div style={{ marginBottom: 12 }} data-live={src.id}>
      <p style={{ margin: "0 0 4px" }}><strong>{label}</strong> <StatusChip status={src.status} /></p>
      <ul className="small" style={{ margin: 0, paddingLeft: 18 }}>
        {when && <li>{t("data.liveSnapshot", { when })} · <Freshness iso={fetched} /></li>}
        {hour && <li>{t("data.liveHour", { hour })}</li>}
        {typeof live.points_total === "number" && typeof live.points_with_data === "number" && <li>{t("data.livePoints", { n: live.points_with_data, total: live.points_total })}</li>}
        {src.status === "not-configured" && <li>{t("data.cpcbOff")}</li>}
        {src.status === "warming-up" && <li>{t("air.warming")}</li>}
        {src.status === "stale" && <li>{t("air.stale")}</li>}
        {src.status === "degraded" && <li>{t("air.degraded")}</li>}
        {src.status === "error" && <li>{t("data.liveError")}</li>}
      </ul>
    </div>
  );
}

function SourceItem({ x }: { x: Source }) {
  const { t, i18n } = useTranslation();
  const use = USE[x.id];
  const when = formatWhen(x.retrieved_at, i18n.language);
  const badge = BADGE[x.provenance];
  return (
    <li style={{ flexDirection: "column", alignItems: "stretch" }} data-source={x.id}>
      <span style={{ display: "flex", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
        <strong>{x.url ? <a href={x.url} rel="noreferrer" target="_blank">{x.name}</a> : x.name}</strong>
        <span className="row-wrap">{badge && <Badge kind={badge} />}<StatusChip status={x.status} /></span>
      </span>
      {use && <span>{t(`data.use.${use}`)}</span>}
      {x.notes && <span className="small muted" lang="en">{x.notes}</span>}
      <dl className="small source-meta">
        {x.publisher && <><dt>{t("data.publisher")}</dt><dd lang="en">{x.publisher}</dd></>}
        <dt>{t("data.licence")}</dt><dd>{x.licence_url ? <a href={x.licence_url} target="_blank" rel="noreferrer">{x.licence}</a> : x.licence}</dd>
        {x.coverage && <><dt>{t("data.coverage")}</dt><dd lang="en">{x.coverage}</dd></>}
        {x.updates && <><dt>{t("data.updates")}</dt><dd lang="en">{x.updates}</dd></>}
        {when && <><dt>{t("data.fetched")}</dt><dd>{when}</dd></>}
        {typeof x.record_count === "number" && <><dt>{t("data.size")}</dt><dd className="db">{t("sources.records", { n: x.record_count })}</dd></>}
      </dl>
    </li>
  );
}

/** CPCB categories. Colours and AQI ranges are also in lib/naqi.ts, so the table renders even if /legal is old or slow. */
function NaqiTable({ legal }: { legal: Legal | null }) {
  const { t } = useTranslation();
  const bp = legal?.air?.naqi.breakpoints;
  const bands = legal?.air?.naqi.categories;
  return (
    <div className="table-wrap">
      <table className="data" aria-label={t("data.naqiTitle")}>
        <thead><tr>
          <th scope="col">{t("data.naqiCat")}</th><th scope="col">{t("data.naqiRange")}</th>
          <th scope="col">{t("data.naqiPm25")}</th><th scope="col">{t("data.naqiPm10")}</th><th scope="col">{t("data.naqiHealth")}</th>
        </tr></thead>
        <tbody>{NAQI_CATEGORIES.map((c, i) => {
          const band = bands?.find((b) => normaliseCategory(b.key) === c);
          return <tr key={c}>
            <td><span className="swatch-label"><span className="swatch" style={{ background: NAQI_COLORS[c] }} aria-hidden="true" />{t(`naqi.${c}`)}</span></td>
            <td className="db">{band ? `${band.lower}–${band.upper}` : AQI_RANGES[i]}</td>
            <td className="db">{bp?.pm25?.ranges?.[i] ?? "—"}</td>
            <td className="db">{bp?.pm10?.ranges?.[i] ?? "—"}</td>
            <td className="small">{t(`data.health.${c}`)}</td>
          </tr>;
        })}</tbody>
        <caption className="small muted" style={{ captionSide: "bottom", textAlign: "left" }}>{t("data.naqiCaption")}</caption>
      </table>
    </div>
  );
}

function AirLimits({ rows, instrument, url }: { rows: NaaqsRow[]; instrument: string; url: string }) {
  const { t } = useTranslation();
  const cell = (v: number | null | undefined) => (v === null || v === undefined ? "—" : String(v));
  const sensitive = rows.filter((r) => r.annual_sensitive_area !== null && r.annual_sensitive_area !== undefined)
    .map((r) => `${SUB[r.pollutant] ?? r.label} ${r.annual_sensitive_area} ${r.unit}`);
  return <>
    <p className="small">{t("data.airLimitsLead")}</p>
    <div className="table-wrap">
      <table className="data" aria-label={t("data.airLimits")}>
        <thead><tr><th scope="col">{t("data.colPollutant")}</th><th scope="col">{t("data.colAnnual")}</th><th scope="col">{t("data.col24")}</th><th scope="col">{t("data.col8")}</th><th scope="col">{t("data.col1")}</th><th scope="col">{t("data.colUnit")}</th></tr></thead>
        <tbody>{rows.map((r) => <tr key={r.pollutant}>
          <td>{SUB[r.pollutant] ?? r.label}{r.modelled_here ? " *" : ""}</td>
          <td className="db">{cell(r.annual)}</td><td className="db">{cell(r.day24)}</td><td className="db">{cell(r.hour8)}</td><td className="db">{cell(r.hour1)}</td><td className="small">{r.unit}</td>
        </tr>)}</tbody>
        <caption className="small muted" style={{ captionSide: "bottom", textAlign: "left" }}>
          * {t("data.modelledHere")}{sensitive.length > 0 && <> · {t("data.sensitive", { list: sensitive.join(", ") })}</>} · <a href={url} target="_blank" rel="noreferrer">{instrument}</a>
        </caption>
      </table>
    </div>
  </>;
}
