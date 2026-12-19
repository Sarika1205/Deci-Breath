import { useState } from "react";
import { useTranslation } from "react-i18next";

const KEY = "maunam.onboarded";

export function Onboarding() {
  const { t } = useTranslation();
  const [step, setStep] = useState(0);
  const [open, setOpen] = useState(() => localStorage.getItem(KEY) !== "1");
  if (!open) return null;
  const close = () => { localStorage.setItem(KEY, "1"); setOpen(false); };
  const n = step + 1;
  return (
    <div className="onboard" role="dialog" aria-modal="true" aria-labelledby="ob-title" onKeyDown={(e) => e.key === "Escape" && close()}>
      <div className="sheet">
        <div className="steps" aria-hidden="true">{[0, 1, 2].map((i) => <span key={i} className={i <= step ? "on" : ""} />)}</div>
        <span className="eyebrow">{n} / 3</span>
        <h2 id="ob-title">{t(`onboard.s${n}t`)}</h2>
        <p>{t(`onboard.s${n}b`)}</p>
        <div style={{ display: "flex", gap: 8, justifyContent: "space-between" }}>
          <button className="btn ghost" onClick={close}>{t("onboard.skip")}</button>
          {step < 2
            ? <button className="btn" autoFocus onClick={() => setStep(step + 1)}>{t("onboard.next")}</button>
            : <button className="btn" autoFocus onClick={close}>{t("onboard.start")}</button>}
        </div>
      </div>
    </div>
  );
}
