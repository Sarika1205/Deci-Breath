/**
 * The Data page: every dataset (air included) with licence and live status, the "how to check"
 * links, the AQI table and the air limits next to the noise limits. /sources and /legal are mocked.
 */
import type { Page, Route } from "@playwright/test";
import { expect, test } from "./fixtures";
import { mockV2 } from "./v2mocks";

const iso = (minutesFromNow: number) => new Date(Date.now() + minutesFromNow * 60_000).toISOString();
const json = (route: Route, body: unknown, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });

const SOURCES = (stale = false) => [
  { id: "cams-openmeteo-air", kind: "air", name: "CAMS global atmospheric composition forecasts (PM2.5, PM10, NO2, O3, SO2, CO)", publisher: "Copernicus Atmosphere Monitoring Service (ECMWF), via the Open-Meteo Air Quality API", url: "https://open-meteo.com/en/docs/air-quality-api", licence: "CC BY 4.0", licence_url: "https://creativecommons.org/licenses/by/4.0/", provenance: "modelled", status: stale ? "stale" : "live", notes: "A computer model, not a measurement.", retrieved_at: iso(-30), record_count: 1217, coverage: "All of India: 1100 grid points every 0.5° plus 117 city centres; model grid about 0.4° (~45 km)", updates: "Fetched every 6 h (CAMS runs twice a day); 48 h forecast", live: { status: stale ? "stale" : "live", stale, generated_at: iso(-30), latest_hour: iso(-20), points_total: 1217, points_with_data: 1217 } },
  { id: "noisecapture-india", kind: "noise", name: "NoiseCapture — India tracks", publisher: "Université Gustave Eiffel / CNRS", url: "https://noise-planet.org/", licence: "ODbL 1.0", licence_url: "https://opendatacommons.org/licenses/odbl/1-0/", provenance: "crowd", status: "verified", notes: null, retrieved_at: "2026-11-01T00:00:00Z", record_count: 5000, coverage: "283 places in 30 states and union territories; 9000 measured 150 m squares", updates: "Export re-read when we rebuild the India data" },
  { id: "cpcb-aqi-realtime", kind: "air", name: "Real-time Air Quality Index from various locations (CPCB CAAQMS stations)", publisher: "Central Pollution Control Board, via data.gov.in", url: "https://www.data.gov.in/resource/real-time-air-quality-index-various-locations", licence: "Government Open Data License – India", licence_url: "https://data.gov.in/government-open-data-license-india", provenance: "official", status: "not-configured", notes: "Needs a free data.gov.in API key on the server.", retrieved_at: null, record_count: null, coverage: "Cities with a CPCB continuous monitoring station (no rural coverage)", updates: "Hourly at source", live: { status: "not-configured", configured: false } },
  { id: "naqi-2014", kind: "standard", name: "National Air Quality Index (NAQI): categories, breakpoints, health statements", publisher: "Central Pollution Control Board / MoEF&CC, 17 October 2014", url: "https://ies.gov.in/arthapedia/concept/national-air-quality-index", licence: "Government of India publication", licence_url: null, provenance: "official", status: "reference", notes: "", retrieved_at: null, record_count: null, coverage: "All of India", updates: "Fixed since 2014" },
  { id: "sonyc", kind: "noise", name: "SONYC Urban Sound Tagging", publisher: "NYU", url: "https://zenodo.org/records/3966543", licence: "CC BY 4.0", licence_url: null, provenance: "official", status: "unavailable", notes: "Not used.", retrieved_at: null, record_count: null },
];

const CATS: [string, string, string, number, number][] = [
  ["good", "Good", "#00b050", 0, 50], ["satisfactory", "Satisfactory", "#92d050", 51, 100], ["moderate", "Moderate", "#ffff00", 101, 200],
  ["poor", "Poor", "#ff9900", 201, 300], ["very_poor", "Very Poor", "#ff0000", 301, 400], ["severe", "Severe", "#c00000", 401, 500],
];
const LEGAL = {
  instrument: "Noise Pollution (Regulation and Control) Rules, 2000 — Schedule", day: "06:00–22:00", night: "22:00–06:00", unit: "Leq dB(A)",
  limits: { industrial: { day: 75, night: 70 }, commercial: { day: 65, night: 55 }, residential: { day: 55, night: 45 }, silence: { day: 50, night: 40 } },
  air: {
    naaqs: { instrument: "National Ambient Air Quality Standards, 2009 (CPCB notification, G.S.R. 826(E))", url: "https://cpcb.nic.in/air-quality-standard/", limits: [
      { pollutant: "pm25", label: "PM2.5", unit: "µg/m³", annual: 40, day24: 60, hour8: null, hour1: null, annual_sensitive_area: null, modelled_here: true },
      { pollutant: "so2", label: "SO2", unit: "µg/m³", annual: 50, day24: 80, hour8: null, hour1: null, annual_sensitive_area: 20, modelled_here: true },
      { pollutant: "co", label: "CO", unit: "mg/m³", annual: null, day24: null, hour8: 2, hour1: 4, annual_sensitive_area: null, modelled_here: true },
      { pollutant: "pb", label: "Lead (Pb)", unit: "µg/m³", annual: 0.5, day24: 1, hour8: null, hour1: null, annual_sensitive_area: null, modelled_here: false },
    ] },
    naqi: { instrument: "National Air Quality Index, CPCB / MoEF&CC, 17 October 2014", url: "https://ies.gov.in/arthapedia/concept/national-air-quality-index",
      categories: CATS.map(([key, label, colour, lower, upper]) => ({ key, label, colour, lower, upper, health: "" })),
      breakpoints: { pm25: { ranges: ["0–30", "31–60", "61–90", "91–120", "121–250", "250+"] }, pm10: { ranges: ["0–50", "51–100", "101–250", "251–350", "351–430", "430+"] } } },
  },
};

