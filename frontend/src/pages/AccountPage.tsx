import { NAME } from "../brand";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, Navigate } from "react-router-dom";
import { atLeast, useAuth, type User } from "../auth";
import { Icon } from "../components/Icon";
import { Empty, ErrorState, Field, Skeleton, useToast } from "../components/ui";
import { del, patch, post } from "../lib/api";
import { useFetch } from "../lib/useFetch";

interface Key { id: string; name: string; prefix: string; created_at: string; last_used_at: string | null }
interface Complaint { id: string; case_ref: string | null; case_status: string | null; category: string; occurred_at: string }

export default function AccountPage() {
  const { t } = useTranslation();
  const { user, ready, setUser, signOut } = useAuth();
  const toast = useToast();
  const [name, setName] = useState(user?.display_name ?? "");
  const [ack, setAck] = useState({ a: false, b: false });
  const [org, setOrg] = useState({ organisation: "", designation: "", note: "" });
  const [keyName, setKeyName] = useState("");
  const [newKey, setNewKey] = useState<string | null>(null);
  const [delPw, setDelPw] = useState("");
  const [delConfirm, setDelConfirm] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const keys = useFetch<Key[]>(user ? "/me/api-keys" : null);
  const mine = useFetch<Complaint[]>(user ? "/complaints/mine" : null);

  if (!ready) return <div className="page"><Skeleton lines={6} /></div>;
  if (!user) return <Navigate to="/signin?next=/account" replace />;
  const run = async (f: () => Promise<unknown>, ok: string) => { setErr(null); try { await f(); toast(ok); } catch (e) { setErr((e as Error).message); } };

  return (
    <div className="page" style={{ maxWidth: 760 }}>
      <span className="eyebrow">{user.role}</span>
      <h1 className="wrap-any">{user.display_name}</h1>
      {err && <ErrorState message={err} />}
      {!user.email_verified && <p role="note"><Icon name="warn" /> {t("auth.unverified")}{" "}
        <button className="btn ghost" onClick={() => run(() => post("/auth/verify/resend"), t("auth.sent"))}>{t("auth.resend")}</button></p>}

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
        <h2>Profile</h2>
        <Field id="dn" label={t("auth.name")}><input id="dn" value={name} onChange={(e) => setName(e.target.value)} /></Field>
        <p className="small muted wrap-any">{user.email}</p>
        <button className="btn" onClick={() => run(async () => setUser(await patch<User>("/me", { display_name: name })), "Saved.")}>Save</button>
      </section>

      {user.role === "citizen" && <section className="card">
        <h2>{t("record.becomeContributor")}</h2>
        <p className="small">Contributors can add phone measurements to the map. Your readings are labelled crowd-sourced and weighted below official stations.</p>
        <label><input type="checkbox" checked={ack.a} onChange={(e) => setAck({ ...ack, a: e.target.checked })} /> I understand my phone microphone is uncalibrated (±5 dB).</label><br />
        <label><input type="checkbox" checked={ack.b} onChange={(e) => setAck({ ...ack, b: e.target.checked })} /> I agree that locations are rounded to about 100 m before storage.</label><br />
        <button className="btn" disabled={!ack.a || !ack.b || !user.email_verified}
          onClick={() => run(async () => setUser(await post<User>("/me/contributor", { understands_uncalibrated: true, agrees_location_fuzzing: true })), "You're a contributor now.")}>Opt in</button>
      </section>}

      {!atLeast(user, "official") && <section className="card">
        <h2>Request official access</h2>
        <p className="small">For pollution control board, municipal and police staff. An administrator verifies each request.</p>
        <Field id="org" label="Organisation"><input id="org" value={org.organisation} onChange={(e) => setOrg({ ...org, organisation: e.target.value })} placeholder="Tamil Nadu Pollution Control Board" /></Field>
        <Field id="des" label="Designation"><input id="des" value={org.designation} onChange={(e) => setOrg({ ...org, designation: e.target.value })} /></Field>
        <Field id="note" label="Note (optional)"><textarea id="note" rows={2} value={org.note} onChange={(e) => setOrg({ ...org, note: e.target.value })} /></Field>
        <button className="btn secondary" disabled={!org.organisation || !org.designation} onClick={() => run(() => post("/me/official-request", org), "Request sent.")}>Send request</button>
      </section>}

      <section className="card">
        <h2><Icon name="key" /> API keys</h2>
        {keys.loading ? <Skeleton /> : keys.data?.length ? (
          <ul className="list">{keys.data.map((k) => <li key={k.id}><span><strong>{k.name}</strong> <span className="mono">{k.prefix}…</span></span>
            <button className="btn ghost" style={{ flexShrink: 0 }} aria-label={`Revoke ${k.name}`} onClick={() => run(async () => { await del(`/me/api-keys/${k.id}`); keys.reload(); }, "Key revoked.")}><Icon name="trash" /></button></li>)}</ul>
        ) : <p className="small muted">No keys yet. Keys give read access to the open data API.</p>}
        {newKey && <p role="status">Copy this key now; it won't be shown again: <code className="mono secret">{newKey}</code></p>}
        <div style={{ display: "flex", gap: 8 }}>
          <input aria-label="Key name" style={{ minWidth: 0 }} value={keyName} onChange={(e) => setKeyName(e.target.value)} placeholder="Research notebook" />
          <button className="btn secondary" disabled={!keyName} onClick={() => run(async () => { const r = await post<{ key: string }>("/me/api-keys", { name: keyName }); setNewKey(r.key); setKeyName(""); keys.reload(); }, "Key created.")}>Create</button>
        </div>
      </section>

      <section className="card">
        <h2>My complaints</h2>
        {mine.loading ? <Skeleton /> : mine.data?.length ? (
          <ul className="list">{mine.data.map((c) => <li key={c.id}><span>{t(`cat.${c.category}`)} · {c.occurred_at.slice(0, 10)}</span>
            <span className="mono">{c.case_ref} {c.case_status && t(`status.${c.case_status}`)}</span></li>)}</ul>
        ) : <Empty title="No complaints yet"><Link to="/complain">{t("nav.complain")}</Link></Empty>}
      </section>

      <section className="card">
        <h2>Your data</h2>
        <a className="btn secondary" href="/api/v1/me/export" download><Icon name="download" />Download everything (JSON)</a>
        <button className="btn ghost" onClick={() => void signOut()}>{t("auth.signout")}</button>
        <h3 style={{ marginTop: 24 }}>Delete account</h3>
        <p className="small">Removes your profile, keys and contributions. Complaints stay attached to their case without your name.</p>
        <Field id="dpw" label={t("auth.password")}><input id="dpw" type="password" value={delPw} onChange={(e) => setDelPw(e.target.value)} autoComplete="current-password" /></Field>
        <Field id="dcf" label='Type "delete my account"'><input id="dcf" value={delConfirm} onChange={(e) => setDelConfirm(e.target.value)} /></Field>
        <button className="btn danger" disabled={delConfirm !== "delete my account" || !delPw}
          onClick={() => run(async () => { await del("/me", { password: delPw, confirm: delConfirm }); setUser(null); }, "Account deleted.")}><Icon name="trash" />Delete</button>
      </section>
    </div>
  );
}
