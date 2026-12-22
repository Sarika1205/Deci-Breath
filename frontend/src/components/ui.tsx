import { createContext, useCallback, useContext, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Icon, type IconName } from "./Icon";

export type Provenance = "official" | "crowd" | "simulated";

export function Badge({ kind }: { kind: Provenance | "modelled" | "violation" }) {
  const { t } = useTranslation();
  const icon: Record<string, IconName> = { official: "station", crowd: "mic", simulated: "warn", modelled: "globe", violation: "warn" };
  const label = kind === "violation" ? t("common.over") : t(`common.${kind}`);
  return <span className={`badge ${kind}`}><Icon name={icon[kind]} />{label}</span>;
}

export function Skeleton({ lines = 3, height }: { lines?: number; height?: number }) {
  const { t } = useTranslation();
  return (
    <div aria-busy="true" aria-live="polite" style={{ display: "grid", gap: 10 }}>
      <span className="sr-only">{t("common.loading")}</span>
      {Array.from({ length: lines }, (_, i) => (
        <div key={i} className="skeleton" style={{ height: height ?? 14, width: `${90 - i * 17}%` }} />
      ))}
    </div>
  );
}

export function Empty({ title, children, icon = "empty" }: { title: string; children?: ReactNode; icon?: IconName }) {
  return <div className="state"><Icon name={icon} /><h3>{title}</h3>{children}</div>;
}

export function ErrorState({ message, onRetry }: { message: string; onRetry?: () => void }) {
  const { t } = useTranslation();
  return (
    <div className="state error" role="alert">
      <Icon name="warn" />
      <p>{message}</p>
      {onRetry && <button className="btn secondary" onClick={onRetry}>{t("common.retry")}</button>}
    </div>
  );
}

export function Db({ value, unit = true }: { value: number | null | undefined; unit?: boolean }) {
  if (value === null || value === undefined) return <span className="db muted">—</span>;
  return <span className="db">{value.toFixed(1)}{unit && <span className="muted"> dB</span>}</span>;
}

export function Meter({ level, limit, max = 90, min = 30 }: { level: number; limit: number; max?: number; min?: number }) {
  const pct = (v: number) => `${Math.max(0, Math.min(100, ((v - min) / (max - min)) * 100))}%`;
  return (
    <div className="meter" role="img" aria-label={`${level.toFixed(1)} dB against a limit of ${limit} dB`}>
      <div className={`fill ${level > limit ? "over" : ""}`} style={{ width: pct(level) }} />
      <div className="limit" style={{ left: pct(limit) }} />
    </div>
  );
}

/* ------------------------------------------------------------------ toasts with undo */
interface Toast { id: number; text: string; undo?: () => void }
const ToastCtx = createContext<(text: string, undo?: () => void) => void>(() => undefined);
export const useToast = () => useContext(ToastCtx);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const { t } = useTranslation();
  const push = useCallback((text: string, undo?: () => void) => {
    const id = Date.now() + Math.random();
    setToasts((ts) => [...ts, { id, text, undo }]);
    setTimeout(() => setToasts((ts) => ts.filter((x) => x.id !== id)), undo ? 7000 : 4000);
  }, []);
  const dismiss = (id: number) => setToasts((ts) => ts.filter((x) => x.id !== id));
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="toast-host" role="status" aria-live="polite">
        {toasts.map((x) => (
          <div className="toast" key={x.id}>
            <span>{x.text}</span>
            {x.undo && <button className="btn secondary" onClick={() => { x.undo?.(); dismiss(x.id); }}>{t("common.undo")}</button>}
            <button className="btn ghost" aria-label={t("common.close")} onClick={() => dismiss(x.id)} style={{ color: "inherit" }}><Icon name="close" /></button>
          </div>
        ))}
      </div>
    </ToastCtx.Provider>
  );
}

export function Segmented<T extends string>({ label, value, options, onChange }: {
  label: string; value: T; options: { value: T; label: string; icon?: IconName }[]; onChange: (v: T) => void;
}) {
  const move = (dir: number) => {
    const i = options.findIndex((o) => o.value === value);
    onChange(options[(i + dir + options.length) % options.length].value);
  };
  return (
    <div className="segmented" role="radiogroup" aria-label={label}
      onKeyDown={(e) => { if (e.key === "ArrowRight") move(1); if (e.key === "ArrowLeft") move(-1); }}>
      {options.map((o) => (
        <button key={o.value} type="button" role="radio" aria-checked={o.value === value} tabIndex={o.value === value ? 0 : -1}
          onClick={() => onChange(o.value)}>
          {o.icon && <Icon name={o.icon} width={16} height={16} />}{o.label}
        </button>
      ))}
    </div>
  );
}

export function Field({ id, label, hint, error, children }: { id: string; label: string; hint?: string; error?: string; children: ReactNode }) {
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      {children}
      {hint && <span className="hint" id={`${id}-hint`}>{hint}</span>}
      {error && <span className="error" id={`${id}-err`} role="alert">{error}</span>}
    </div>
  );
}

/** The free API host is asleep: say so, and offer a retry once waiting has given up (see lib/wake). */
export function WakeNotice({ phase, onRetry }: { phase: "waking" | "failed"; onRetry: () => void }) {
  const { t } = useTranslation();
  return phase === "waking"
    ? <div className="small notice wake" role="status" aria-busy="true">
        <strong><span className="wake-dot" aria-hidden="true" />{t("home.wakeTitle")}</strong> {t("home.wakeBody")}
      </div>
    : <div className="small notice warn wake" role="status">
        {t("home.wakeFailed")}{" "}
        <button type="button" className="btn secondary" onClick={onRetry}>{t("home.wakeRetry")}</button>
      </div>;
}
