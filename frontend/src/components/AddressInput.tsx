/** "Where?" input used across the app: type an address/landmark anywhere in India, or use my
 * location. Keyboard and screen-reader friendly; the map stays optional. */
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { LocateFailed, locateMe, searchAddress, shortLabel, type GeoPlace } from "../lib/geo";
import { Icon } from "./Icon";

interface Props {
  label: string;
  value: GeoPlace | null;
  onChange: (p: GeoPlace | null) => void;
  /** Show the "use my location" button (default true). */
  allowMyLocation?: boolean;
  /** Restrict results to a modelled city id (optional; default all India). */
  city?: string;
  autoFocus?: boolean;
}

export function AddressInput({ label, value, onChange, allowMyLocation = true, city, autoFocus }: Props) {
  const { t } = useTranslation();
  const id = useId();
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<GeoPlace[] | null>(null);
  const [busy, setBusy] = useState<"search" | "locate" | null>(null);
  const [msg, setMsg] = useState<string | null>(null);

  const search = async (e?: React.FormEvent) => {
    e?.preventDefault();
    const text = q.trim();
    if (text.length < 3) { setMsg(t("addr.tooShort")); return; }
    setBusy("search"); setMsg(null); setHits(null);
    try {
      const r = await searchAddress(text, city);
      setHits(r);
      if (r.length === 0) setMsg(t("addr.noResults"));
    } catch {
      // The server's message is English only; show our own, translated one.
      setMsg(t("addr.searchFailed"));
    } finally { setBusy(null); }
  };

  const choose = (p: GeoPlace) => {
    onChange({ ...p, label: shortLabel(p.label) || p.label });
    setHits(null); setQ(""); setMsg(null);
  };

  const mine = async () => {
    setBusy("locate"); setMsg(null); setHits(null);
    try { onChange(await locateMe()); }
    catch (err) { setMsg(t(`addr.${err instanceof LocateFailed ? err.reason : "unavailable"}`)); }
    finally { setBusy(null); }
  };

  return (
    <div className="addr" role="group" aria-labelledby={`${id}-l`}>
      <span id={`${id}-l`} className="small" style={{ fontWeight: 600 }}>{label}</span>
      {value ? (
        <p className="addr-chosen" style={{ display: "flex", gap: 8, alignItems: "center", margin: "4px 0" }}>
          <Icon name="pin" /><span style={{ flex: 1 }}>{value.label}
            {value.accuracy_m ? <span className="small muted"> · {t("addr.accuracy", { n: value.accuracy_m })}</span> : null}</span>
          <button type="button" className="btn ghost" onClick={() => onChange(null)} aria-label={t("addr.change", { what: label })}>{t("addr.change", { what: "" }).trim()}</button>
        </p>
      ) : (
        <form role="search" onSubmit={search} style={{ display: "flex", gap: 6, flexWrap: "wrap", margin: "4px 0" }}>
          <label htmlFor={`${id}-q`} className="sr-only">{label}</label>
          <input id={`${id}-q`} type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("addr.placeholder")}
            autoComplete="street-address" enterKeyHint="search" autoFocus={autoFocus} style={{ flex: "1 1 12rem", minWidth: 0 }} />
          <button className="btn" disabled={busy !== null} aria-label={t("common.search")}><Icon name="search" /></button>
          {allowMyLocation && (
            <button type="button" className="btn ghost" onClick={mine} disabled={busy !== null}>
              <Icon name="locate" />{busy === "locate" ? t("addr.locating") : t("addr.useMine")}
            </button>
          )}
        </form>
      )}
      {busy === "search" && <p className="small muted" role="status" style={{ margin: 0 }}>{t("common.loading")}</p>}
      {msg && <p className="small" role="alert" style={{ margin: 0 }}>{msg}</p>}
      {hits && hits.length > 0 && (
        <ul className="list" aria-label={t("addr.results")} style={{ margin: "4px 0" }}>
          {hits.map((h, i) => (
            <li key={`${h.lat},${h.lon},${i}`}>
              <button type="button" className="linklike" onClick={() => choose(h)} style={{ textAlign: "left", width: "100%" }}>{shortLabel(h.label, 4) || h.label}
                {h.approximate && <span className="small muted"> · {t("addr.approx")}</span>}</button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
