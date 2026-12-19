/** Minimal SVG line chart for dB series with an optional legal-limit rule. */
export interface Series { label: string; points: { x: number; y: number }[] }

export function LineChart({ series, limit, height = 180, yLabel = "dB(A)" }: { series: Series[]; limit?: number; height?: number; yLabel?: string }) {
  const all = series.flatMap((s) => s.points);
  if (all.length === 0) return null;
  const w = 560, pad = { l: 36, r: 8, t: 10, b: 22 };
  const xs = all.map((p) => p.x), ys = [...all.map((p) => p.y), ...(limit ? [limit] : [])];
  const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.floor(Math.min(...ys) / 5) * 5 - 5, y1 = Math.ceil(Math.max(...ys) / 5) * 5 + 5;
  const sx = (x: number) => pad.l + ((x - x0) / (x1 - x0 || 1)) * (w - pad.l - pad.r);
  const sy = (y: number) => height - pad.b - ((y - y0) / (y1 - y0)) * (height - pad.t - pad.b);
  const ticks = Array.from({ length: Math.floor((y1 - y0) / 10) + 1 }, (_, i) => Math.ceil(y0 / 10) * 10 + i * 10).filter((v) => v <= y1);
  return (
    <svg className="chart" viewBox={`0 0 ${w} ${height}`} role="img" aria-label={`Chart of ${series.map((s) => s.label).join(", ")}`}>
      {ticks.map((v) => <g key={v}><line className="axis" x1={pad.l} x2={w - pad.r} y1={sy(v)} y2={sy(v)} /><text x={4} y={sy(v) + 3}>{v}</text></g>)}
      <text x={4} y={height - 4}>{yLabel}</text>
      {[x0, x1].map((x) => <text key={x} x={sx(x)} y={height - 6} textAnchor="middle">{x}</text>)}
      {limit && <line className="limit" x1={pad.l} x2={w - pad.r} y1={sy(limit)} y2={sy(limit)} />}
      {series.map((s, i) => (
        <path key={s.label} className="line" style={{ opacity: 1 - i * 0.04 }}
          d={s.points.sort((a, b) => a.x - b.x).map((p, j) => `${j ? "L" : "M"}${sx(p.x)} ${sy(p.y)}`).join("")} />
      ))}
    </svg>
  );
}
