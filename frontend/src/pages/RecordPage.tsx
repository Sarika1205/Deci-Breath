/** Measure the noise where you are, anywhere in India. Before anything is recorded the page says
 * exactly what is used (the microphone's loudness, never audio; a position rounded to 100 m) and
 * where the position comes from: the phone's GPS when it is allowed and precise, otherwise an
 * address the user types. No map is needed. */
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { atLeast, useAuth } from "../auth";
import { AddressInput } from "../components/AddressInput";
import { DbNeedle } from "../components/DbNeedle";
import { Icon } from "../components/Icon";
import { Badge, ErrorState, Field } from "../components/ui";
import { ApiError, post } from "../lib/api";
import { aWeightedFrameDb, levelKey, leq, toSpl } from "../lib/acoustics";
import { inIndia, LocateFailed, myPosition, reverseName, shortLabel, type GeoPlace, type LocateError } from "../lib/geo";

const DURATION = 30;
/** A GPS fix coarser than this is not good enough to place a reading on a 100 m square. */
const MAX_GPS_ACCURACY_M = 100;
type Phase = "idle" | "recording" | "done" | "sent";
interface Result { laeq: number; lmax: number; clipped: boolean; at: string; duration: number }
/** Where the reading was taken. `source` tells the server how much to trust the position. */
interface Spot extends GeoPlace { source: "gps" | "typed" }
type LocState =
  | { kind: "idle" }
  | { kind: "locating" }
  | { kind: "failed"; reason: LocateError }
  | { kind: "coarse"; accuracy: number }
  | { kind: "outside" };

/** About 100 m: enough for a readable place name, without sending the exact point anywhere. */
const round3 = (v: number) => Math.round(v * 1000) / 1000;

