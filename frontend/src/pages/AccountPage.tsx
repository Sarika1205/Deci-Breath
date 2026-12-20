import { NAME } from "../brand";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, Navigate } from "react-router-dom";
import { atLeast, useAuth, type User } from "../auth";
import { Icon } from "../components/Icon";
import { Empty, ErrorState, Field, Skeleton, useToast } from "../components/ui";
import { del, patch, post } from "../lib/api";
import { localStamp } from "../lib/dates";
import { errorText } from "../lib/errors";
import { useFetch } from "../lib/useFetch";

interface Key { id: number; name: string; prefix: string; created_at: string; last_used_at: string | null }
interface Complaint { id: string; case_ref: string | null; case_status: string | null; category: string; occurred_at: string }

/** The exact phrase the server requires (routes/me.py DeleteIn); kept in English so it matches in every language. */
const DELETE_PHRASE = "delete my account";

export default function AccountPage() {
  const { t, i18n } = useTranslation();
  const { user, ready, setUser, signOut } = useAuth();
  const toast = useToast();
  const [name, setName] = useState(user?.display_name ?? "");
  const [ack, setAck] = useState({ a: false, b: false });
  const [org, setOrg] = useState({ organisation: "", designation: "", note: "" });
  const [orgSent, setOrgSent] = useState(false);
  const [keyName, setKeyName] = useState("");
  const [newKey, setNewKey] = useState<string | null>(null);
  const [delPw, setDelPw] = useState("");
  const [delConfirm, setDelConfirm] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const keys = useFetch<Key[]>(user ? "/me/api-keys" : null);
  const mine = useFetch<Complaint[]>(user?.email_verified ? "/complaints/mine" : null);
  // The page can mount before the session has loaded: fill the name field once it has.
  useEffect(() => { if (user) setName(user.display_name); }, [user]);

  if (!ready) return <div className="page"><Skeleton lines={6} /></div>;
  if (!user) return <Navigate to="/signin?next=/account" replace />;
  const run = async (f: () => Promise<unknown>, ok: string) => {
    setErr(null); setBusy(true);
    try { await f(); toast(ok); } catch (e) { setErr(errorText(e, t)); } finally { setBusy(false); }
  };
  // Accounts made with Google have no password; the server then only needs the typed phrase.
  const needsPassword = user.has_password !== false;

  return (
    <div className="page" style={{ maxWidth: 760 }}>
      <span className="eyebrow">{t(`role.${user.role}`)}</span>
      <h1 className="wrap-any">{user.display_name}</h1>
      {err && <ErrorState message={err} />}
      {!user.email_verified && <p role="note"><Icon name="warn" /> {t("auth.unverified")}{" "}
        <button className="btn ghost" disabled={busy} onClick={() => run(() => post("/auth/verify/resend"), t("account.linkSent"))}>{t("auth.resend")}</button></p>}

      {/* The phone bottom bar only fits the five core tools; the rest of the app is reached from here. */}
      <nav className="card mobile-only" aria-label={t("nav.more", { name: NAME })}>
        <h2>{t("nav.more", { name: NAME })}</h2>
        <ul className="list">
          <li><Link to="/routes"><Icon name="route" /> {t("nav.routes")}</Link></li>
          {atLeast(user, "official") && <li><Link to="/dashboard"><Icon name="ledger" /> {t("nav.dashboard")}</Link></li>}
          {atLeast(user, "admin") && <li><Link to="/admin"><Icon name="shield" /> {t("nav.admin")}</Link></li>}
          <li><Link to="/sources"><Icon name="source" /> {t("nav.sources")}</Link></li>
        </ul>
      </nav>

      <section className="card">
        <h2>{t("account.profile")}</h2>
        <Field id="dn" label={t("auth.name")}><input id="dn" value={name} maxLength={80} autoComplete="name" onChange={(e) => setName(e.target.value)} /></Field>
        <p className="small muted wrap-any">{user.email}</p>
        <button className="btn" disabled={busy || !name.trim() || name.trim() === user.display_name}
          onClick={() => run(async () => setUser(await patch<User>("/me", { display_name: name.trim() })), t("account.saved"))}>{t("common.save")}</button>
      </section>

      {user.role === "citizen" && <section className="card">
        <h2>{t("record.becomeContributor")}</h2>
        <p className="small">{t("account.contributorBody")}</p>
        <label className="check"><input type="checkbox" checked={ack.a} onChange={(e) => setAck({ ...ack, a: e.target.checked })} /> {t("account.ackUncalibrated")}</label>
        <label className="check"><input type="checkbox" checked={ack.b} onChange={(e) => setAck({ ...ack, b: e.target.checked })} /> {t("account.ackFuzzing")}</label>
        {!user.email_verified && <p className="small muted">{t("account.verifyFirst")}</p>}
        <button className="btn" disabled={busy || !ack.a || !ack.b || !user.email_verified}
          onClick={() => run(async () => setUser(await post<User>("/me/contributor", { understands_uncalibrated: true, agrees_location_fuzzing: true })), t("account.nowContributor"))}>{t("account.optIn")}</button>
      </section>}

      {!atLeast(user, "official") && <section className="card">
        <h2>{t("account.officialTitle")}</h2>
        <p className="small">{t("account.officialBody")}</p>
        {orgSent ? <p role="status"><Icon name="check" /> {t("account.requestSent")}</p> : <>
          <Field id="org" label={t("account.organisation")}><input id="org" maxLength={160} value={org.organisation} onChange={(e) => setOrg({ ...org, organisation: e.target.value })} placeholder={t("account.organisationPlaceholder")} /></Field>
          <Field id="des" label={t("account.designation")}><input id="des" maxLength={120} value={org.designation} onChange={(e) => setOrg({ ...org, designation: e.target.value })} /></Field>
          <Field id="note" label={t("account.noteOptional")}><textarea id="note" rows={2} maxLength={600} value={org.note} onChange={(e) => setOrg({ ...org, note: e.target.value })} /></Field>
          {!user.email_verified && <p className="small muted">{t("account.verifyFirst")}</p>}
          <button className="btn secondary" disabled={busy || org.organisation.trim().length < 3 || org.designation.trim().length < 2 || !user.email_verified}
            onClick={() => run(async () => { await post("/me/official-request", org); setOrgSent(true); }, t("account.requestSent"))}>{t("account.sendRequest")}</button>
        </>}
      </section>}

      <section className="card">
        <h2><Icon name="key" /> {t("account.keysTitle")}</h2>
        {keys.loading ? <Skeleton /> : keys.error ? <ErrorState message={keys.error} onRetry={keys.reload} /> : keys.data?.length ? (
          <ul className="list">{keys.data.map((k) => <li key={k.id}><span><strong>{k.name}</strong> <span className="mono">{k.prefix}…</span></span>
            <button className="btn ghost" style={{ flexShrink: 0 }} disabled={busy} aria-label={t("account.revoke", { name: k.name })} onClick={() => run(async () => { await del(`/me/api-keys/${k.id}`); keys.reload(); }, t("account.keyRevoked"))}><Icon name="trash" /></button></li>)}</ul>
        ) : <p className="small muted">{t("account.noKeys")}</p>}
        {newKey && <p role="status">{t("account.copyKey")} <code className="mono secret">{newKey}</code></p>}
        <form style={{ display: "flex", gap: 8, flexWrap: "wrap" }} onSubmit={(e) => { e.preventDefault(); if (keyName.trim()) void run(async () => { const r = await post<{ key: string }>("/me/api-keys", { name: keyName.trim() }); setNewKey(r.key); setKeyName(""); keys.reload(); }, t("account.keyCreated")); }}>
          <input aria-label={t("account.keyName")} style={{ minWidth: 0, flex: "1 1 10rem" }} maxLength={80} value={keyName} onChange={(e) => setKeyName(e.target.value)} placeholder={t("account.keyPlaceholder")} />
          <button className="btn secondary" disabled={busy || !keyName.trim()}>{t("account.create")}</button>
        </form>
      </section>

      <section className="card">
        <h2>{t("account.myComplaints")}</h2>
        {!user.email_verified ? <p className="small muted">{t("account.verifyFirst")}</p>
          : mine.loading ? <Skeleton /> : mine.error ? <ErrorState message={mine.error} onRetry={mine.reload} /> : mine.data?.length ? (
          <ul className="list">{mine.data.map((c) => <li key={c.id}><span>{t(`cat.${c.category}`)} · {localStamp(c.occurred_at, i18n.language, false)}</span>
            <span className="mono">{c.case_ref} {c.case_status && t(`status.${c.case_status}`)}</span></li>)}</ul>
        ) : <Empty title={t("account.noComplaints")}><Link to="/complain">{t("nav.complain")}</Link></Empty>}
      </section>

      <section className="card">
        <h2>{t("account.yourData")}</h2>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <a className="btn secondary" href="/api/v1/me/export" download><Icon name="download" />{t("account.download")}</a>
          <button className="btn ghost" onClick={() => void signOut()}>{t("auth.signout")}</button>
        </div>
        <h3 style={{ marginTop: 24 }}>{t("account.deleteTitle")}</h3>
        <p className="small">{t("account.deleteBody")}</p>
        {needsPassword && <Field id="dpw" label={t("auth.password")}><input id="dpw" type="password" value={delPw} onChange={(e) => setDelPw(e.target.value)} autoComplete="current-password" /></Field>}
        <Field id="dcf" label={t("account.typePhrase", { phrase: DELETE_PHRASE })}><input id="dcf" value={delConfirm} autoComplete="off" autoCapitalize="none" spellCheck={false} onChange={(e) => setDelConfirm(e.target.value)} /></Field>
        <button className="btn danger" disabled={busy || delConfirm.trim().toLowerCase() !== DELETE_PHRASE || (needsPassword && !delPw)}
          onClick={() => run(async () => { await del("/me", { password: needsPassword ? delPw : null, confirm: DELETE_PHRASE }); setUser(null); }, t("account.deleted"))}><Icon name="trash" />{t("account.delete")}</button>
      </section>
    </div>
  );
}