async function mockData(page: Page, { stale = false, legalAir = true, sourcesDown = false } = {}) {
  await page.route(/\/api\/v1\/sources(\?|$)/, (r) => (sourcesDown ? json(r, { detail: "boom" }, 500) : json(r, SOURCES(stale))));
  await page.route(/\/api\/v1\/legal(\?|$)/, (r) => json(r, legalAir ? LEGAL : { ...LEGAL, air: undefined }));
}

test.describe("Data page (mocked /sources and /legal)", () => {
  test("lists air datasets with live status, licence and the honest CPCB state", async ({ page }) => {
    await mockV2(page);
    await mockData(page);
    await page.goto("/sources");
    const now = page.getByRole("region", { name: "Air data right now" });
    await expect(now.getByText("Air model (CAMS, via Open-Meteo)")).toBeVisible();
    await expect(now.getByText("1217 of 1217 points across India have data")).toBeVisible();
    await expect(now.getByText(/Last fetched .* IST/)).toBeVisible();
    await expect(now.getByText("Needs API key — not enabled")).toBeVisible();
    // Grouped: air first, then noise, then standards; the unusable dataset is tucked away.
    await expect(page.getByRole("heading", { level: 3 })).toHaveText(["Air quality", "Noise", "Laws and standards", "Noise (Noise Pollution Rules, 2000)", "Air (National Ambient Air Quality Standards, 2009)"]);
    const cams = page.locator('[data-source="cams-openmeteo-air"]');
    await expect(cams.getByRole("link", { name: "CC BY 4.0" })).toHaveAttribute("href", "https://creativecommons.org/licenses/by/4.0/");
    await expect(cams).toContainText("Modelled");
    await expect(page.locator('[data-source="noisecapture-india"]')).toContainText("ODbL 1.0");
    await expect(page.getByText("Checked but not used (1)")).toBeVisible();
    await expect(page.locator('[data-source="sonyc"]')).toBeHidden();
  });

  test("how-to-check links, AQI table and air limits next to the noise limits", async ({ page }) => {
    await mockV2(page);
    await mockData(page);
    await page.goto("/sources");
    const verify = page.getByRole("list", { name: "How to check our numbers" });
    await expect(verify.getByRole("link", { name: /^Open: Air at one point/ })).toHaveAttribute("href", "/api/v1/air/at?lat=28.61&lon=77.21");
    await expect(verify.getByRole("link", { name: /^Download JSON: Air at every point/ })).toHaveAttribute("download", "deci-breath-air-india-grid.json");
    await expect(verify.getByRole("link", { name: /^Open: Places with measured noise/ })).toHaveAttribute("href", "/api/v1/places?limit=500");
    const naqi = page.getByRole("table", { name: "Air Quality Index (AQI) categories" });
    await expect(naqi.getByRole("row")).toHaveCount(7);
    await expect(naqi.getByRole("row", { name: /Very poor/ })).toContainText("301–400");
    await expect(naqi.getByRole("row", { name: /Very poor/ })).toContainText("121–250");
    const air = page.getByRole("table", { name: "Air (National Ambient Air Quality Standards, 2009)" });
    await expect(air.getByRole("row", { name: /PM2\.5/ })).toContainText("60");
    await expect(air).toContainText("SO₂ 20 µg/m³");
    await expect(page.getByText("We compare noise with these limits only in Chennai and Bengaluru", { exact: false })).toBeVisible();
  });

  test("stale air, a server without air tables, and a failing /sources stay readable", async ({ page }) => {
    await mockV2(page);
    await mockData(page, { stale: true, legalAir: false });
    await page.goto("/sources");
    await expect(page.getByRole("region", { name: "Air data right now" }).getByText("Delayed", { exact: true })).toBeVisible();
    await expect(page.getByText("The air tables are not available from this server yet.")).toBeVisible();
    // The AQI table still renders from the app's own copy of the CPCB bands.
    await expect(page.getByRole("table", { name: "Air Quality Index (AQI) categories" }).getByRole("row")).toHaveCount(7);
    await page.unrouteAll({ behavior: "ignoreErrors" });
    await mockData(page, { sourcesDown: true });
    await page.reload();
    await expect(page.getByText("This list could not be loaded. Check your connection and try again.").first()).toBeVisible();
    await expect(page.getByRole("button", { name: "Try again" }).first()).toBeVisible();
  });
});
