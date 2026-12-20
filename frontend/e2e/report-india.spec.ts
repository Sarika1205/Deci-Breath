/**
 * Address report anywhere in India (mocked endpoints): type a place or use your location, get
 * measured noise, modelled air and an honest "what we don't know" list; share works India-wide.
 */
import type { Page, Route } from "@playwright/test";
import hi from "../src/locales/hi";
import { expect, test } from "./fixtures";
import { AIR_AT, LUCKNOW, PLACES } from "./v2mocks";

const json = (route: Route, body: unknown, status = 200) =>
  route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });

const LIMITS = [
  { zone: "industrial", day: 75, night: 70 }, { zone: "commercial", day: 65, night: 55 },
  { zone: "residential", day: 55, night: 45 }, { zone: "silence", day: 50, night: 40 },
];

function airSection() {
  const a = AIR_AT();
  return {
    status: "ok", modelled: a.modelled,
    forecast: a.forecast,
    forecast_summary: {
      hours: 48, from: a.forecast[0].hour, to: a.forecast[47].hour,
      lowest: a.forecast[31], highest: a.forecast.reduce((m, f) => (f.naqi > m.naqi ? f : m)),
      best: [a.forecast[30], a.forecast[31], a.forecast[32]],
    },
    measured: null, advice: a.advice, generated_at: a.generated_at, stale: false, service_status: "ok",
    attribution: a.attribution,
  };
}

const lucknow = PLACES.items[1];
const INDIA_REPORT = () => ({
  kind: "india", city: null, city_note: null, point: LUCKNOW,
  zone: { class: "unknown", known: false, limits_reference: LIMITS },
  measured_noise: {
    status: "ok", radius_m: 300, provenance: "crowd", basis: "measured",
    cells: [{ lat: 26.85, lon: 80.95, distance_m: 120, laeq_day: 64, laeq_night: 57.5, recordings: 7 }],
    nearest_m: 120, day: { min: 64, max: 64 }, night: { min: 57.5, max: 57.5 },
    place: { id: lucknow.id, name: lucknow.name, name_local: lucknow.name_local, state: lucknow.state, tier: "measured", tracks: 42, cells: 3, date_range: ["2021-03-01", "2024-06-30"] },
    attribution: "NoiseCapture (ODbL)",
  },
  air: airSection(),
  unknowns: ["zone_unknown", "no_noise_model", "air_modelled", "no_air_station", "phones_uncalibrated"],
});

/** A village with no recordings at all: still a useful answer (air + how to help). */
const EMPTY_REPORT = () => ({
  ...INDIA_REPORT(),
  point: { lat: 24.5, lon: 85.1 },
  measured_noise: { status: "ok", radius_m: 300, provenance: "crowd", basis: "measured", cells: [], nearest_m: null, day: null, night: null, place: null, attribution: "NoiseCapture (ODbL)" },
  unknowns: ["zone_unknown", "no_noise_model", "no_measured_cells", "air_modelled", "no_air_station", "phones_uncalibrated"],
});

interface Calls { shares: unknown[] }

async function mockReport(page: Page, opts: { report?: "ok" | "fail" } = {}): Promise<Calls> {
  const calls: Calls = { shares: [] };
  await page.route(/\/api\/v1\/geocode\/reverse\?/, (route) => json(route, { lat: LUCKNOW.lat, lon: LUCKNOW.lon, label: "Hazratganj, Lucknow" }));
  await page.route(/\/api\/v1\/geocode\?/, (route) => {
    const q = new URL(route.request().url()).searchParams.get("q") ?? "";
    if (/hazrat/i.test(q)) return json(route, [{ lat: LUCKNOW.lat, lon: LUCKNOW.lon, label: "Hazratganj, Lucknow, Uttar Pradesh, 226001, India" }]);
    if (/gaya/i.test(q)) return json(route, [{ lat: 24.5, lon: 85.1, label: "Gaya, Bihar", approximate: true }]);
    if (/broken/i.test(q)) return json(route, { detail: "Address search is unavailable right now." }, 502);
    return json(route, []);
  });
  await page.route(/\/api\/v1\/report\?/, (route) => {
    if (opts.report === "fail") return json(route, { detail: "boom" }, 500);
    const lat = Number(new URL(route.request().url()).searchParams.get("lat"));
    return json(route, lat < 25 ? EMPTY_REPORT() : INDIA_REPORT());
  });
  await page.route(/\/api\/v1\/reports\/share(\/[^?]*)?$/, (route) => {
    if (route.request().method() === "POST") {
      const body = route.request().postDataJSON() as { lat: number; lon: number; label: string };
      calls.shares.push(body);
      return json(route, { slug: "abc123", ...body }, 201);
    }
    const slug = new URL(route.request().url()).pathname.split("/").pop();
    if (slug === "abc123") return json(route, { slug, lat: LUCKNOW.lat, lon: LUCKNOW.lon, label: "Hazratganj, Lucknow" });
    return json(route, { detail: "This shared report doesn't exist." }, 404);
  });
  return calls;
}

