import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useAuth, type User } from "../auth";
import { Icon } from "../components/Icon";
import { ErrorState, Field } from "../components/ui";
import { api, ApiError, post } from "../lib/api";

type Mode = "signin" | "register" | "verify" | "forgot" | "reset";
const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

export default function AuthPages({ mode }: { mode: Mode }) {
  const { t, i18n } = useTranslation();
  const { setUser } = useAuth();
  const nav = useNavigate();
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [errs, setErrs] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [google, setGoogle] = useState(false);

  useEffect(() => { api<{ google: boolean }>("/auth/providers").then((p) => setGoogle(p.google)).catch(() => setGoogle(false)); }, []);
  useEffect(() => {
    if (mode !== "verify") return;
    if (!token) { setError("This link is missing its token. Open the link from your email again."); return; }
    post<User>("/auth/verify", { token }).then((u) => { setUser(u); setDone(t("auth.verified")); }).catch((e: Error) => setError(e.message));
  }, [mode, token, setUser, t]);

  const validate = () => {
    const e: Record<string, string> = {};
    if (mode !== "reset") { if (!email.trim()) e.email = t("auth.needEmail"); else if (!EMAIL.test(email)) e.email = "That doesn't look like an email address."; }
    if (mode !== "forgot") { if (!password) e.password = t("auth.needPassword"); else if (mode !== "signin" && password.length < 10) e.password = t("auth.pwRule"); }
    if (mode === "register" && !name.trim()) e.name = "Tell us what to call you.";
    setErrs(e);
    return Object.keys(e).length === 0;
  };

  const submit = async (ev: React.FormEvent) => {
    ev.preventDefault();
    setError(null);
    if (!validate()) return;
    setBusy(true);
    try {
      if (mode === "signin") { setUser(await post<User>("/auth/login", { email, password })); nav(params.get("next") ?? "/"); }
      else if (mode === "register") { setUser(await post<User>("/auth/register", { email, password, display_name: name, locale: i18n.language })); setDone(t("auth.unverified")); }
      else if (mode === "forgot") { await post("/auth/password/forgot", { email }); setDone(t("auth.sent")); }
      else if (mode === "reset") { await post("/auth/password/reset", { token, password }); setDone("Password changed. Sign in with your new password."); }
    } catch (e) {
      if (e instanceof ApiError && Object.keys(e.fields).length) setErrs(e.fields);
      else setError((e as Error).message);
    } finally { setBusy(false); }
  };

  const title = { signin: t("auth.signinTitle"), register: t("auth.registerTitle"), verify: t("auth.verifyTitle"), forgot: t("auth.forgotTitle"), reset: t("auth.resetTitle") }[mode];
  return (
    <div className="page narrow" style={{ maxWidth: 440 }}>
      <h1>{title}</h1>
      {error && <ErrorState message={error} />}
      {done && <p role="status"><Icon name="check" /> {done} {mode !== "register" && <Link to="/signin">{t("auth.signin")}</Link>}</p>}
      {mode !== "verify" && !done && (
        <form onSubmit={submit} noValidate style={{ display: "grid", gap: 16 }}>
          {mode === "register" && <Field id="name" label={t("auth.name")} error={errs.name ?? errs.display_name}>
            <input id="name" value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" aria-invalid={!!errs.name} /></Field>}
          {mode !== "reset" && <Field id="email" label={t("auth.email")} error={errs.email}>
            <input id="email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" aria-invalid={!!errs.email} /></Field>}
          {mode !== "forgot" && <Field id="password" label={t("auth.password")} hint={mode === "signin" ? undefined : t("auth.pwRule")} error={errs.password}>
            <input id="password" type="password" value={password} onChange={(e) => setPassword(e.target.value)}
              autoComplete={mode === "signin" ? "current-password" : "new-password"} aria-invalid={!!errs.password} /></Field>}
          <button className="btn" disabled={busy}>{mode === "signin" ? t("auth.signin") : mode === "register" ? t("auth.register") : mode === "forgot" ? t("auth.sendLink") : t("auth.resetTitle")}</button>
          {google && (mode === "signin" || mode === "register") && <a className="btn secondary" href="/api/v1/auth/google/start"><Icon name="globe" />{t("auth.google")}</a>}
          {mode === "signin" && <p className="small"><Link to="/forgot">{t("auth.forgot")}</Link> · <Link to="/register">{t("auth.noAccount")}</Link></p>}
          {mode === "register" && <p className="small"><Link to="/signin">{t("auth.haveAccount")}</Link></p>}
        </form>
      )}
    </div>
  );
}
