import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Navigate } from "react-router-dom";
import { atLeast, useAuth, type Role } from "../auth";
import { Empty, ErrorState, Segmented, Skeleton, useToast } from "../components/ui";
import { patch } from "../lib/api";
import { errorText } from "../lib/errors";
import { useFetch } from "../lib/useFetch";

interface AUser { id: string; email: string; display_name: string; role: Role; organisation: string | null; email_verified: boolean }
interface Req { at: string; user: AUser; organisation: string; designation: string; note: string | null; email_domain: string }
interface Audit { id: number; at: string; actor_id: string | null; action: string; target_type: string | null; target_id: string | null; meta?: unknown }
const ROLES: Role[] = ["citizen", "contributor", "official", "admin"];

export default function AdminPage() {
  const { t } = useTranslation();
  const { user, ready } = useAuth();
  const toast = useToast();
  const [tab, setTab] = useState<"users" | "requests" | "audit">("users");
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  // Search after a short pause in typing, not on every key press.
  useEffect(() => { const id = setTimeout(() => setQuery(q.trim()), 300); return () => clearTimeout(id); }, [q]);
  const ok = atLeast(user, "admin");
  const users = useFetch<AUser[]>(ok && tab === "users" ? `/admin/users?q=${encodeURIComponent(query)}` : null);
  const reqs = useFetch<Req[]>(ok && tab === "requests" ? "/admin/official-requests" : null);
  const audit = useFetch<Audit[]>(ok && tab === "audit" ? "/admin/audit?limit=200" : null);
  if (!ready) return <div className="page"><Skeleton /></div>;
  // Signed out: sign in first (like /account and /dashboard). Signed in without the role: say so.
  if (!user) return <Navigate to="/signin?next=/admin" replace />;
  if (!ok) return <div className="page narrow"><h1>{t("admin.title")}</h1><ErrorState message={t("errors.noAccess")} /></div>;

  const setRole = async (u: { id: string }, role: Role, organisation?: string) => {
    try { await patch(`/admin/users/${u.id}`, { role, organisation }); toast(t("admin.roleSet", { role: t(`role.${role}`) })); users.reload(); reqs.reload(); }
    catch (e) { toast(errorText(e, t)); }
  };
  return (
    <div className="page wide">
      <h1>{t("admin.title")}</h1>
      <Segmented label={t("admin.section")} value={tab} onChange={setTab} options={[{ value: "users", label: t("admin.users") }, { value: "requests", label: t("admin.requests") }, { value: "audit", label: t("admin.audit") }]} />
      {tab === "users" && <section>
        <input type="search" aria-label={t("admin.searchUsers")} placeholder={t("admin.searchPlaceholder")} value={q} onChange={(e) => setQ(e.target.value)} style={{ margin: "16px 0", maxWidth: "100%" }} />
        {users.loading ? <Skeleton lines={6} /> : users.error ? <ErrorState message={users.error} onRetry={users.reload} /> : !users.data?.length ? <Empty title={t("admin.noUsers")} /> : (
          <div className="table-wrap"><table className="data"><thead><tr><th scope="col">{t("admin.name")}</th><th scope="col">{t("auth.email")}</th><th scope="col">{t("admin.verified")}</th><th scope="col">{t("admin.role")}</th></tr></thead>
            <tbody>{users.data.map((u) => <tr key={u.id}><td>{u.display_name}</td><td className="mono">{u.email}</td><td>{u.email_verified ? t("admin.yes") : t("admin.no")}</td>
              <td><select aria-label={t("admin.roleFor", { name: u.display_name })} value={u.role} disabled={u.id === user?.id} onChange={(e) => void setRole(u, e.target.value as Role)}>
                {ROLES.map((r) => <option key={r} value={r}>{t(`role.${r}`)}</option>)}</select></td></tr>)}</tbody></table></div>)}
      </section>}
      {tab === "requests" && <section>
        {reqs.loading ? <Skeleton /> : reqs.error ? <ErrorState message={reqs.error} onRetry={reqs.reload} /> : !reqs.data?.length ? <Empty title={t("admin.noRequests")} icon="check" /> : (
          <ul className="list">{reqs.data.map((r) => <li key={`${r.user.id}-${r.at}`}><span><strong>{r.organisation}</strong> · {r.designation} <span className="mono small">{r.user.email}</span><br /><span className="small muted">{r.note}</span></span>
            <button className="btn" onClick={() => void setRole(r.user, "official", r.organisation)}>{t("admin.approve")}</button></li>)}</ul>)}
      </section>}
      {tab === "audit" && <section>
        {audit.loading ? <Skeleton lines={8} /> : audit.error ? <ErrorState message={audit.error} onRetry={audit.reload} /> : !audit.data?.length ? <Empty title={t("admin.noAudit")} /> : (
          <div className="table-wrap"><table className="data"><thead><tr><th scope="col">{t("admin.when")}</th><th scope="col">{t("admin.actor")}</th><th scope="col">{t("admin.action")}</th><th scope="col">{t("admin.target")}</th></tr></thead>
            <tbody>{audit.data.map((a) => <tr key={a.id}><td className="mono">{a.at.slice(0, 19).replace("T", " ")}</td><td className="mono">{a.actor_id ?? t("admin.system")}</td><td>{a.action}</td><td className="mono">{a.target_type ? `${a.target_type}:${a.target_id ?? ""}` : ""}</td></tr>)}</tbody></table></div>)}
      </section>}
    </div>
  );
}
