import { lazy, Suspense, useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Navigate, NavLink, Route, Routes, useLocation, useSearchParams } from "react-router-dom";
import { atLeast, useAuth } from "./auth";
import { NAME, ASSETS } from "./brand";
import { Icon, type IconName } from "./components/Icon";
import { Onboarding } from "./components/Onboarding";
import { Settings } from "./components/Settings";
import { Skeleton } from "./components/ui";
import { ThemeCtx } from "./lib/city";
import { useTheme } from "./lib/theme";
import { documentTitle, titleKey } from "./lib/titles";

const MapPage = lazy(() => import("./pages/MapPage"));
const ReportPage = lazy(() => import("./pages/ReportPage"));
const RecordPage = lazy(() => import("./pages/RecordPage"));
const RoutesPage = lazy(() => import("./pages/RoutesPage"));
const ComplainPage = lazy(() => import("./pages/ComplainPage"));
const AuthPages = lazy(() => import("./pages/AuthPages"));
const AccountPage = lazy(() => import("./pages/AccountPage"));
const DashboardPage = lazy(() => import("./pages/DashboardPage"));
const AdminPage = lazy(() => import("./pages/AdminPage"));
const SourcesPage = lazy(() => import("./pages/SourcesPage"));
const DesignSystemPage = lazy(() => import("./pages/DesignSystemPage"));

export default function App() {
  const { t } = useTranslation();
  const [dark, toggleTheme] = useTheme();
  const { user } = useAuth();
  const { pathname } = useLocation();
  // Each page names itself in the tab and in history; the home page keeps the app's own title.
  useEffect(() => {
    const key = titleKey(pathname);
    document.title = documentTitle(key ? t(key) : "", t("app.title", { name: NAME }), NAME);
  }, [pathname, t]);
  // On phones the bottom bar holds five tools plus "More", which opens the rest (nav-extra links).
  const links: [string, string, IconName, boolean?][] = [
    ["/", "nav.map", "contour"],
    ["/report", "nav.here", "locate"],
    ["/record", "nav.record", "mic"],
    ["/routes", "nav.routes", "route"],
    ["/complain", "nav.complain", "megaphone"],
    ["/sources", "nav.sources", "source", true],
  ];
  if (atLeast(user, "official")) links.push(["/dashboard", "nav.dashboard", "ledger", true]);
  if (atLeast(user, "admin")) links.push(["/admin", "nav.admin", "shield", true]);
  return (
    <ThemeCtx.Provider value={dark}>
      {/* Move focus itself, not only the scroll position, so the next Tab starts inside the page. */}
      <a className="skip" href="#main" onClick={(e) => { e.preventDefault(); document.getElementById("main")?.focus(); }}>{t("app.skip")}</a>
      <div className="shell">
        <header className="topbar">
          <NavLink to="/" className="brand" aria-label={t("app.home", { name: NAME })}><img src={ASSETS.logo} alt="" width={28} height={28} />{NAME}</NavLink>
          <nav className="nav" aria-label={t("nav.main")}>
            {links.map(([to, key, icon, extra]) => (
              <NavLink key={to} to={to} end={to === "/"} className={extra ? "nav-extra" : undefined}><Icon name={icon} />{t(key)}</NavLink>
            ))}
            <MoreMenu links={links.filter((l) => l[3])} />
          </nav>
          <div className="tools">
            <Settings />
            <button className="btn ghost" onClick={toggleTheme} aria-label={t("common.theme")}><Icon name={dark ? "sun" : "moon"} /></button>
            <NavLink to={user ? "/account" : "/signin"} className="btn secondary"><Icon name="user" /><span className="nav-extra">{user ? user.display_name : t("nav.signin")}</span></NavLink>
          </div>
        </header>
        <main id="main" tabIndex={-1}>
          <Suspense fallback={<div className="page"><Skeleton lines={5} /></div>}>
            <Routes>
              <Route path="/" element={<MapPage />} />
              <Route path="/here" element={<HereRedirect />} />
              <Route path="/report" element={<ReportPage />} />
              <Route path="/r/:slug" element={<ReportPage />} />
              <Route path="/record" element={<RecordPage />} />
              <Route path="/routes" element={<RoutesPage />} />
              <Route path="/complain" element={<ComplainPage />} />
              <Route path="/signin" element={<AuthPages mode="signin" />} />
              <Route path="/register" element={<AuthPages mode="register" />} />
              <Route path="/verify" element={<AuthPages mode="verify" />} />
              <Route path="/forgot" element={<AuthPages mode="forgot" />} />
              <Route path="/reset" element={<AuthPages mode="reset" />} />
              <Route path="/account" element={<AccountPage />} />
              <Route path="/dashboard" element={<DashboardPage />} />
              <Route path="/admin" element={<AdminPage />} />
              <Route path="/sources" element={<SourcesPage />} />
              {/* A working page for designers, not part of the public site. */}
              {import.meta.env.DEV && <Route path="/design-system" element={<DesignSystemPage />} />}
              <Route path="*" element={<div className="page"><h1>{t("app.notFoundTitle")}</h1><p>{t("app.notFoundBody")} <NavLink to="/">{t("app.backToMap")}</NavLink>.</p></div>} />
            </Routes>
          </Suspense>
        </main>
      </div>
      <Onboarding />
    </ThemeCtx.Provider>
  );
}

/** Phones only: the bottom bar's last slot opens the pages that do not fit (Quiet routes, Data, staff pages). */
function MoreMenu({ links }: { links: [string, string, IconName, boolean?][] }) {
  const { t } = useTranslation();
  const { pathname } = useLocation();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const id = useId();
  const here = links.some(([to]) => pathname === to || pathname.startsWith(`${to}/`));

  useEffect(() => { setOpen(false); }, [pathname]);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") { setOpen(false); button.current?.focus(); } };
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey);
    box.current?.querySelector<HTMLElement>(".more-sheet a")?.focus();
    return () => { document.removeEventListener("pointerdown", onDown); document.removeEventListener("keydown", onKey); };
  }, [open]);

  return (
    <div className="more mobile-only" ref={box}>
      <button ref={button} type="button" className={here ? "active" : undefined} aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}>
        <Icon name="more" />{t("nav.moreShort")}
      </button>
      {open && <ul className="more-sheet" id={id} aria-label={t("nav.more", { name: NAME })}>
        {links.map(([to, key, icon]) => <li key={to}><NavLink to={to}><Icon name={icon} />{t(key)}</NavLink></li>)}
      </ul>}
    </div>
  );
}

/** "/here" was a second page for the same question; old links and bookmarks land on the one page. */
function HereRedirect() {
  const [params] = useSearchParams();
  const q = new URLSearchParams();
  for (const k of ["lat", "lon"]) { const v = params.get(k); if (v !== null) q.set(k, v); }
  const name = params.get("name") ?? params.get("label");
  if (name) q.set("label", name);
  const qs = q.toString();
  return <Navigate replace to={`/report${qs ? `?${qs}` : ""}`} />;
}