export default function RecordPage() {
  const { t } = useTranslation();
  const { user } = useAuth();
  const [phase, setPhase] = useState<Phase>("idle");
  const [live, setLive] = useState<number | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const [offset, setOffset] = useState(() => {
    const v = Number(localStorage.getItem("decibreath.cal") ?? 0);
    return Number.isFinite(v) && v >= -20 && v <= 20 ? v : 0;
  });
  const [result, setResult] = useState<Result | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const [spot, setSpot] = useState<Spot | null>(null);
  const [loc, setLoc] = useState<LocState>({ kind: "idle" });
  const [sending, setSending] = useState(false);
  const stop = useRef<() => void>(() => undefined);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; stop.current(); };
  }, []);
  useEffect(() => { localStorage.setItem("decibreath.cal", String(offset)); }, [offset]);

  const locateGps = async () => {
    setLoc({ kind: "locating" }); setError(null);
    try {
      const c = await myPosition(20000);
      if (!mounted.current) return;
      if (!inIndia(c.latitude, c.longitude)) { setLoc({ kind: "outside" }); return; }
      const accuracy = Math.round(c.accuracy);
      if (!(accuracy <= MAX_GPS_ACCURACY_M)) { setLoc({ kind: "coarse", accuracy }); return; }
      setSpot({ lat: c.latitude, lon: c.longitude, accuracy_m: accuracy, label: t("record.gpsFix"), source: "gps" });
      setLoc({ kind: "idle" });
      // A readable name for the ~100 m area; the coordinates are rounded before they leave the phone.
      const name = await reverseName(round3(c.latitude), round3(c.longitude));
      if (mounted.current && !/^-?\d/.test(name)) {
        setSpot((s) => (s && s.source === "gps" && s.lat === c.latitude && s.lon === c.longitude ? { ...s, label: shortLabel(name) || name } : s));
      }
    } catch (e) {
      if (mounted.current) setLoc({ kind: "failed", reason: e instanceof LocateFailed ? e.reason : "unavailable" });
    }
  };

  const typed = (p: GeoPlace | null) => {
    setError(null);
    if (!p) { setSpot(null); return; }
    if (!inIndia(p.lat, p.lon)) { setSpot(null); setLoc({ kind: "outside" }); return; }
    setSpot({ lat: p.lat, lon: p.lon, label: p.label, source: "typed" });
    setLoc({ kind: "idle" });
  };

  const start = async () => {
    setError(null); setResult(null); setSaved(null);
    let stream: MediaStream;
    try {
      if (!navigator.mediaDevices?.getUserMedia) throw new Error("no mediaDevices");
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false } });
    } catch { setError(t("record.permission")); return; }
    // No position yet: ask the phone in parallel, so the reading can be placed when it ends.
    if (!spot && loc.kind === "idle") void locateGps();
    const ctx = new AudioContext();
    const src = ctx.createMediaStreamSource(stream);
    const an = ctx.createAnalyser();
    an.fftSize = 4096;
    an.smoothingTimeConstant = 0;
    src.connect(an);
    const spec = new Float32Array(an.frequencyBinCount);
    const wave = new Float32Array(an.fftSize);
    const frames: number[] = [];
    let clipped = false;
    let done = false;
    const t0 = performance.now();
    setElapsed(0); setLive(null);
    setPhase("recording");
    const finish = () => {
      if (done) return;
      done = true;
      clearInterval(timer);
      stream.getTracks().forEach((tr) => tr.stop());
      void ctx.close();
      stop.current = () => undefined;
      if (!mounted.current) return;
      const seconds = (performance.now() - t0) / 1000;
      if (frames.length < 8) { setPhase("idle"); setError(t("record.tooShort")); return; }
      setResult({ laeq: leq(frames), lmax: Math.max(...frames), clipped, at: new Date().toISOString(), duration: seconds });
      setPhase("done");
    };
    const timer = setInterval(() => {
      an.getFloatFrequencyData(spec);
      an.getFloatTimeDomainData(wave);
      if (wave.some((v) => Math.abs(v) >= 0.99)) clipped = true;
      const db = toSpl(aWeightedFrameDb(spec, ctx.sampleRate, an.fftSize), offset);
      if (Number.isFinite(db)) frames.push(db);
      setLive(Number.isFinite(db) ? db : null);
      const s = (performance.now() - t0) / 1000;
      setElapsed(s);
      if (s >= DURATION) finish();
    }, 125);
    stop.current = finish;
  };

  const submit = async () => {
    if (!result) return;
    if (!spot) { setError(t("record.needLocation")); return; }
    setError(null); setSending(true);
    try {
      const r = await post<{ stored_lat: number; stored_lon: number; confidence: number }>("/contributions", {
        lat: spot.lat, lon: spot.lon, laeq_db: +result.laeq.toFixed(1), lmax_db: +Math.max(result.lmax, result.laeq).toFixed(1),
        // laeq_db/lmax_db already include the offset (toSpl); it is sent only as a record of what was applied.
        duration_s: Math.min(600, Math.max(10, result.duration)), calibration_offset_db: offset, recorded_at: result.at,
        ...(spot.source === "gps" ? { gps_accuracy_m: Math.min(5000, spot.accuracy_m ?? 5000) } : {}),
        location_source: spot.source, clipped: result.clipped,
      });
      setSaved(t("record.thanks", { lat: r.stored_lat.toFixed(4), lon: r.stored_lon.toFixed(4), c: r.confidence }));
      setPhase("sent");
    } catch (e) {
      if (e instanceof ApiError && (e.status === 401 || e.status === 403)) setError(t("record.needContributor"));
      else if (e instanceof ApiError && e.status === 429) setError(t("record.tooMany"));
      else if (e instanceof ApiError && e.status === 422) setError(`${t("record.rejected")} ${e.message}`);
      else setError(t("record.sendFailed"));
    } finally { if (mounted.current) setSending(false); }
  };

  const shown = phase === "done" || phase === "sent" ? result?.laeq ?? null : live;
  return (
    <div className="page">
      <div className="split">
        <div>
          <span className="eyebrow">{t("nav.record")} <Badge kind="crowd" /></span>
          <h1>{t("record.title")}</h1>
          <div className="small" role="note" aria-label={t("record.usesHeading")} style={{ borderLeft: "3px solid var(--ink)", paddingLeft: 12 }}>
            <p style={{ marginTop: 0 }}><strong>{t("record.usesHeading")}</strong></p>
            <ul style={{ paddingLeft: 18 }}>
              <li>{t("record.usesMic")}</li>
              <li>{t("record.usesLocation")}</li>
            </ul>
            <p style={{ marginBottom: 0 }}>{t("record.warning")}</p>
          </div>

          <section aria-labelledby="where-h" className="rule-top">
            <h2 id="where-h">{t("record.whereHeading")}</h2>
            {spot ? (
              <>
                <p style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", margin: "4px 0" }} role="status">
                  <Icon name="pin" />
                  <span style={{ flex: "1 1 12rem" }}>{spot.label}
                    <span className="small muted"> · {spot.source === "gps"
                      ? t("record.fromGps", { n: spot.accuracy_m ?? "?" })
                      : t("record.fromTyped")}</span></span>
                  <button type="button" className="btn ghost" disabled={phase === "recording" || sending}
                    onClick={() => { setSpot(null); setLoc({ kind: "idle" }); }}>{t("record.changePlace")}</button>
                </p>
                {spot.source === "typed" && <p className="small muted">{t("record.typedNote")}</p>}
              </>
            ) : (
              <>
                <p className="small">{t("record.whereLead")}</p>
                <button type="button" className="btn" onClick={() => void locateGps()} disabled={loc.kind === "locating"}>
                  <Icon name="locate" />{loc.kind === "locating" ? t("addr.locating") : t("record.useGps")}
                </button>
                {loc.kind === "locating" && <p className="small muted" role="status">{t("record.locatingHint")}</p>}
                {loc.kind === "failed" && <p className="small notice" role="alert">{t(`addr.${loc.reason}`)}</p>}
                {loc.kind === "coarse" && <p className="small notice" role="alert">{t("record.coarse", { n: loc.accuracy, max: MAX_GPS_ACCURACY_M })}</p>}
                {loc.kind === "outside" && <p className="small notice" role="alert">{t("record.outsideIndia")}</p>}
                <div style={{ marginTop: 12 }}>
                  <AddressInput label={t("record.typeAddress")} value={null} onChange={typed} allowMyLocation={false} />
                </div>
              </>
            )}
          </section>

          <Field id="cal" label={t("record.offset")} hint={t("record.offsetHint")}>
            <input id="cal" type="number" step="0.5" min={-20} max={20} value={offset} disabled={phase === "recording"}
              onChange={(e) => { const v = Number(e.target.value); setOffset(Number.isFinite(v) ? Math.max(-20, Math.min(20, v)) : 0); }}
              aria-describedby="cal-hint" style={{ maxWidth: 140 }} />
          </Field>
          {error && <ErrorState message={error} />}
          {saved && <p role="status"><Icon name="check" /> {saved}</p>}
          {!atLeast(user, "contributor") && phase === "done" && (
            <p className="small">{t("record.needContributor")} <Link to={user ? "/account" : "/signin"}>{t("record.becomeContributor")} →</Link></p>
          )}
        </div>
        <div className="needle-wrap card">
          <DbNeedle level={shown} limit={55} />
          {phase === "recording" && <>
            <progress max={DURATION} value={Math.min(elapsed, DURATION)} style={{ width: "100%" }} aria-label={t("record.progress")} />
            <button className="btn secondary" onClick={() => stop.current()}>{t("record.stop")} · {Math.max(0, Math.ceil(DURATION - elapsed))} s</button>
          </>}
          {phase === "idle" && <button className="btn" onClick={start}><Icon name="mic" />{t("record.start")}</button>}
          {phase === "done" && result && <>
            <p className="small" style={{ textAlign: "center" }}>LAeq <span className="db">{result.laeq.toFixed(1)} dB</span> · Lmax <span className="db">{result.lmax.toFixed(1)} dB</span><br />
              <span className="muted">{t(`record.like_${levelKey(result.laeq)}`)}</span></p>
            {result.clipped && <p className="small over">{t("record.clipped")}</p>}
            {!spot && <p className="small notice" role="status">{t("record.needLocation")}</p>}
            <div style={{ display: "flex", gap: 8 }}>
              <button className="btn" onClick={submit} disabled={!atLeast(user, "contributor") || !spot || sending}>{t("record.submit")}</button>
              <button className="btn secondary" onClick={start}>{t("record.again")}</button>
            </div>
          </>}
          {phase === "sent" && <button className="btn secondary" onClick={start}>{t("record.again")}</button>}
        </div>
      </div>
    </div>
  );
}
