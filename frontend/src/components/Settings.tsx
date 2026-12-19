import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { LANGUAGES, setLanguage, type Lang } from "../i18n";
import { useLowData } from "../lib/lowData";
import { Icon } from "./Icon";

/** Header settings: language (with machine-translation note) and low-bandwidth mode. */
export function Settings() {
  const { t, i18n } = useTranslation();
  const low = useLowData();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const id = useId();

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") { setOpen(false); button.current?.focus(); } };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("mousedown", onDown); document.removeEventListener("keydown", onKey); };
  }, [open]);

  const current = (LANGUAGES.find((l) => l.code === i18n.language) ?? LANGUAGES[0]).code;
  return (
    <div className="settings" ref={box}>
      <button ref={button} className="btn ghost" aria-expanded={open} aria-controls={id} aria-label={t("settings.title")} onClick={() => setOpen(!open)}>
        <Icon name="globe" />
      </button>
      {open && (
        <div className="panel settings-panel" id={id} role="group" aria-label={t("settings.title")}>
          <label htmlFor={`${id}-lang`} className="eyebrow">{t("settings.language")}</label>
          <select id={`${id}-lang`} value={current} onChange={(e) => void setLanguage(e.target.value as Lang)}>
            {LANGUAGES.map((l) => <option key={l.code} value={l.code} lang={l.code}>{l.machine ? `${l.label} — ${t("settings.machineNote")}` : l.label}</option>)}
          </select>
          {LANGUAGES.find((l) => l.code === current)?.machine && <p className="small muted" style={{ margin: 0 }}>{t("settings.machineNote")}</p>}
          <label className="check">
            <input type="checkbox" checked={low.on} onChange={(e) => low.set(e.target.checked)} />
            {t("settings.lowData")}
          </label>
          <p className="small muted" style={{ margin: 0 }}>{t("settings.lowDataHint")}</p>
          {low.auto && <p className="small" role="note" style={{ margin: 0 }}>{t("settings.lowDataAuto")}</p>}
        </div>
      )}
    </div>
  );
}
