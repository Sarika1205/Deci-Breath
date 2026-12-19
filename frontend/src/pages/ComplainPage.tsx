import { useContext, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useSearchParams } from "react-router-dom";
import { useAuth } from "../auth";
import { Icon } from "../components/Icon";
import { ErrorState, Field } from "../components/ui";
import { ApiError, post } from "../lib/api";
import { ThemeCtx, useCity } from "../lib/city";
import { NoiseMap } from "../map/NoiseMap";

const CATS = ["traffic", "construction", "loudspeaker", "industrial", "event", "commercial", "other"] as const;
interface Out { case_ref: string; case_status: string; joined_existing_case: boolean; others_reporting: number }
const localNow = () => { const d = new Date(); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); return d.toISOString().slice(0, 16); };

export default function ComplainPage() {
  const { t } = useTranslation();
  const { user } = useAuth();
  const { city } = useCity();
  const dark = useContext(ThemeCtx);
  const [params] = useSearchParams();
  const [cat, setCat] = useState<(typeof CATS)[number]>("loudspeaker");
  const [when, setWhen] = useState(localNow);
  const [desc, setDesc] = useState("");
  const [photo, setPhoto] = useState<File | null>(null);
  const [pt, setPt] = useState<[number, number] | null>(params.get("lat") ? [Number(params.get("lon")), Number(params.get("lat"))] : null);
  const [errs, setErrs] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [out, setOut] = useState<Out | null>(null);
  const [busy, setBusy] = useState(false);

  if (!user) return <div className="page"><h1>{t("complain.title")}</h1><p>{t("complain.needAccount")} <Link to="/signin?next=/complain">{t("auth.signin")}</Link></p></div>;
  if (!user.email_verified) return <div className="page"><h1>{t("complain.title")}</h1><p>{t("auth.unverified")} <Link to="/account">{t("nav.account")}</Link></p></div>;

  const locate = () => navigator.geolocation?.getCurrentPosition((p) => setPt([p.coords.longitude, p.coords.latitude]), () => setError("Location permission was denied. Tap the map instead."));
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const er: Record<string, string> = {};
    if (!pt) er.location = "Tap the map or use your location.";
    if (desc.trim().length < 10) er.description = "Describe what you hear in a sentence or two (at least 10 characters).";
    if (photo && photo.size > 5e6) er.photo = "Photo must be under 5 MB.";
    setErrs(er); if (Object.keys(er).length || !pt) return;
    const fd = new FormData();
    fd.append("category", cat); fd.append("lat", String(pt[1])); fd.append("lon", String(pt[0]));
    fd.append("occurred_at", new Date(when).toISOString()); fd.append("description", desc);
    if (photo) fd.append("photo", photo);
    setBusy(true); setError(null);
    try { setOut(await post<Out>("/complaints", fd)); }
    catch (x) { if (x instanceof ApiError && Object.keys(x.fields).length) setErrs(x.fields); else setError((x as Error).message); }
    finally { setBusy(false); }
  };

  if (out) return (
    <div className="page"><h1>{t("complain.filed")}</h1>
      <p>Case <strong className="mono">{out.case_ref}</strong> · {t(`status.${out.case_status}`)}</p>
      {out.joined_existing_case && <p>{t("complain.joined", { n: out.others_reporting })}</p>}
      <p className="small muted">The city's noise cell sees this case. You'll find its status under <Link to="/account">{t("nav.account")}</Link>.</p>
    </div>);

  return (
    <div className="page">
      <div className="split">
        <form onSubmit={submit} noValidate style={{ display: "grid", gap: 16 }}>
          <h1>{t("complain.title")}</h1>
          <fieldset><legend>{t("complain.category")}</legend>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
              {CATS.map((c) => <label key={c} className="chip"><input type="radio" name="cat" value={c} checked={cat === c} onChange={() => setCat(c)} /> {t(`cat.${c}`)}</label>)}
            </div></fieldset>
          <Field id="when" label={t("complain.when")}><input id="when" type="datetime-local" value={when} max={localNow()} onChange={(e) => setWhen(e.target.value)} /></Field>
          <Field id="desc" label={t("complain.description")} error={errs.description}>
            <textarea id="desc" rows={4} value={desc} onChange={(e) => setDesc(e.target.value)} placeholder="Temple loudspeaker from 5:00 to 6:30 every morning, audible with windows shut." /></Field>
          <Field id="photo" label={t("complain.photo")} error={errs.photo}>
            <input id="photo" type="file" accept="image/jpeg,image/png,image/webp" onChange={(e) => setPhoto(e.target.files?.[0] ?? null)} /></Field>
          <div className="field"><span>{t("complain.location")}</span>
            <span className="mono small">{pt ? `${pt[1].toFixed(5)}, ${pt[0].toFixed(5)}` : "—"}</span>
            <button type="button" className="btn secondary" onClick={locate}><Icon name="locate" />{t("complain.useLocation")}</button>
            {errs.location && <span className="error" role="alert">{errs.location}</span>}</div>
          {error && <ErrorState message={error} />}
          <button className="btn" disabled={busy}><Icon name="megaphone" />{t("complain.submit")}</button>
        </form>
        <div style={{ position: "relative", height: 460, border: "1px solid var(--rule)" }}>
          <NoiseMap city={city.id} bbox={city.bbox} band="night" dark={dark} layers={{ contours: true, cases: true }}
            pins={pt ? [{ lon: pt[0], lat: pt[1], label: "" }] : []} onPick={(lon, lat) => setPt([lon, lat])} label="Complaint location" />
        </div>
      </div>
    </div>
  );
}
