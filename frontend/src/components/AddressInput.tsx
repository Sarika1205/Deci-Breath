/** "Where?" input used across the app: type an address/landmark anywhere in India, or use my
 * location. Keyboard and screen-reader friendly; the map stays optional. */
import { useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { findAddress, findMe, ROUGH_FIX_M, shortLabel, type GeoPlace } from "../lib/geo";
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
  // Only the latest search or locate may change the field (a slow answer never overwrites a newer one).
  const seq = useRef(0);

  const search = async (e?: React.FormEvent) => {
    e?.preventDefault();
    if (busy) return;
    const n = ++seq.current;
    setBusy("search"); setMsg(null); setHits(null);
    const r = await findAddress(q, city);
    if (n !== seq.current) return;
    setBusy(null);
    setHits(r.hits?.length ? r.hits : null);
    setMsg(r.msg ? t(r.msg) : null);
  };

  const choose = (p: GeoPlace) => {
    onChange({ ...p, label: shortLabel(p.label) || p.label });
    setHits(null); setQ(""); setMsg(null);
  };

  const mine = async () => {
    if (busy) return;
    const n = ++seq.current;
    setBusy("locate"); setMsg(null); setHits(null);
    const r = await findMe();
    if (n !== seq.current) return;
    setBusy(null);
    if (r.place) onChange(r.place);
    else setMsg(t(r.msg ?? "addr.unavailable"));
  };

  return <AddressView id={id} label={label} value={value} q={q} hits={hits} busy={busy} msg={msg} allowMyLocation={allowMyLocation} autoFocus={autoFocus}
    onQ={setQ} onSearch={search} onMine={mine} onChoose={choose} onClear={() => onChange(null)} />;
}

/** Everything AddressInput shows, as a pure function of its state (so each state can be tested). */
export interface AddressViewProps {
  id: string; label: string; value: GeoPlace | null; q: string; hits: GeoPlace[] | null; busy: "search" | "locate" | null; msg: string | null;
  allowMyLocation: boolean; autoFocus?: boolean;
  onQ: (q: string) => void; onSearch: (e?: React.FormEvent) => void; onMine: () => void; onChoose: (p: GeoPlace) => void; onClear: () => void;
}

export function AddressView({ id, label, value, q, hits, busy, msg, allowMyLocation, autoFocus, onQ, onSearch, onMine, onChoose, onClear }: AddressViewProps) {
  const { t } = useTranslation();
  const rough = value?.accuracy_m !== undefined && value.accuracy_m > ROUGH_FIX_M;
  const changeText = t("addr.change", { what: "" }).trim();

  return (
    <div className="addr" role="group" aria-labelledby={`${id}-l`}>
      <span id={`${id}-l`} className="small" style={{ fontWeight: 600 }}>{label}</span>
      {value ? (
        <>
          <p className="addr-chosen" style={{ display: "flex", gap: 8, alignItems: "center", margin: "4px 0" }}>
            <Icon name="pin" /><span style={{ flex: 1 }}>{value.label}
              {value.accuracy_m ? <span className="small muted"> · {t("addr.accuracy", { n: value.accuracy_m })}</span> : null}</span>
            <button type="button" className="btn ghost" onClick={onClear} aria-label={t("addr.change", { what: label })}>{changeText}</button>
          </p>
          {rough && <p className="small notice warn" role="status" style={{ margin: 0 }}>{t("addr.rough")}</p>}
        </>
      ) : (
        <form role="search" onSubmit={onSearch} style={{ display: "flex", gap: 6, flexWrap: "wrap", margin: "4px 0" }}>
          <label htmlFor={`${id}-q`} className="sr-only">{label}</label>
          <input id={`${id}-q`} type="search" value={q} onChange={(e) => onQ(e.target.value)} placeholder={t("addr.placeholder")}
            autoComplete="street-address" enterKeyHint="search" autoFocus={autoFocus} maxLength={120} style={{ flex: "1 1 12rem", minWidth: 0 }} />
          <button className="btn" disabled={busy !== null} aria-label={t("common.search")}><Icon name="search" /></button>
          {allowMyLocation && (
            <button type="button" className="btn ghost" onClick={onMine} disabled={busy !== null}>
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
              <button type="button" className="linklike" onClick={() => onChoose(h)} style={{ textAlign: "left", width: "100%" }}>{shortLabel(h.label, 4) || h.label}
                {h.approximate && <span className="small muted"> · {t("addr.approx")}</span>}</button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
