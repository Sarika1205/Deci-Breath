/**
 * Complain, dashboard, account and sign-in journeys against a mocked API (no backend needed).
 * Every /api call is answered here; anything not mocked gets a 404 so nothing reaches a real server.
 */
import type { Page, Route } from "@playwright/test";
import hi from "../src/locales/hi";
import { expect, fakeSessionCookie, test } from "./fixtures";

const json = (route: Route, body: unknown, status = 200) =>
  route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });

const CITIES = [
  { id: "chennai", name: "Chennai", state: "Tamil Nadu", bbox: [80.1, 12.85, 80.33, 13.2], model: { run_id: 1, built_at: "2026-12-19T12:41:15Z", n_points: 17217, n_tracks: 46, n_cells: 168, n_hotspots: 7, bands: ["day", "night"], date_range: ["2017-12-31", "2025-06-11"] } },
  { id: "bengaluru", name: "Bengaluru", state: "Karnataka", bbox: [77.45, 12.83, 77.78, 13.14], model: null },
];
const TNAGAR = { lat: 13.0418, lon: 80.2337, label: "T. Nagar, Chennai, Tamil Nadu, 600017, India" };
const LUCKNOW = { lat: 26.8467, lon: 80.9462, label: "Hazratganj, Lucknow, Uttar Pradesh, 226001, India" };

type Role = "citizen" | "official" | "admin";
const user = (role: Role, extra: Record<string, unknown> = {}) => ({
  id: "6b3f0d4e-0000-4000-8000-000000000001", email: `${role}@example.org`, display_name: `Test ${role}`, role,
  organisation: role === "citizen" ? null : "State Pollution Control Board", email_verified: true, locale: "en",
  created_at: "2026-01-01T00:00:00Z", has_password: true, ...extra,
});

interface Mock { role?: Role | null; userExtra?: Record<string, unknown>; posted?: string[] }

