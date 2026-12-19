import { useState } from "react";
import { Navigate } from "react-router-dom";
import { atLeast, useAuth, type Role } from "../auth";
import { Empty, ErrorState, Segmented, Skeleton, useToast } from "../components/ui";
import { patch } from "../lib/api";
import { useFetch } from "../lib/useFetch";

interface AUser { id: string; email: string; display_name: string; role: Role; organisation: string | null; email_verified: boolean }
interface Req { at: string; user: AUser; organisation: string; designation: string; note: string | null; email_domain: string }
interface Audit { id: number; at: string; actor_id: string | null; action: string; target_type: string | null; target_id: string | null; meta?: unknown }
const ROLES: Role[] = ["citizen", "contributor", "official", "admin"];

export default function AdminPage() {
  const { user, ready } = useAuth();
  const toast = useToast();
  const [tab, setTab] = useState<"users" | "requests" | "audit">("users");
  const [q, setQ] = useState("");
  const ok = atLeast(user, "admin");
  const users = useFetch<AUser[]>(ok && tab === "users" ? `/admin/users?q=${encodeURIComponent(q)}` : null);
  const reqs = useFetch<Req[]>(ok && tab === "requests" ? "/admin/official-requests" : null);
  const audit = useFetch<Audit[]>(ok && tab === "audit" ? "/admin/audit?limit=200" : null);
  if (!ready) return <div className="page"><Skeleton /></div>;
  if (!ok) return <Navigate to="/" replace />;

  const setRole = async (u: { id: string }, role: Role, organisation?: string) => {
    try { await patch(`/admin/users/${u.id}`, { role, organisation }); toast(`Role set to ${role}.`); users.reload(); reqs.reload(); }
    catch (e) { toast((e as Error).message); }
  };
  return (
    <div className="page wide">
      <h1>Administration</h1>
      <Segmented label="Section" value={tab} onChange={setTab} options={[{ value: "users", label: "Users" }, { value: "requests", label: "Official requests" }, { value: "audit", label: "Audit log" }]} />
      {tab === "users" && <section>
        <input type="search" aria-label="Search users" placeholder="Search by email or name" value={q} onChange={(e) => setQ(e.target.value)} style={{ margin: "16px 0" }} />
        {users.loading ? <Skeleton lines={6} /> : users.error ? <ErrorState message={users.error} /> : (
          <table className="data"><thead><tr><th>Name</th><th>Email</th><th>Verified</th><th>Role</th></tr></thead>
            <tbody>{users.data?.map((u) => <tr key={u.id}><td>{u.display_name}</td><td className="mono">{u.email}</td><td>{u.email_verified ? "yes" : "no"}</td>
              <td><select aria-label={`Role for ${u.display_name}`} value={u.role} disabled={u.id === user?.id} onChange={(e) => setRole(u, e.target.value as Role)}>
                {ROLES.map((r) => <option key={r}>{r}</option>)}</select></td></tr>)}</tbody></table>)}
      </section>}
      {tab === "requests" && <section>
        {reqs.loading ? <Skeleton /> : !reqs.data?.length ? <Empty title="No pending requests" icon="check" /> : (
          <ul className="list">{reqs.data.map((r) => <li key={`${r.user.id}-${r.at}`}><span><strong>{r.organisation}</strong> · {r.designation} <span className="mono small">{r.user.email}</span><br /><span className="small muted">{r.note}</span></span>
            <button className="btn" onClick={() => setRole(r.user, "official", r.organisation)}>Approve</button></li>)}</ul>)}
      </section>}
      {tab === "audit" && <section>
        {audit.loading ? <Skeleton lines={8} /> : (
          <table className="data"><thead><tr><th>When</th><th>Actor</th><th>Action</th><th>Target</th></tr></thead>
            <tbody>{audit.data?.map((a) => <tr key={a.id}><td className="mono">{a.at.slice(0, 19).replace("T", " ")}</td><td className="mono">{a.actor_id ?? "system"}</td><td>{a.action}</td><td className="mono">{a.target_type ? `${a.target_type}:${a.target_id ?? ""}` : ""}</td></tr>)}</tbody></table>)}
      </section>}
    </div>
  );
}
