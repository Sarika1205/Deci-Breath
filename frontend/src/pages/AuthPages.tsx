import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useAuth, type User } from "../auth";
import { Icon } from "../components/Icon";
import { ErrorState, Field } from "../components/ui";
import { api, ApiError, post } from "../lib/api";
import { errorText, fieldTexts, safeNext } from "../lib/errors";

type Mode = "signin" | "register" | "verify" | "forgot" | "reset";
const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
const SHOWN = ["email", "password", "name", "display_name"];

export default function AuthPages({ mode }: { mode: Mode }) {
  const { t } = useTranslation();
  const { setUser } = useAuth();
  const nav = useNavigate();
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const next = safeNext(params.get("next"));
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [errs, setErrs] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(params.get("error") === "google" ? t("auth.googleFailed") : null);
  const [done, setDone] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [google, setGoogle] = useState(false);
  // A verification token works once; React's development double-run must not spend it twice.
  const verifying = useRef<string | null>(null);

  // The same component serves every mode: clear what the previous mode left behind.
  useEffect(() => { setErrs({}); setDone(null); setError(params.get("error") === "google" ? t("auth.googleFailed") : null); }, [mode]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { api<{ google: boolean }>("/auth/providers").then((p) => setGoogle(p.google)).catch(() => setGoogle(false)); }, []);
  useEffect(() => {
    if (mode !== "verify") return;
    if (!token) { setError(t("auth.missingToken")); return; }
    if (verifying.current === token) return;
    verifying.current = token;
    post<User>("/auth/verify", { token }).then((u) => { setUser(u); setDone(t("auth.verified")); })
      // A mangled or truncated token fails validation (422) before it is looked up: say what that means.
      .catch((e: unknown) => setError(e instanceof ApiError && e.status === 422 ? t("auth.verifyBadLink") : errorText(e, t)));
  }, [mode, token, setUser, t]);

  const validate = () => {
    const e: Record<string, string> = {};
    if (mode !== "reset") { if (!email.trim()) e.email = t("auth.needEmail"); else if (!EMAIL.test(email.trim())) e.email = t("auth.badEmail"); }
    if (mode !== "forgot") { if (!password) e.password = t("auth.needPassword"); else if (mode !== "signin" && password.length < 10) e.password = t("auth.pwRule"); }
    if (mode === "register" && !name.trim()) e.name = t("auth.needName");
    setErrs(e);
    return Object.keys(e).length === 0;
  };

  const submit = async (ev: React.FormEvent) => {
    ev.preventDefault();
    setError(null);
    if (!validate()) return;
    setBusy(true);
    const mail = email.trim();
    try {
      if (mode === "signin") { setUser(await post<User>("/auth/login", { email: mail, password })); nav(next); }
      else if (mode === "register") { setUser(await post<User>("/auth/register", { email: mail, password, display_name: name.trim(), locale: "en" })); setDone(t("auth.unverified")); }
      else if (mode === "forgot") { await post("/auth/password/forgot", { email: mail }); setDone(t("auth.sent")); }
      else if (mode === "reset") { await post("/auth/password/reset", { token, password }); setDone(t("auth.pwChanged")); }
    } catch (e) {
      // Field messages go next to their field; one for a field this form doesn't show goes on top.
      if (e instanceof ApiError && Object.keys(e.fields).some((k) => SHOWN.includes(k))) setErrs(fieldTexts(e.fields, t));
      else setError(errorText(e, t));
    } finally { setBusy(false); }
  };

  const title = { signin: t("auth.signinTitle"), register: t("auth.registerTitle"), verify: error ? t("auth.verifyFailedTitle") : done ? t("auth.verifiedTitle") : t("auth.verifyTitle"), forgot: t("auth.forgotTitle"), reset: t("auth.resetTitle") }[mode];
  const noToken = mode === "reset" && !token;
  return (
    <div className="page narrow" style={{ maxWidth: 440 }}>
      <h1>{title}</h1>
      {error && <ErrorState message={error} />}
      {noToken && <ErrorState message={t("auth.missingToken")} />}
      {done && <p role="status"><Icon name="check" /> {done}{" "}
        {/* Confirming the email signs you in, so offer the next useful step instead of "Sign in". */}
        {mode === "verify" ? <Link to="/complain">{t("nav.complain")}</Link> : mode !== "register" && <Link to="/signin">{t("auth.signin")}</Link>}</p>}
      {mode === "register" && done && <p><Link to="/">{t("app.backToMap")}</Link></p>}
      {mode !== "verify" && !done && !noToken && (
        // required/minLength describe the fields to assistive tech; noValidate keeps our own translated messages.
        <form onSubmit={submit} noValidate style={{ display: "grid", gap: 16 }}>
          {mode === "register" && <Field id="name" label={t("auth.name")} error={errs.name ?? errs.display_name}>
            <input id="name" value={name} required maxLength={80} onChange={(e) => setName(e.target.value)} autoComplete="name" aria-invalid={!!(errs.name ?? errs.display_name)} /></Field>}
          {mode !== "reset" && <Field id="email" label={t("auth.email")} error={errs.email}>
            <input id="email" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" inputMode="email" autoCapitalize="none" aria-invalid={!!errs.email} /></Field>}
          {mode !== "forgot" && <Field id="password" label={t("auth.password")} hint={mode === "signin" ? undefined : t("auth.pwRule")} error={errs.password}>
            <input id="password" type="password" required minLength={mode === "signin" ? undefined : 10} value={password} onChange={(e) => setPassword(e.target.value)}
              autoComplete={mode === "signin" ? "current-password" : "new-password"} aria-invalid={!!errs.password}
              aria-describedby={mode === "signin" ? undefined : "password-hint"} /></Field>}
          <button className="btn" disabled={busy}>{mode === "signin" ? t("auth.signin") : mode === "register" ? t("auth.register") : mode === "forgot" ? t("auth.sendLink") : t("auth.resetTitle")}</button>
          {google && (mode === "signin" || mode === "register") && <a className="btn secondary" href="/api/v1/auth/google/start"><Icon name="globe" />{t("auth.google")}</a>}
          {mode === "signin" && <p className="small"><Link to="/forgot">{t("auth.forgot")}</Link> · <Link to={next === "/" ? "/register" : `/register?next=${encodeURIComponent(next)}`}>{t("auth.noAccount")}</Link></p>}
          {mode === "register" && <p className="small"><Link to={next === "/" ? "/signin" : `/signin?next=${encodeURIComponent(next)}`}>{t("auth.haveAccount")}</Link></p>}
        </form>
      )}
    </div>
  );
}