test.describe("address report for any place in India (mocked endpoints)", () => {
  test("type a place outside the modelled cities and get measured noise, air and unknowns", async ({ page }) => {
    await mockReport(page);
    await page.goto("/report");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("What is it like here?");
    await page.getByRole("searchbox", { name: "Which place?" }).fill("Hazratganj");
    await page.getByRole("button", { name: "Search" }).click();
    await page.getByRole("list", { name: "Matching places" }).getByRole("button", { name: /Hazratganj/ }).click();
    await expect(page).toHaveURL(/\/report\?lat=26\.85000&lon=80\.95000&label=Hazratganj/);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Hazratganj, Lucknow, Uttar Pradesh");

    await expect(page.getByText("Measured noise and modelled air quality for this spot.")).toBeVisible();
    const noise = page.getByRole("region", { name: "Noise measured nearby" });
    await expect(noise).toContainText("Lucknow, Uttar Pradesh");
    await expect(noise).toContainText("Some coverage");
    await expect(noise).toContainText("120 m away: day 64, night 58 dB(A), from 7 recordings");
    const air = page.getByRole("region", { name: "Air right now" });
    await expect(air).toContainText("230");
    await expect(air).toContainText("PM2.5");
    await expect(air).toContainText(/Next 48 hours: lowest AQI 55/);
    await expect(air).toContainText("No measuring station nearby has reported.");
    // No zone, so no verdict: limits only for reference, and never "over the limit".
    await expect(page.getByRole("region", { name: "Legal noise limits, for reference" })).toContainText("We don't know the land-use zone here");
    await expect(page.getByRole("group", { name: "At night" })).toHaveCount(0);
    await expect(page.locator("main")).not.toContainText(/over the limit|dB over/i);
    const unknown = page.getByRole("region", { name: "What we don't know here" });
    await expect(unknown).toContainText("The legal zone");
    await expect(unknown).toContainText("we model noise only in Chennai and Bengaluru");
  });

  test("a place nobody has recorded still answers with air and a way to help", async ({ page }) => {
    await mockReport(page);
    await page.goto("/report");
    await page.getByRole("searchbox", { name: "Which place?" }).fill("Gaya");
    await page.getByRole("button", { name: "Search" }).click();
    const hit = page.getByRole("list", { name: "Matching places" }).getByRole("button", { name: /Gaya/ });
    await expect(hit).toContainText("approximate: town or district centre");
    await hit.click();
    const noise = page.getByRole("region", { name: "Noise measured nearby" });
    await expect(noise).toContainText("Nobody has recorded noise within 300 m of this spot yet.");
    await expect(noise.getByRole("link", { name: /Help measure here/ })).toHaveAttribute("href", "/record");
    await expect(page.getByRole("region", { name: "Air right now" })).toContainText("230");
  });

  test("use my location instead of typing", async ({ page, context }) => {
    await mockReport(page);
    await context.grantPermissions(["geolocation"]);
    await context.setGeolocation({ latitude: LUCKNOW.lat, longitude: LUCKNOW.lon, accuracy: 25 });
    await page.goto("/report");
    await page.getByRole("button", { name: "Use my location" }).click();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Hazratganj, Lucknow");
    await expect(page.getByRole("region", { name: "Noise measured nearby" })).toContainText("Some coverage");
  });

  test("share works outside the modelled cities and the link reopens the report", async ({ page, context, browserName }) => {
    if (browserName === "chromium") await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    await page.addInitScript(() => { Object.defineProperty(navigator, "share", { value: undefined, configurable: true }); });
    const calls = await mockReport(page);
    await page.goto(`/report?lat=${LUCKNOW.lat}&lon=${LUCKNOW.lon}&label=Hazratganj%2C%20Lucknow`);
    await page.getByRole("button", { name: "Share this report" }).click();
    await expect(page.getByRole("link", { name: /\/r\/abc123$/ })).toBeVisible();
    expect(calls.shares).toEqual([{ lat: 26.85, lon: 80.95, label: "Hazratganj, Lucknow" }]);
    await page.goto("/r/abc123");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Hazratganj, Lucknow");
    await expect(page.getByRole("region", { name: "Noise measured nearby" })).toBeVisible();
    await page.goto("/r/nope99");
    await expect(page.getByRole("alert")).toContainText("This shared link doesn't exist.");
  });

  test("errors are plain and translated: outside India, failed search, failed report", async ({ page }) => {
    await mockReport(page, { report: "fail" });
    await page.goto("/report?lat=51.5&lon=-0.12&label=London");
    await expect(page.getByRole("alert")).toContainText("That point is outside India.");
    await page.goto("/report");
    await page.getByRole("searchbox", { name: "Which place?" }).fill("broken");
    await page.getByRole("button", { name: "Search" }).click();
    await expect(page.getByRole("alert")).toHaveText("Address search failed. Try again.");
    await page.goto(`/report?lat=${LUCKNOW.lat}&lon=${LUCKNOW.lon}&label=Lucknow`);
    await expect(page.getByText("We couldn't load this report.")).toBeVisible();
  });

  test("the report reads in Hindi", async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem("anila.lang", "hi"));
    await mockReport(page);
    await page.goto(`/report?lat=${LUCKNOW.lat}&lon=${LUCKNOW.lon}&label=Lucknow`);
    await expect(page.getByRole("heading", { name: hi.report.noiseHeading })).toBeVisible();
    await expect(page.getByRole("heading", { name: hi.report.unknownHeading })).toBeVisible();
    await expect(page.getByText(hi.report.limitsLead)).toBeVisible();
  });
});
