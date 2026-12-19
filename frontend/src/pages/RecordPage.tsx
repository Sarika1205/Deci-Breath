import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { atLeast, useAuth } from "../auth";
import { DbNeedle } from "../components/DbNeedle";
import { Icon } from "../components/Icon";
import { Badge, ErrorState, Field } from "../components/ui";
import { ApiError, post } from "../lib/api";
import { aWeightedFrameDb, describeLevel, leq, toSpl } from "../lib/acoustics";

const DURATION = 30;
type Phase = "idle" | "recording" | "done" | "sent";
interface Result { laeq: number; lmax: number; clipped: boolean; at: string; coords: GeolocationCoordinates | null }

export default function RecordPage() {
  const { t } = useTranslation();
  const { user } = useAuth();
  const [phase, setPhase] = useState<Phase>("idle");
  const [live, setLive] = useState<number | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const [offset, setOffset] = useState(() => Number(localStorage.getItem("maunam.cal") ?? 0));
  const [result, setResult] = useState<Result | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const stop = useRef<() => void>(() => undefined);

  useEffect(() => () => stop.current(), []);
  useEffect(() => { localStorage.setItem("maunam.cal", String(offset)); }, [offset]);

  const start = async () => {
    setError(null); setResult(null); setSaved(null);
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false } });
    } catch { setError(t("record.permission")); return; }
    const coordsP = new Promise<GeolocationCoordinates | null>((res) =>
      navigator.geolocation ? navigator.geolocation.getCurrentPosition((p) => res(p.coords), () => res(null), { enableHighAccuracy: true, timeout: 20000 }) : res(null));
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
    const t0 = performance.now();
    setPhase("recording");
    const timer = setInterval(() => {
      an.getFloatFrequencyData(spec);
      an.getFloatTimeDomainData(wave);
      if (wave.some((v) => Math.abs(v) >= 0.99)) clipped = true;
      const db = toSpl(aWeightedFrameDb(spec, ctx.sampleRate, an.fftSize), offset);
      frames.push(db);
      setLive(db);
      const s = (performance.now() - t0) / 1000;
      setElapsed(s);
      if (s >= DURATION) finish();
    }, 125);
    const finish = async () => {
      clearInterval(timer);
      stream.getTracks().forEach((tr) => tr.stop());
      void ctx.close();
      stop.current = () => undefined;
      if (frames.length < 8) { setPhase("idle"); return; }
      setResult({ laeq: leq(frames), lmax: Math.max(...frames), clipped, at: new Date().toISOString(), coords: await coordsP });
      setPhase("done");
    };
    stop.current = () => void finish();
  };

  const submit = async () => {
    if (!result?.coords) { setError("We need your location to place the reading. Allow location access and measure again."); return; }
    try {
      const r = await post<{ stored_lat: number; stored_lon: number; confidence: number }>("/contributions", {
        lat: result.coords.latitude, lon: result.coords.longitude, laeq_db: +result.laeq.toFixed(1), lmax_db: +result.lmax.toFixed(1),
        // laeq_db/lmax_db already include the offset (toSpl); it is sent only as a record of what was applied.
        duration_s: Math.min(600, Math.max(10, elapsed)), calibration_offset_db: offset, recorded_at: result.at,
        gps_accuracy_m: Math.min(5000, result.coords.accuracy), clipped: result.clipped,
      });
      setSaved(t("record.thanks", { lat: r.stored_lat.toFixed(4), lon: r.stored_lon.toFixed(4), c: r.confidence }));
      setPhase("sent");
    } catch (e) { setError(e instanceof ApiError ? e.message : String(e)); }
  };

  const shown = phase === "done" || phase === "sent" ? result?.laeq ?? null : live;
  return (
    <div className="page">
      <div className="split">
        <div>
          <span className="eyebrow">{t("nav.record")} <Badge kind="crowd" /></span>
          <h1>{t("record.title")}</h1>
          <p className="small" role="note" style={{ borderLeft: "3px solid var(--ink)", paddingLeft: 12 }}>{t("record.warning")}</p>
          <Field id="cal" label={t("record.offset")} hint={t("record.offsetHint")}>
            <input id="cal" type="number" step="0.5" min={-20} max={20} value={offset} disabled={phase === "recording"}
              onChange={(e) => setOffset(Number(e.target.value))} aria-describedby="cal-hint" style={{ maxWidth: 140 }} />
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
            <progress max={DURATION} value={elapsed} style={{ width: "100%" }} aria-label="Recording progress" />
            <button className="btn secondary" onClick={() => stop.current()}>{t("record.stop")} · {Math.ceil(DURATION - elapsed)} s</button>
          </>}
          {phase === "idle" && <button className="btn" onClick={start}><Icon name="mic" />{t("record.start")}</button>}
          {phase === "done" && result && <>
            <p className="small" style={{ textAlign: "center" }}>LAeq <span className="db">{result.laeq.toFixed(1)} dB</span> · Lmax <span className="db">{result.lmax.toFixed(1)} dB</span><br />
              <span className="muted">Roughly a {describeLevel(result.laeq)}.</span></p>
            {result.clipped && <p className="small over">{t("record.clipped")}</p>}
            <div style={{ display: "flex", gap: 8 }}>
              <button className="btn" onClick={submit} disabled={!atLeast(user, "contributor")}>{t("record.submit")}</button>
              <button className="btn secondary" onClick={start}>{t("record.again")}</button>
            </div>
          </>}
          {phase === "sent" && <button className="btn secondary" onClick={start}>{t("record.again")}</button>}
        </div>
      </div>
    </div>
  );
}
