import { useTranslation } from "react-i18next";
import { DISCLAIMER, NAME, NOISE_LAYER, TAGLINE_EN, TAGLINE_HI } from "../brand";
import { Badge, ErrorState, Skeleton } from "../components/ui";
import { useFetch } from "../lib/useFetch";

interface Source { id: string; name: string; provider?: string; licence: string; url?: string; provenance: "official" | "crowd" | "simulated"; status?: string; description?: string; records?: number; updated_at?: string | null }
interface Legal { limits: Record<string, { day: number; night: number }>; source?: string; day_hours?: string; night_hours?: string }

export default function SourcesPage() {
  const { t } = useTranslation();
  const s = useFetch<Source[]>("/sources");
  const l = useFetch<Legal>("/legal");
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
      <p><Badge kind="official" /> <Badge kind="crowd" /> <Badge kind="simulated" /></p>
      <h2>{t("sources.limits")}</h2>
      {l.loading ? <Skeleton /> : l.error ? <ErrorState message={l.error} onRetry={l.reload} /> : l.data && (
        <table className="data"><thead><tr><th>{t("sources.zoneCol")}</th><th>{t("common.day")} {l.data.day_hours}</th><th>{t("common.night")} {l.data.night_hours}</th></tr></thead>
          <tbody>{Object.entries(l.data.limits).map(([z, v]) => <tr key={z}><td>{t(`zone.${z}`)}</td><td className="db">{v.day} dB(A)</td><td className="db">{v.night} dB(A)</td></tr>)}</tbody>
          <caption className="small muted" style={{ captionSide: "bottom", textAlign: "left" }}>{l.data.source ?? "Noise Pollution (Regulation and Control) Rules, 2000, Schedule"}</caption></table>)}
      <h2>{t("sources.datasets")}</h2>
      {s.loading ? <Skeleton lines={6} /> : s.error ? <ErrorState message={s.error} onRetry={s.reload} /> : (
        <ul className="list">{s.data?.map((x) => <li key={x.id} style={{ flexDirection: "column", alignItems: "stretch" }}>
          <span style={{ display: "flex", justifyContent: "space-between", gap: 8 }}><strong>{x.url ? <a href={x.url} rel="noreferrer" target="_blank">{x.name}</a> : x.name}</strong><Badge kind={x.provenance} /></span>
          {x.description && <span className="small">{x.description}</span>}
          <span className="small muted mono">{[x.provider, x.licence, x.status, x.records != null && t("sources.records", { n: x.records })].filter(Boolean).join(" · ")}</span></li>)}</ul>)}
    </div>
  );
}
