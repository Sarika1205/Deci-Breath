import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

const KEY = "decibreath.onboarded";
const LEGACY_KEY = "maunam.onboarded"; // pre-rename key: people who saw the tour are not shown it again
const seen = () => { try { return localStorage.getItem(KEY) === "1" || localStorage.getItem(LEGACY_KEY) === "1"; } catch { return true; } };

export function Onboarding() {
  const { t } = useTranslation();
  const [step, setStep] = useState(0);
  const [open, setOpen] = useState(() => !seen());
  const sheet = useRef<HTMLDivElement>(null);
  const close = useCallback(() => { try { localStorage.setItem(KEY, "1"); } catch { /* private mode: show again next time */ } setOpen(false); }, []);

  // Modal: Escape closes from anywhere, Tab stays inside the sheet, the page behind is inert.
  useEffect(() => {
    if (!open) return;
    const shell = document.querySelector<HTMLElement>(".shell");
    shell?.setAttribute("inert", "");
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") { close(); return; }
      if (e.key !== "Tab" || !sheet.current) return;
      const f = [...sheet.current.querySelectorAll<HTMLElement>("button")];
      if (!f.length) return;
      const first = f[0], last = f[f.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    };
    document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("keydown", onKey); shell?.removeAttribute("inert"); };
  }, [open, close]);

  if (!open) return null;
  const n = step + 1;
  return (
    <div className="onboard" role="dialog" aria-modal="true" aria-labelledby="ob-title" aria-describedby="ob-body">
      <div className="sheet" ref={sheet}>
        <div className="steps" aria-hidden="true">{[0, 1, 2].map((i) => <span key={i} className={i <= step ? "on" : ""} />)}</div>
        <span className="eyebrow">{t("onboard.step", { n, total: 3 })}</span>
        <h2 id="ob-title">{t(`onboard.s${n}t`)}</h2>
        <p id="ob-body">{t(`onboard.s${n}b`)}</p>
        <div style={{ display: "flex", gap: 8, justifyContent: "space-between", flexWrap: "wrap" }}>
          <button className="btn ghost" onClick={close}>{t("onboard.skip")}</button>
          {step < 2
            ? <button key="next" className="btn" autoFocus onClick={() => setStep(step + 1)}>{t("onboard.next")}</button>
            : <button key="start" className="btn" autoFocus onClick={close}>{t("onboard.start")}</button>}
        </div>
      </div>
    </div>
  );
}
