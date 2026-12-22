import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useLocation } from "react-router-dom";
import { readKey, writeKey } from "../lib/storage";
import { Icon } from "./Icon";

// "decibreath.onboarded", falling back once to the pre-rename "maunam.onboarded": people who saw the tour are not asked again.
const seen = () => readKey("onboarded") === "1";

/**
 * First visit: a small card in a corner of the home page offers the tour; it never covers the map's centre
 * and never blocks the page. The three-step tour opens only when asked for.
 */
export function Onboarding() {
  const { t } = useTranslation();
  const { pathname } = useLocation();
  const [state, setState] = useState<"banner" | "tour" | "done">(() => (seen() ? "done" : "banner"));
  const close = useCallback(() => { writeKey("onboarded", "1"); setState("done"); }, []);

  if (state === "done") return null;
  if (state === "tour") return <Tour onClose={close} />;
  if (pathname !== "/") return null;
  return (
    <aside className="onboard-banner" aria-label={t("home.bannerLead")}>
      <p><strong>{t("home.bannerLead")}</strong> {t("home.bannerBody")}</p>
      <button type="button" className="btn secondary" onClick={() => setState("tour")}>{t("home.tour")}</button>
      <button type="button" className="btn ghost close" onClick={close} aria-label={t("home.dismiss")}><Icon name="close" /></button>
    </aside>
  );
}

function Tour({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation();
  const [step, setStep] = useState(0);
  const sheet = useRef<HTMLDivElement>(null);

  // Modal (opened on request): Escape closes from anywhere, Tab stays inside the sheet, the page behind is inert.
  useEffect(() => {
    const shell = document.querySelector<HTMLElement>(".shell");
    shell?.setAttribute("inert", "");
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") { onClose(); return; }
      if (e.key !== "Tab" || !sheet.current) return;
      const f = [...sheet.current.querySelectorAll<HTMLElement>("button")];
      if (!f.length) return;
      const first = f[0], last = f[f.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    };
    document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("keydown", onKey); shell?.removeAttribute("inert"); };
  }, [onClose]);

  const n = step + 1;
  return (
    <div className="onboard" role="dialog" aria-modal="true" aria-labelledby="ob-title" aria-describedby="ob-body">
      <div className="sheet" ref={sheet}>
        <div className="steps" aria-hidden="true">{[0, 1, 2].map((i) => <span key={i} className={i <= step ? "on" : ""} />)}</div>
        <span className="eyebrow">{t("onboard.step", { n, total: 3 })}</span>
        <h2 id="ob-title">{t(`onboard.s${n}t`)}</h2>
        <p id="ob-body">{t(`onboard.s${n}b`)}</p>
        <div style={{ display: "flex", gap: 8, justifyContent: "space-between", flexWrap: "wrap" }}>
          <button className="btn ghost" onClick={onClose}>{t("onboard.skip")}</button>
          {step < 2
            ? <button key="next" className="btn" autoFocus onClick={() => setStep(step + 1)}>{t("onboard.next")}</button>
            : <button key="start" className="btn" autoFocus onClick={onClose}>{t("onboard.start")}</button>}
        </div>
      </div>
    </div>
  );
}
