import { lazy, Suspense, useEffect } from "react";
import { useTranslation } from "react-i18next";
import { NavLink, Route, Routes } from "react-router-dom";
import { atLeast, useAuth } from "./auth";
import { NAME, ASSETS, TITLE } from "./brand";
import { Icon, type IconName } from "./components/Icon";
import { Onboarding } from "./components/Onboarding";
import { Settings } from "./components/Settings";
import { Skeleton } from "./components/ui";
import { ThemeCtx } from "./lib/city";
import { useTheme } from "./lib/theme";

const MapPage = lazy(() => import("./pages/MapPage"));
const HerePage = lazy(() => import("./pages/HerePage"));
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
  useEffect(() => { document.title = TITLE; }, []);
  // On phones the bottom bar fits five tools; Quiet routes moves to Account → "More in".
  const links: [string, string, IconName, boolean?][] = [
    ["/", "nav.map", "contour"],
    ["/here", "nav.here", "locate"],
    ["/report", "nav.report", "pin"],
    ["/record", "nav.record", "mic"],
    ["/routes", "nav.routes", "route", true],
    ["/complain", "nav.complain", "megaphone"],
    ["/sources", "nav.sources", "source", true],
  ];
  if (atLeast(user, "official")) links.push(["/dashboard", "nav.dashboard", "ledger", true]);
  if (atLeast(user, "admin")) links.push(["/admin", "nav.admin", "shield", true]);
  return (
    <ThemeCtx.Provider value={dark}>
      <a className="skip" href="#main">{t("app.skip")}</a>
      <div className="shell">
        <header className="topbar">
          <NavLink to="/" className="brand" aria-label={t("app.home", { name: NAME })}><img src={ASSETS.logo} alt="" width={28} height={28} />{NAME}</NavLink>
          <nav className="nav" aria-label={t("nav.main")}>
            {links.map(([to, key, icon, extra]) => (
              <NavLink key={to} to={to} end={to === "/"} className={extra ? "nav-extra" : undefined}><Icon name={icon} />{t(key)}</NavLink>
            ))}
          </nav>
          <div className="tools">
            <Settings />
            <button className="btn ghost" onClick={toggleTheme} aria-label={t("common.theme")}><Icon name={dark ? "sun" : "moon"} /></button>
            <NavLink to={user ? "/account" : "/signin"} className="btn secondary"><Icon name="user" /><span className="nav-extra">{user ? user.display_name : t("nav.signin")}</span></NavLink>
          </div>
        </header>
        <main id="main">
          <Suspense fallback={<div className="page"><Skeleton lines={5} /></div>}>
            <Routes>
              <Route path="/" element={<MapPage />} />
              <Route path="/here" element={<HerePage />} />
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
              <Route path="/design-system" element={<DesignSystemPage />} />
              <Route path="*" element={<div className="page"><h1>{t("app.notFoundTitle")}</h1><p>{t("app.notFoundBody")} <NavLink to="/">{t("app.backToMap")}</NavLink>.</p></div>} />
            </Routes>
          </Suspense>
        </main>
      </div>
      <Onboarding />
    </ThemeCtx.Provider>
  );
}
