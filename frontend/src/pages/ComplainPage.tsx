import { useCallback, useContext, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useSearchParams } from "react-router-dom";
import { useAuth } from "../auth";
import { AddressInput } from "../components/AddressInput";
import { Icon } from "../components/Icon";
import { ErrorState, Field, Skeleton } from "../components/ui";
import { ApiError, post } from "../lib/api";
import { ThemeCtx, useCity } from "../lib/city";
import { CATS, checkWhen, cityAt, localInput, MAX_AGE_DAYS, MAX_PHOTO_BYTES, MIN_DESCRIPTION, type Category } from "../lib/complain";
import { errorText, fieldTexts } from "../lib/errors";
import { inIndia, reverseName, type GeoPlace } from "../lib/geo";
import { NoiseMap } from "../map/NoiseMap";

interface Out { case_ref: string; case_status: string; joined_existing_case: boolean; duplicate: boolean; others_reporting: number }

const coords = (lat: number, lon: number) => `${lat.toFixed(4)}, ${lon.toFixed(4)}`;

export default function ComplainPage() {
  const { t } = useTranslation();
  const { user, ready } = useAuth();
  const { cities, city: chosenCity } = useCity();
  const dark = useContext(ThemeCtx);
  const [params] = useSearchParams();
  const [cat, setCat] = useState<Category>("loudspeaker");
  const [when, setWhen] = useState(() => localInput(new Date()));
  const [desc, setDesc] = useState("");
  const [photo, setPhoto] = useState<File | null>(null);
  const [place, setPlace] = useState<GeoPlace | null>(null);
  const [errs, setErrs] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [out, setOut] = useState<Out | null>(null);
  const [busy, setBusy] = useState(false);

  /** Set a point at once (as coordinates), then replace the label with a readable name when it arrives. */
  const setPoint = useCallback((lat: number, lon: number) => {
    setPlace({ lat, lon, label: coords(lat, lon) });
    setErrs((e) => ({ ...e, location: "" }));
    void reverseName(lat, lon).then((label) => setPlace((p) => (p && p.lat === lat && p.lon === lon ? { ...p, label } : p)));
  }, []);

  // A link from the map or a report can carry ?lat&lon: start from that point.
  const qLat = params.get("lat"), qLon = params.get("lon");
  useEffect(() => {
    const lat = Number(qLat), lon = Number(qLon);
    if (qLat && qLon && Number.isFinite(lat) && Number.isFinite(lon)) setPoint(lat, lon);
  }, [qLat, qLon, setPoint]);

  if (!ready) return <div className="page"><Skeleton lines={6} /></div>;
  if (!user) return <div className="page"><h1>{t("complain.title")}</h1><p>{t("complain.needAccount")} <Link to="/signin?next=/complain">{t("auth.signin")}</Link></p></div>;
  if (!user.email_verified) return <div className="page"><h1>{t("complain.title")}</h1><p>{t("auth.unverified")} <Link to="/account">{t("nav.account")}</Link></p></div>;

  const city = place ? cityAt(cities, place.lat, place.lon) : null;
  const outsideIndia = !!place && !inIndia(place.lat, place.lon);
  const outsideCities = !!place && !outsideIndia && !city;
  const canFile = !place || !!city;

  const pick = (p: GeoPlace | null) => { setPlace(p); setErrs((e) => ({ ...e, location: "" })); };

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const er: Record<string, string> = {};
    if (!place) er.location = t("complain.needLocation");
    const w = checkWhen(when);
    if (w) er.occurred_at = t(`complain.${w}`, { n: MAX_AGE_DAYS });
    if (desc.trim().length < MIN_DESCRIPTION) er.description = t("complain.needDescription");
    if (photo && photo.size > MAX_PHOTO_BYTES) er.photo = t("complain.photoTooBig");
    setErrs(er);
    if (Object.values(er).some(Boolean) || !place || !city) return;
    const fd = new FormData();
    fd.append("category", cat); fd.append("lat", String(place.lat)); fd.append("lon", String(place.lon));
    fd.append("occurred_at", new Date(when).toISOString()); fd.append("description", desc.trim());
    if (photo) fd.append("photo", photo);
    setBusy(true); setError(null);
    try { setOut(await post<Out>("/complaints", fd)); }
    catch (x) { if (x instanceof ApiError && Object.keys(x.fields).length) setErrs(fieldTexts(x.fields, t)); else setError(errorText(x, t)); }
    finally { setBusy(false); }
  };

  const again = () => { setOut(null); setDesc(""); setPhoto(null); setErrs({}); setError(null); setWhen(localInput(new Date())); };

  if (out) return (
    <div className="page"><h1>{t("complain.filed")}</h1>
      <p role="status">{out.joined_existing_case
        ? t("complain.joined", { ref: out.case_ref, count: out.others_reporting })
        : t("complain.opened", { ref: out.case_ref })}</p>
      <p>{t("complain.caseStatus")}: <strong>{t(`status.${out.case_status}`)}</strong></p>
      {out.duplicate && <p className="small">{t("complain.duplicate")}</p>}
      <p className="small muted">{t("complain.whoSees")} <Link to="/account">{t("nav.account")}</Link></p>
      <button type="button" className="btn secondary" onClick={again}>{t("complain.another")}</button>
    </div>);

  const minWhen = localInput(new Date(Date.now() - (MAX_AGE_DAYS * 86_400_000 - 60_000)));
  const mapCity = city ?? chosenCity;
  const otherFields = Object.entries(errs).filter(([k, v]) => v && !["location", "occurred_at", "description", "photo"].includes(k));
  return (
    <div className="page">
      <div className="split">
        <div style={{ display: "grid", gap: 16, minWidth: 0 }}>
          <h1>{t("complain.title")}</h1>
          <p className="small">{t("complain.lead")}</p>
          <div className="field">
            <AddressInput label={t("complain.where")} value={place} onChange={pick} />
            <span className="small muted">{t("complain.coverage", { cities: cities.map((c) => c.name).join(", ") })}</span>
            {errs.location && <span className="error" role="alert">{errs.location}</span>}
          </div>
          {outsideIndia && <div className="card" role="alert"><p style={{ margin: 0 }}><Icon name="warn" /> {t("complain.outsideIndia")}</p></div>}
          {outsideCities && place && (
            <section className="card" aria-labelledby="oc-title">
              <h2 id="oc-title" className="wrap-any" style={{ marginTop: 0 }}>{t("complain.outsideTitle", { place: place.label })}</h2>
              <p>{t("complain.outsideBody")}</p>
              <p className="small">{t("complain.outsideHelp")}</p>
              <p style={{ display: "flex", gap: 8, flexWrap: "wrap", margin: 0 }}>
                <Link className="btn secondary" to={`/report?lat=${place.lat.toFixed(5)}&lon=${place.lon.toFixed(5)}`}><Icon name="locate" />{t("complain.checkHere")}</Link>
                <Link className="btn secondary" to="/record"><Icon name="mic" />{t("complain.recordIt")}</Link>
              </p>
            </section>
          )}
          {canFile && <form onSubmit={submit} noValidate style={{ display: "grid", gap: 16 }} aria-label={t("complain.title")}>
            <fieldset><legend>{t("complain.category")}</legend>
              <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                {CATS.map((c) => <label key={c} className="chip"><input type="radio" name="cat" value={c} checked={cat === c} onChange={() => setCat(c)} /> {t(`cat.${c}`)}</label>)}
              </div></fieldset>
            <Field id="when" label={t("complain.when")} hint={t("complain.whenHint", { n: MAX_AGE_DAYS })} error={errs.occurred_at}>
              <input id="when" type="datetime-local" value={when} min={minWhen} max={localInput(new Date())} onChange={(e) => setWhen(e.target.value)}
                aria-invalid={!!errs.occurred_at} aria-describedby={errs.occurred_at ? "when-hint when-err" : "when-hint"} /></Field>
            <Field id="desc" label={t("complain.description")} hint={t("complain.descriptionHint", { n: MIN_DESCRIPTION })} error={errs.description}>
              <textarea id="desc" rows={4} maxLength={1000} value={desc} onChange={(e) => setDesc(e.target.value)} placeholder={t("complain.descriptionPlaceholder")}
                aria-invalid={!!errs.description} aria-describedby={errs.description ? "desc-hint desc-err" : "desc-hint"} /></Field>
            <Field id="photo" label={t("complain.photo")} hint={t("complain.photoHint")} error={errs.photo}>
              <input id="photo" type="file" accept="image/jpeg,image/png,image/webp" onChange={(e) => setPhoto(e.target.files?.[0] ?? null)}
                aria-describedby={errs.photo ? "photo-hint photo-err" : "photo-hint"} /></Field>
            {otherFields.map(([k, v]) => <p key={k} className="error" role="alert">{v}</p>)}
            {error && <ErrorState message={error} />}
            <button className="btn" disabled={busy}><Icon name="megaphone" />{busy ? t("complain.sending") : t("complain.submit")}</button>
          </form>}
        </div>
        {!outsideCities && !outsideIndia && mapCity && (
          <div style={{ minWidth: 0 }}>
            <p className="small muted" style={{ marginTop: 0 }}>{t("complain.mapHint", { city: mapCity.name })}</p>
            <div style={{ position: "relative", height: 420, border: "1px solid var(--rule)" }}>
              <NoiseMap key={mapCity.id} city={mapCity.id} bbox={mapCity.bbox} band="night" dark={dark} layers={{ contours: true, cases: true }}
                pins={place ? [{ lon: place.lon, lat: place.lat, label: place.label }] : []} onPick={(lon, lat) => setPoint(lat, lon)} label={t("complain.mapLabel")} />
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
