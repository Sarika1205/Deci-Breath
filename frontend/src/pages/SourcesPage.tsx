import { useTranslation } from "react-i18next";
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
      <h1>Where the numbers come from</h1>
      <p>Every layer on the map carries a badge. <Badge kind="official" /> comes from government monitoring stations. <Badge kind="crowd" /> comes from phone recordings, uncalibrated and treated as ±5 dB. <Badge kind="simulated" /> is model output or demo data and is never shown as measured.</p>
      <h2>Legal limits</h2>
      {l.loading ? <Skeleton /> : l.error ? <ErrorState message={l.error} onRetry={l.reload} /> : l.data && (
        <table className="data"><thead><tr><th>Zone</th><th>{t("common.day")} {l.data.day_hours}</th><th>{t("common.night")} {l.data.night_hours}</th></tr></thead>
          <tbody>{Object.entries(l.data.limits).map(([z, v]) => <tr key={z}><td>{t(`zone.${z}`)}</td><td className="db">{v.day} dB(A)</td><td className="db">{v.night} dB(A)</td></tr>)}</tbody>
          <caption className="small muted" style={{ captionSide: "bottom", textAlign: "left" }}>{l.data.source ?? "Noise Pollution (Regulation and Control) Rules, 2000, Schedule"}</caption></table>)}
      <h2>Datasets</h2>
      {s.loading ? <Skeleton lines={6} /> : s.error ? <ErrorState message={s.error} onRetry={s.reload} /> : (
        <ul className="list">{s.data?.map((x) => <li key={x.id} style={{ flexDirection: "column", alignItems: "stretch" }}>
          <span style={{ display: "flex", justifyContent: "space-between", gap: 8 }}><strong>{x.url ? <a href={x.url} rel="noreferrer" target="_blank">{x.name}</a> : x.name}</strong><Badge kind={x.provenance} /></span>
          {x.description && <span className="small">{x.description}</span>}
          <span className="small muted mono">{[x.provider, x.licence, x.status, x.records != null && `${x.records} records`].filter(Boolean).join(" · ")}</span></li>)}</ul>)}
    </div>
  );
}
