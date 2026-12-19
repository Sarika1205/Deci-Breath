import type { FeatureCollection } from "geojson";
import { useContext, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router-dom";
import { Icon } from "../components/Icon";
import { Badge, Empty, ErrorState, Segmented, Skeleton } from "../components/ui";
import { api } from "../lib/api";
import { ThemeCtx, useCity } from "../lib/city";
import { NoiseMap } from "../map/NoiseMap";

interface RouteOut {
  geometry: { type: "LineString"; coordinates: number[][] }; distance_m: number; duration_s: number;
  exposure_leq_db: number | null; loud_share: number | null; coverage: number; extra_minutes: number; quieter_by_db: number | null; tags: string[];
}
type Pt = [number, number];
const parse = (s: string | null): Pt | null => (s ? (s.split(",").map(Number) as Pt) : null);

export default function RoutesPage() {
  const { t } = useTranslation();
  const dark = useContext(ThemeCtx);
  const { city } = useCity();
  const [params] = useSearchParams();
  const [a, setA] = useState<Pt | null>(parse(params.get("from")));
  const [b, setB] = useState<Pt | null>(parse(params.get("to")));
  const [when, setWhen] = useState<"day" | "night">("day");
  const [routes, setRoutes] = useState<RouteOut[] | null>(null);
  const [sel, setSel] = useState(0);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const find = async () => {
    if (!a || !b) return;
    setBusy(true); setErr(null);
    try {
      const r = await api<{ routes: RouteOut[] }>(`/routes/quiet?origin=${a.join(",")}&destination=${b.join(",")}&when=${when}`);
      setRoutes(r.routes); setSel(0);
    } catch (e) { setErr((e as Error).message); setRoutes(null); } finally { setBusy(false); }
  };
  const fc = useMemo<FeatureCollection | null>(() => routes && {
    type: "FeatureCollection",
    features: routes.map((r, i) => ({ type: "Feature", properties: { primary: i === sel }, geometry: r.geometry })),
  }, [routes, sel]);
  const pins = [a && { lon: a[0], lat: a[1], label: "A" }, b && { lon: b[0], lat: b[1], label: "B" }].filter(Boolean) as { lon: number; lat: number; label: string }[];

  return (
    <div className="mapview">
      <NoiseMap city={city.id} bbox={city.bbox} band={when} dark={dark} pins={pins} routes={fc} label="Route map"
        onPick={(lon, lat) => {
          // Fill whichever end is missing (a report link pre-fills only "to"); a third tap starts over.
          if (!a) setA([lon, lat]);
          else if (!b) setB([lon, lat]);
          else { setA([lon, lat]); setB(null); }
          setRoutes(null);
        }} />
      <section className="panel controls" aria-label={t("routes.title")}>
        <h2 style={{ fontSize: "1.2rem", margin: 0 }}>{t("routes.title")}</h2>
        <p className="small" style={{ margin: 0 }}>{t("routes.from")}: <span className="mono">{a ? `${a[1].toFixed(4)}, ${a[0].toFixed(4)}` : "—"}</span><br />
          {t("routes.to")}: <span className="mono">{b ? `${b[1].toFixed(4)}, ${b[0].toFixed(4)}` : "—"}</span></p>
        {(!a || !b) && <p className="small muted" style={{ margin: 0 }}>{t("routes.pick", { which: !a ? t("routes.from") : t("routes.to") })}</p>}
        <Segmented label={t("map.time")} value={when} onChange={setWhen} options={[{ value: "day", label: t("common.day"), icon: "sun" }, { value: "night", label: t("common.night"), icon: "moon" }]} />
        <button className="btn" disabled={!a || !b || busy} onClick={find}><Icon name="route" />{t("routes.find")}</button>
        {busy && <Skeleton lines={3} />}
        {err && <ErrorState message={err} onRetry={find} />}
        {routes && routes.length === 0 && <Empty title={t("routes.none")} />}
        {routes && routes.length > 0 && (
          <ol className="list" role="listbox" aria-label="Routes">
            {routes.map((r, i) => (
              <li key={i} role="option" aria-selected={i === sel} tabIndex={0} onClick={() => setSel(i)} onKeyDown={(e) => e.key === "Enter" && setSel(i)}
                style={{ cursor: "pointer", flexDirection: "column", alignItems: "stretch", background: i === sel ? "var(--paper-2)" : undefined, padding: 8 }}>
                <span style={{ display: "flex", justifyContent: "space-between" }}>
                  <strong>{r.tags.map((x) => t(`routes.${x}`)).join(" · ") || `#${i + 1}`}</strong>
                  <span className="mono">{Math.round(r.duration_s / 60)} min · {(r.distance_m / 1000).toFixed(1)} km</span>
                </span>
                <span className="small">{t("routes.exposure")}: <span className="db">{r.exposure_leq_db?.toFixed(1) ?? "—"} dB</span>
                  {r.quieter_by_db ? <> · {t("routes.quieterBy", { n: r.quieter_by_db })}</> : null}
                  {r.extra_minutes > 0 ? <> · {t("routes.extra", { n: r.extra_minutes })}</> : null}</span>
                <span className="small muted">{t("routes.coverage", { p: Math.round(r.coverage * 100) })}</span>
              </li>
            ))}
          </ol>
        )}
        <span><Badge kind="crowd" /></span>
      </section>
    </div>
  );
}