async function mockApi(page: Page, { role = "citizen", userExtra = {}, posted = [] }: Mock = {}) {
  if (role) await fakeSessionCookie(page);
  // Registered first = matched last: the catch-all only answers what nothing else does.
  await page.route(/\/api\//, (route) => json(route, { detail: "Not Found" }, 404));
  await page.route(/\/api\/v1\/auth\/me$/, (route) => (role ? json(route, user(role, userExtra)) : json(route, { detail: "Not signed in." }, 401)));
  await page.route(/\/api\/v1\/auth\/refresh$/, (route) => json(route, { detail: "Session ended." }, 401));
  await page.route(/\/api\/v1\/auth\/providers$/, (route) => json(route, { google: false }));
  await page.route(/\/api\/v1\/cities$/, (route) => json(route, CITIES));
  await page.route(/\/api\/v1\/geocode\?/, (route) => {
    const q = new URL(route.request().url()).searchParams.get("q") ?? "";
    if (/lucknow|hazratganj/i.test(q)) return json(route, [LUCKNOW]);
    if (/nagar/i.test(q)) return json(route, [TNAGAR]);
    if (/paris/i.test(q)) return json(route, []);
    return json(route, []);
  });
  await page.route(/\/api\/v1\/geocode\/reverse\?/, (route) => {
    const u = new URL(route.request().url());
    const lat = Number(u.searchParams.get("lat"));
    return json(route, lat > 20 ? LUCKNOW : TNAGAR);
  });
  await page.route(/\/api\/v1\/complaints$/, async (route) => {
    posted.push(route.request().postData() ?? "");
    return json(route, { id: "c1", case_ref: "MNM-CHE-00042", case_status: "new", joined_existing_case: true, duplicate: false, others_reporting: 1 }, 201);
  });
  await page.route(/\/api\/v1\/complaints\/mine$/, (route) => json(route, []));
  await page.route(/\/api\/v1\/me\/api-keys$/, (route) => json(route, []));
}

test.describe("complain anywhere in India (mocked API)", () => {
  test("a place outside the modelled cities is explained, with the State Pollution Control Board and next steps", async ({ page }) => {
    await mockApi(page);
    await page.goto("/complain");
    await expect(page.getByRole("heading", { name: "Report a noise problem" })).toBeVisible();
    await page.getByRole("searchbox", { name: "Where?" }).fill("Hazratganj Lucknow");
    await page.getByRole("button", { name: "Search" }).click();
    await page.getByRole("list", { name: "Matching places" }).getByRole("button").first().click();
    const note = page.getByRole("region", { name: /can't be filed here yet/ });
    await expect(note).toBeVisible();
    await expect(note).toContainText("State Pollution Control Board");
    await expect(note.getByRole("link", { name: "Air & noise here" })).toHaveAttribute("href", /\/report\?lat=26\.84670&lon=80\.94620/);
    await expect(note.getByRole("link", { name: "Record the noise" })).toHaveAttribute("href", "/record");
    await expect(page.getByRole("button", { name: "Send report" })).toHaveCount(0);
  });

  test("a Chennai address files a complaint; validation and the joined-case message are in plain words", async ({ page }) => {
    const posted: string[] = [];
    await mockApi(page, { posted });
    await page.goto("/complain");
    await page.getByRole("button", { name: "Send report" }).click();
    await expect(page.getByRole("alert").filter({ hasText: "Say where the noise is" })).toBeVisible();
    await expect(page.getByRole("alert").filter({ hasText: "at least 10 characters" })).toBeVisible();
    expect(posted).toHaveLength(0);

    await page.getByRole("searchbox", { name: "Where?" }).fill("T Nagar");
    await page.keyboard.press("Enter");
    await page.getByRole("list", { name: "Matching places" }).getByRole("button").first().click();
    await expect(page.getByText("T. Nagar, Chennai, Tamil Nadu")).toBeVisible();
    await page.getByRole("radio", { name: "Construction" }).check();
    await page.getByLabel("What happened", { exact: true }).fill("Piling rig running past midnight every day.");
    await page.getByRole("button", { name: "Send report" }).click();
    await expect(page.getByRole("heading", { name: "Report sent" })).toBeVisible();
    await expect(page.getByRole("status").filter({ hasText: "Added to case MNM-CHE-00042. 1 other person reported this too." })).toBeVisible();
    expect(posted).toHaveLength(1);
    expect(posted[0]).toContain("13.0418");
    expect(posted[0]).toContain("construction");
    await page.getByRole("button", { name: "Report another problem" }).click();
    await expect(page.getByRole("heading", { name: "Report a noise problem" })).toBeVisible();
  });

  test("'Use my location' fills the place with a readable name", async ({ page, context }) => {
    await context.grantPermissions(["geolocation"]);
    await context.setGeolocation({ latitude: TNAGAR.lat, longitude: TNAGAR.lon, accuracy: 25 });
    await mockApi(page);
    await page.goto("/complain");
    await page.getByRole("button", { name: "Use my location" }).click();
    await expect(page.getByText("T. Nagar, Chennai, Tamil Nadu")).toBeVisible();
    await expect(page.getByRole("button", { name: "Send report" })).toBeVisible();
  });

  test("an unknown address says so instead of failing silently", async ({ page }) => {
    await mockApi(page);
    await page.goto("/complain");
    await page.getByRole("searchbox", { name: "Where?" }).fill("Paris");
    await page.getByRole("button", { name: "Search" }).click();
    await expect(page.getByRole("alert").filter({ hasText: "No place in India matched" })).toBeVisible();
  });
});

test.describe("dashboard, account and sign-in (mocked API)", () => {
  test("dashboard is honest about a city whose noise model is not built, and offers undo only when allowed", async ({ page }) => {
    await mockApi(page, { role: "official" });
    const CASE = { id: 7, ref: "MNM-BEN-00001", category: "loudspeaker", status: "new", priority: 30, complaint_count: 1, last_at: "2026-12-18T22:00:00Z" };
    await page.route(/\/api\/v1\/dashboard\/bengaluru\/(overview|hotspots)$/, (route) => json(route, { detail: "The model for this city is still being built." }, 503));
    await page.route(/\/api\/v1\/dashboard\/bengaluru\/cases\?/, (route) => json(route, [CASE]));
    await page.route(/\/api\/v1\/dashboard\/bengaluru\/trends$/, (route) => json(route, { official_stations: [], crowd_monthly: [] }));
    await page.route(/\/api\/v1\/dashboard\/cases\/7$/, (route) => route.request().method() === "PATCH"
      ? json(route, { id: 7, ref: CASE.ref, status: "rejected", previous: "new", can_undo: false, allowed_next: ["triaged"] })
      : json(route, { ...CASE, allowed_next: ["rejected", "triaged"], complaints: [{ id: "a", description: "", occurred_at: "2026-12-18T22:00:00Z" }], events: [] }));
    await page.addInitScript(() => localStorage.setItem("decibreath.city", "bengaluru"));
    await page.goto("/dashboard");
    await expect(page.getByRole("heading", { name: "Noise cell dashboard" })).toBeVisible();
    await expect(page.getByLabel("City")).toHaveValue("bengaluru");
    await expect(page.getByRole("option", { name: "Bengaluru (noise model not built yet)" })).toHaveCount(1);
    await expect(page.getByText("The noise model for Bengaluru has not been built yet")).toBeVisible();
    await expect(page.getByText("Hotspots appear once the noise model is built")).toBeVisible();
    await expect(page.getByRole("alert")).toHaveCount(0);
    const caseButton = page.getByRole("button", { name: /1 report$/ });
    await caseButton.click();
    await expect(page.getByText("(no description)")).toBeVisible();
    await page.getByRole("group", { name: "Move case to" }).getByRole("button", { name: "Rejected" }).click();
    await expect(page.getByRole("status").getByText("MNM-BEN-00001: Rejected")).toBeVisible();
    await expect(page.getByRole("button", { name: "Undo" })).toHaveCount(0);
  });

  test("account for a Google-only user can be deleted without a password", async ({ page }) => {
    await mockApi(page, { userExtra: { has_password: false } });
    await page.goto("/account");
    await expect(page.getByRole("heading", { name: "Delete account" })).toBeVisible();
    await expect(page.getByLabel("Password")).toHaveCount(0);
    const del = page.getByRole("button", { name: "Delete", exact: true });
    await expect(del).toBeDisabled();
    await page.getByLabel('Type "delete my account" to confirm').fill("delete my account");
    await expect(del).toBeEnabled();
  });

  test("sign-in never follows an off-site ?next= and shows Google failures plainly", async ({ page }) => {
    await mockApi(page, { role: null });
    await page.route(/\/api\/v1\/auth\/login$/, (route) => json(route, user("citizen")));
    await page.goto("/signin?error=google");
    await expect(page.getByRole("alert")).toContainText("Google sign-in didn't work.");
    await page.goto("/signin?next=//evil.example/");
    await page.getByLabel("Email").fill("citizen@example.org");
    await page.getByLabel("Password", { exact: true }).fill("Quiet-Streets-2026");
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    await expect(page).toHaveURL(/localhost:\d+\/$/);
  });

  test("pages fit a 360 px phone without sideways scrolling", async ({ page }) => {
    await mockApi(page, { role: "admin" });
    await page.route(/\/api\/v1\/admin\/users\?/, (route) => json(route, [user("admin"), { ...user("citizen"), id: "x", email: "a-very-long-email-address-for-overflow@example-municipal-corporation.gov.in" }]));
    await page.route(/\/api\/v1\/dashboard\/chennai\/.*/, (route) => json(route, { detail: "The model for this city is still being built." }, 503));
    // React warnings (bad DOM nesting, missing keys, ...) are console errors; failed mocked requests are expected.
    const problems: string[] = [];
    page.on("console", (m) => { if (m.type() === "error" && !m.text().startsWith("Failed to load resource")) problems.push(m.text()); });
    page.on("pageerror", (e) => problems.push(e.message));
    await page.setViewportSize({ width: 360, height: 780 });
    for (const path of ["/complain", "/account", "/dashboard", "/admin", "/signin", "/register", "/forgot", "/reset", "/verify", "/no-such-page"]) {
      await page.goto(path);
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect(overflow, path).toBeLessThanOrEqual(0);
    }
    expect(problems).toEqual([]);
  });
});

test("complain and dashboard are translated and still fit 360 px in Tamil", async ({ page }) => {
  await mockApi(page, { role: "official" });
  await page.route(/\/api\/v1\/dashboard\/chennai\/.*/, (route) => json(route, { detail: "The model for this city is still being built." }, 503));
  await page.addInitScript(() => localStorage.setItem("decibreath.lang", "ta"));
  await page.setViewportSize({ width: 360, height: 780 });
  await page.goto("/complain");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("சத்தப் பிரச்சினையைப் புகாரளியுங்கள்");
  await page.getByRole("searchbox").fill("Hazratganj Lucknow");
  await page.keyboard.press("Enter");
  await page.getByRole("list").filter({ hasText: "Lucknow" }).getByRole("button").first().click();
  await expect(page.getByText("மாநில மாசுக் கட்டுப்பாட்டு வாரியத்திடம்", { exact: false })).toBeVisible();
  for (const path of ["/complain", "/dashboard", "/account"]) {
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow, path).toBeLessThanOrEqual(0);
  }
  await expect(page.getByText("Delete account")).toHaveCount(0);
});

test("server explanations are shown in the reader's language", async ({ page }) => {
  await mockApi(page, { role: null });
  await page.route(/\/api\/v1\/auth\/login$/, (route) => json(route, { detail: "That email and password don't match." }, 401));
  await page.route(/\/api\/v1\/auth\/verify$/, (route) => json(route, { detail: "This link has expired or was already used." }, 400));
  await page.addInitScript(() => localStorage.setItem("decibreath.lang", "hi"));
  await page.goto("/signin");
  await page.locator("#email").fill("citizen@example.org");
  await page.locator("#password").fill("Quiet-Streets-2026");
  await page.locator("form").getByRole("button", { name: hi.auth.signin, exact: true }).click();
  await expect(page.getByRole("alert")).toContainText(hi.errors.badLogin);
  await page.goto("/verify?token=old");
  await expect(page.getByRole("alert")).toContainText(hi.errors.linkExpired);
});
