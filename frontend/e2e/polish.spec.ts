/**
 * Navigation and error-state polish (mocked API, no backend): every page reachable on a 360 px phone,
 * no auth noise for signed-out visitors, skip link, page titles, honest error messages for bad links,
 * and the map opening on air (remembering the last layer).
 */
import type { Page, Route } from "@playwright/test";
import { expect, test } from "./fixtures";
import { airSection, INDIA_REPORT, LUCKNOW, mockV2 } from "./v2mocks";

const json = (route: Route, body: unknown, status = 200) =>
  route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });

/** Anything not mocked answers 404 here, so nothing reaches a real server. Returns the auth calls made. */
async function mockAll(page: Page): Promise<string[]> {
  const auth: string[] = [];
  await page.route(/\/api\//, (route) => json(route, { detail: "Not Found" }, 404));
  await page.route(/\/api\/v1\/auth\/(me|refresh)$/, (route) => { auth.push(new URL(route.request().url()).pathname); return json(route, { detail: "Not signed in." }, 401); });
  await page.route(/\/api\/v1\/auth\/providers$/, (route) => json(route, { google: false }));
  await page.route(/\/api\/v1\/geocode\/reverse\?/, (route) => json(route, { lat: LUCKNOW.lat, lon: LUCKNOW.lon, label: "Hazratganj, Lucknow" }));
  await mockV2(page);
  return auth;
}

test.describe("navigation and polish (mocked)", () => {
  test("on a 360 px phone, Quiet routes is in the bottom bar and More opens Data; Escape closes it", async ({ page }) => {
    await mockAll(page);
    await page.setViewportSize({ width: 360, height: 780 });
    await page.goto("/report");
    const nav = page.getByRole("navigation", { name: "Main" });
    // One entry for "air and noise here" (the address report); no separate "Address report" item.
    await expect(nav.getByRole("link", { name: "Air & noise here" })).toHaveAttribute("href", "/report");
    await expect(nav.getByRole("link", { name: "Address report" })).toHaveCount(0);
    const more = nav.getByRole("button", { name: "More" });
    await expect(more).toBeVisible();
    await more.click();
    await expect(more).toHaveAttribute("aria-expanded", "true");
    const sheet = page.getByRole("list", { name: "More in Deci-Breath" });
    await expect(sheet.getByRole("link", { name: "Data" })).toBeVisible();
    await expect(sheet.getByRole("link", { name: "Quiet routes" })).toHaveCount(0);
    await page.keyboard.press("Escape");
    await expect(sheet).toHaveCount(0);
    await expect(more).toBeFocused();
    await nav.getByRole("link", { name: "Quiet routes" }).click();
    await expect(page).toHaveURL(/\/routes$/);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Walk the quieter way");
    // The bottom bar fits: nothing scrolls sideways, and every slot is on screen.
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
    for (const box of await nav.locator(":scope > a, :scope .more > button").evaluateAll((els) => els.filter((e) => (e as HTMLElement).offsetParent).map((e) => e.getBoundingClientRect().right))) {
      expect(box).toBeLessThanOrEqual(360);
    }
  });

  test("old /here links land on the address report, keeping the place", async ({ page }) => {
    await mockAll(page);
    await page.goto(`/here?lat=${LUCKNOW.lat}&lon=${LUCKNOW.lon}&name=Foo`);
    await expect(page).toHaveURL(new RegExp(`/report\\?lat=${LUCKNOW.lat}&lon=${LUCKNOW.lon}&label=Foo$`));
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Foo");
    await expect(page.getByText(/^The air is poor\./)).toBeVisible();
    await page.goto("/here");
    await expect(page).toHaveURL(/\/report$/);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("What is it like here?");
  });

  test("signed-out visitors make no /auth/me or /auth/refresh calls", async ({ page }) => {
    const auth = await mockAll(page);
    const errors: string[] = [];
    page.on("console", (m) => { if (m.type() === "error" && /401/.test(m.text())) errors.push(m.text()); });
    await page.goto("/");
    await page.goto(`/report?lat=${LUCKNOW.lat}&lon=${LUCKNOW.lon}`);
    await expect(page.getByText(/^The air is poor\./)).toBeVisible();
    await page.goto("/account");
    await expect(page).toHaveURL(/\/signin\?next=\/account$/);
    expect(auth).toEqual([]);
    expect(errors).toEqual([]);
  });

  test("skip link moves focus to the main content; each page has its own title", async ({ page }) => {
    await mockAll(page);
    await page.goto("/sources");
    await expect(page).toHaveTitle("Data · Deci-Breath");
    await page.keyboard.press("Tab");
    const skip = page.getByRole("link", { name: "Skip to content" });
    await expect(skip).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.locator("main#main")).toBeFocused();
    await page.goto("/no-such-page");
    await expect(page).toHaveTitle("Nothing here · Deci-Breath");
    await page.goto("/");
    await expect(page).toHaveTitle("Deci-Breath — air & noise for India");
  });

  test("bad links explain themselves: report params, share slug, verify token, admin signed out", async ({ page }) => {
    await mockAll(page);
    await page.route(/\/api\/v1\/reports\/share\//, (route) => json(route, { detail: "This shared report doesn't exist." }, 404));
    await page.route(/\/api\/v1\/auth\/verify$/, (route) => json(route, { detail: "Some fields need attention.", errors: [{ field: "token", message: "Too short." }] }, 422));
    await page.goto("/report?lat=abc&lon=1");
    await expect(page.getByRole("alert")).toHaveText("This link's location isn't valid. Type the place instead.");
    await page.goto("/r/bad-slug-xyz");
    await expect(page.getByRole("alert")).toHaveText("This shared link doesn't exist. Search for the place again.");
    await page.goto("/verify?token=bad");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("We couldn't confirm your email");
    await expect(page.getByRole("alert")).toContainText("This confirmation link isn't valid.");
    await page.goto("/admin");
    await expect(page).toHaveURL(/\/signin\?next=\/admin$/);
  });

  test("air & noise here: outside India says so; best hours only from fresh data, and say when none are good", async ({ page }) => {
    await mockAll(page);
    await page.goto("/report?lat=48.85&lon=2.35&label=Paris");
    await expect(page.getByRole("alert")).toHaveText("That point is outside India. Reports cover places in India only.");
    await expect(page.getByRole("heading", { name: "Air right now" })).toHaveCount(0);

    // Every upcoming hour is Poor: the list says none is good instead of presenting them as "best".
    const now = Date.now();
    const poor = Array.from({ length: 26 }, (_, h) => ({ hour: new Date(now + h * 3_600_000).toISOString(), naqi: 220 + h, category: "poor" }));
    await page.route(/\/api\/v1\/report\?/, (route) => json(route, { ...INDIA_REPORT(), air: airSection({ forecast: poor }) }));
    await page.goto(`/report?lat=${LUCKNOW.lat}&lon=${LUCKNOW.lon}&label=Lucknow`);
    const air = page.getByRole("region", { name: "Air right now" });
    await expect(air.getByRole("heading", { name: /^Forecast for the next 25 h \(until / })).toBeVisible();
    await expect(air.getByText(/^None of the next 25 hours is forecast to be Good or Satisfactory/)).toBeVisible();
    await expect(air).toContainText("Main pollutant: PM2.5");
    await expect(air.getByText("Modelled (CAMS, ~45 km), not a measurement")).toBeVisible();

    await page.route(/\/api\/v1\/report\?/, (route) => json(route, { ...INDIA_REPORT(), air: airSection({ stale: true }) }));
    await page.reload();
    await expect(air.getByText("Best hours are not shown: this forecast is out of date.", { exact: false })).toBeVisible();
    await expect(air.getByRole("list", { name: "Best hours to be outdoors" })).toHaveCount(0);
  });

  test("the map opens on air India-wide, and remembers the last layer", async ({ page }) => {
    await mockAll(page);
    // Start as a first-time visitor (the shared fixture otherwise starts on noise).
    await page.addInitScript(() => {
      if (!sessionStorage.getItem("fresh")) { sessionStorage.setItem("fresh", "1"); localStorage.removeItem("decibreath.mapLayer"); }
    });
    await page.goto("/");
    await expect(page.getByRole("radio", { name: "Air" })).toHaveAttribute("aria-checked", "true");
    await expect(page.getByRole("heading", { name: "Air quality across India, now" })).toBeVisible();
    await page.getByRole("radio", { name: "Noise" }).click();
    await page.reload();
    await expect(page.getByRole("radio", { name: "Noise" })).toHaveAttribute("aria-checked", "true");
  });

  test("low-bandwidth at 360 px: nothing overflows, and report and routes leave the map unloaded", async ({ page }) => {
    await mockAll(page);
    await page.addInitScript(() => localStorage.setItem("decibreath.lowData", "1"));
    await page.setViewportSize({ width: 360, height: 780 });
    const maplibre: string[] = [];
    page.on("request", (r) => { if (/maplibre/.test(r.url())) maplibre.push(r.url()); });
    for (const path of ["/", "/report", `/report?lat=${LUCKNOW.lat}&lon=${LUCKNOW.lon}`, "/routes", "/sources"]) {
      await page.goto(path);
      await expect(page.getByRole("heading").first()).toBeVisible();
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect(overflow, path).toBeLessThanOrEqual(0);
    }
    expect(maplibre).toEqual([]);
  });
});
