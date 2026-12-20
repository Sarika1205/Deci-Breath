import { useTranslation } from "react-i18next";

/** Field-instrument needle: 30–100 dB arc, vermilion past the applicable limit. */
export function DbNeedle({ level, limit = 55 }: { level: number | null; limit?: number }) {
  const { t } = useTranslation();
  const min = 30, max = 100;
  const angle = (v: number) => -120 + ((Math.max(min, Math.min(max, v)) - min) / (max - min)) * 240;
  const pt = (deg: number, r: number) => {
    const a = ((deg - 90) * Math.PI) / 180;
    return [100 + r * Math.cos(a), 110 + r * Math.sin(a)];
  };
  const arc = (from: number, to: number, r: number) => {
    const [x1, y1] = pt(angle(from), r);
    const [x2, y2] = pt(angle(to), r);
    return `M${x1} ${y1} A${r} ${r} 0 ${angle(to) - angle(from) > 180 ? 1 : 0} 1 ${x2} ${y2}`;
  };
  const a = level === null ? -120 : angle(level);
  return (
    <svg viewBox="0 0 200 150" role="img" aria-label={level === null ? t("record.meterIdle") : t("record.meterLevel", { n: level.toFixed(0) })}>
      <path d={arc(min, limit, 80)} stroke="var(--ink)" strokeWidth="2" fill="none" />
      <path d={arc(limit, max, 80)} stroke="var(--signal)" strokeWidth="4" fill="none" />
      {Array.from({ length: 15 }, (_, i) => min + i * 5).map((v) => {
        const [x1, y1] = pt(angle(v), v % 10 === 0 ? 68 : 73);
        const [x2, y2] = pt(angle(v), 78);
        const [tx, ty] = pt(angle(v), 58);
        return (
          <g key={v}>
            <line x1={x1} y1={y1} x2={x2} y2={y2} stroke="var(--ink-2)" strokeWidth={v % 10 === 0 ? 1.4 : 0.8} />
            {v % 10 === 0 && <text x={tx} y={ty + 3} textAnchor="middle" fontSize="9" fontFamily="var(--mono)" fill="var(--ink-3)">{v}</text>}
          </g>
        );
      })}
      <g style={{ transform: `rotate(${a}deg)`, transformOrigin: "100px 110px", transition: "transform 140ms cubic-bezier(.3,1.4,.6,1)" }}>
        <line x1="100" y1="118" x2="100" y2="36" stroke={level !== null && level > limit ? "var(--signal)" : "var(--ink)"} strokeWidth="2" strokeLinecap="round" />
      </g>
      <circle cx="100" cy="110" r="5" fill="var(--ink)" />
      <text x="100" y="142" textAnchor="middle" fontFamily="var(--mono)" fontSize="20" fontWeight="500" fill="var(--ink)">
        {level === null ? "— dB(A)" : `${level.toFixed(1)} dB(A)`}
      </text>
    </svg>
  );
}
