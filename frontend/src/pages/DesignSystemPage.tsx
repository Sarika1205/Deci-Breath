import { useState } from "react";
import { DbNeedle } from "../components/DbNeedle";
import { Icon, ICON_NAMES, Logo } from "../components/Icon";
import { Badge, Db, Empty, ErrorState, Field, Meter, Segmented, Skeleton, useToast } from "../components/ui";
import { NAME } from "../brand";
import { ISOPHONES } from "../lib/contours";

const TOKENS = ["--paper", "--paper-2", "--paper-3", "--ink", "--ink-2", "--ink-3", "--rule", "--accent", "--signal", "--ok"];

export default function DesignSystemPage() {
  const toast = useToast();
  const [seg, setSeg] = useState<"day" | "night">("night");
  return (
    <div className="page wide">
      <span className="eyebrow">{NAME}</span>
      <h1>{NAME} design system</h1>
      <p>Paper and ink, like a printed survey map. Vermilion is reserved for one meaning: a legal limit is broken.</p>
      <h2>Colour</h2>
      <div style={{ display: "flex", flexWrap: "wrap", gap: 12 }}>{TOKENS.map((v) =>
        <figure key={v} style={{ margin: 0 }}><div style={{ width: 96, height: 56, background: `var(${v})`, border: "1px solid var(--rule)" }} /><figcaption className="mono small">{v}</figcaption></figure>)}</div>
      <h3>Isophone ramp</h3>
      {/* Labels sit under the swatches, on the page colour, so they keep full text contrast in both themes. */}
      <div style={{ display: "flex" }}>{ISOPHONES.map((d, i) => <div key={d} style={{ flex: 1 }}>
        <div style={{ height: 32, background: `var(--iso-${i + 1})` }} />
        <span className="mono small">{d}</span></div>)}</div>
      <h2>Type</h2>
      <p style={{ fontFamily: "var(--serif)", fontSize: "2.4rem", margin: 0 }}>Fraunces — Night limit: 45 dB.</p>
      <p style={{ fontFamily: "var(--sans)" }}>Schibsted Grotesk — This area averages 61 dB(A) after 10 pm.</p>
      <p className="mono">IBM Plex Mono — 13.0418, 80.2337 · 61.4 dB</p>
      <h2>Logo and icons</h2>
      <Logo size={48} />
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(88px, 1fr))", gap: 12, marginTop: 12 }}>
        {ICON_NAMES.map((n) => <div key={n} style={{ textAlign: "center" }}><Icon name={n} width={28} height={28} /><div className="mono small">{n}</div></div>)}</div>
      <h2>Components</h2>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
        <button className="btn">Primary</button><button className="btn secondary">Secondary</button><button className="btn ghost">Ghost</button>
        <button className="btn danger">Delete</button><button className="btn" disabled>Disabled</button>
        <button className="btn secondary" onClick={() => toast("Case moved to Inspecting.", () => toast("Undone."))}>Toast with undo</button>
      </div>
      <p><Badge kind="official" /> <Badge kind="crowd" /> <Badge kind="simulated" /> <Badge kind="violation" /> <Db value={61.4} /></p>
      <Segmented label="Period" value={seg} onChange={setSeg} options={[{ value: "day", label: "Day", icon: "sun" }, { value: "night", label: "Night", icon: "moon" }]} />
      <div style={{ maxWidth: 420, display: "grid", gap: 16, marginTop: 16 }}>
        <Meter level={61} limit={45} />
        <Field id="ds-f" label="Email" hint="We only use it for sign-in and case updates." error="Enter your email address."><input id="ds-f" aria-invalid /></Field>
        <Skeleton lines={2} />
        <Empty title="No complaints here yet" />
        <ErrorState message="The noise model for this city is still building." onRetry={() => undefined} />
        <DbNeedle level={61} limit={45} />
      </div>
    </div>
  );
}
