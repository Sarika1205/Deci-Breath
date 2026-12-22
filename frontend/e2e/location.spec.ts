/**
 * Map search and "where am I" anywhere in India (mocked API): an address or PIN that is not one of
 * the measured places, the device location (granted, denied, outside India), search failures, and a
 * device without WebGL. None of these may end in a raw error or an English-only server message.
 */
import type { Page } from "@playwright/test";
import { expect, test } from "./fixtures";
import { AIR_AT, mockV2 } from "./v2mocks";

const HAZRATGANJ = { lat: 26.8505, lon: 80.9462, label: "Hazratganj, Lucknow, Lucknow District, Uttar Pradesh, 226001, India" };

async function mockGeocode(page: Page, search: "ok" | "empty" | "down" = "ok") {
  await page.route(/\/api\/v1\/geocode(\?|$)/, (route) => {
    if (search === "down") return route.fulfill({ status: 502, contentType: "application/json", body: JSON.stringify({ detail: "Address search is unavailable right now." }) });
    return route.fulfill({ contentType: "application/json", body: JSON.stringify(search === "ok" ? [HAZRATGANJ] : []) });
  });
  await page.route(/\/api\/v1\/geocode\/reverse\?/, (route) =>
    route.fulfill({ contentType: "application/json", body: JSON.stringify({ lat: 26.85, lon: 80.95, label: "Vidhan Sabha Marg, Hazratganj, Lucknow" }) }));
}

const spotPanel = (page: Page) => page.getByRole("complementary").filter({ has: page.locator("#spot-title") });

test.describe("map: find any place in India, or where I am", () => {
  test("an address or PIN code that is not a measured place still gives air and noise", async ({ page }) => {
    await mockV2(page);
    await mockGeocode(page);
    await page.goto("/");
    const search = page.getByLabel("Search places in India");
    await search.fill("226001");
    await search.press("Enter");
    await page.getByRole("list", { name: "Matching places" }).getByRole("button", { name: /Hazratganj, Lucknow/ }).click();
    const panel = spotPanel(page);
    await expect(panel.getByRole("heading", { name: "Hazratganj, Lucknow, Lucknow District" })).toBeVisible();
    await expect(panel).toContainText("Searched place");
    await expect(panel).toContainText("230 Poor");
    await expect(panel).toContainText("Modelled estimate (nearest model point 3.2 km away), not a measurement.");
    await expect(panel).toContainText("2 measured squares within 300 m; the nearest is 120 m away.");
    await expect(panel).toContainText("Zone unknown here, so the legal limit is not assessed.");
    await expect(panel).not.toContainText(/over the limit/i);
    await expect(panel.getByRole("link", { name: /Full air and noise details/ })).toHaveAttribute("href", "/report?lat=26.85050&lon=80.94620");
    // From the spot to the nearby measured place.
    await panel.getByRole("button", { name: "Show measurements for Lucknow" }).click();
    await expect(page.getByRole("complementary").filter({ has: page.getByRole("heading", { name: /Lucknow/ }) })).toContainText("42 recordings");
  });

  test("a nearby CPCB station is shown as measured, apart from the modelled estimate; no city is assumed", async ({ page }) => {
    await mockV2(page);
    await mockGeocode(page);
    await page.route(/\/api\/v1\/air\/at\?/, (route) => {
      return route.fulfill({ contentType: "application/json", body: JSON.stringify({ ...AIR_AT(), measured: { station: "site_1", name: "Lalbagh, Lucknow - UPPCB", distance_km: 2.4, max_reported_subindex: 212, max_reported_pollutant: "pm2.5" } }) });
    });
    await page.goto("/");
    // India-wide until the person chooses: the noise-model city picker starts on its prompt, not on Chennai.
    await expect(page.getByLabel("City")).toHaveValue("");
    const search = page.getByLabel("Search places in India");
    await search.fill("226001");
    await search.press("Enter");
    await page.getByRole("list", { name: "Matching places" }).getByRole("button").first().click();
    const panel = spotPanel(page);
    await expect(panel).toContainText("Measured at a nearby station: Lalbagh, Lucknow - UPPCB");
    await expect(panel).toContainText("2.4 km");
    await expect(panel).toContainText("Modelled estimate (nearest model point 3.2 km away), not a measurement.");
  });

  test("a registry place still matches as you type, and other addresses are one tap away", async ({ page }) => {
    await mockV2(page);
    await mockGeocode(page, "empty");
    await page.goto("/");
    await page.getByLabel("Search places in India").fill("Lakhnau");
    await expect(page.getByRole("list", { name: "Places found" }).getByRole("button", { name: /Lucknow/ })).toBeVisible();
    await page.getByRole("button", { name: "Search all addresses for “Lakhnau”" }).click();
    await expect(page.getByRole("alert")).toHaveText("No place in India matched. Try a nearby landmark, area or PIN code.");
  });

  test("address search failures read as plain, translated messages", async ({ page }) => {
    await mockV2(page);
    await mockGeocode(page, "down");
    await page.goto("/");
    const search = page.getByLabel("Search places in India");
    await search.fill("Koramangala");
    await search.press("Enter");
    await expect(page.getByRole("alert")).toHaveText("Address search failed. Try again.");
    await expect(page.getByText("Address search is unavailable right now.")).toHaveCount(0);
  });

  test("use my location shows what we know where I am", async ({ page, context }) => {
    await context.grantPermissions(["geolocation"]);
    await context.setGeolocation({ latitude: 26.85, longitude: 80.95, accuracy: 30 });
    await mockV2(page);
    await mockGeocode(page);
    await page.goto("/");
    await page.getByRole("button", { name: "Use my location" }).click();
    const panel = spotPanel(page);
    await expect(panel.getByRole("heading", { name: "Vidhan Sabha Marg, Hazratganj, Lucknow" })).toBeVisible();
    await expect(panel).toContainText("Your location · accurate to about 30 m");
    await expect(panel).toContainText("230 Poor");
  });

  test("location outside India or refused gives a clear next step", async ({ page, context }) => {
    await mockV2(page);
    await mockGeocode(page);
    await page.goto("/");
    await page.getByRole("button", { name: "Use my location" }).click();
    await expect(page.getByRole("alert")).toHaveText(/Location permission is off|could not find its location|took too long/);
    await context.grantPermissions(["geolocation"]);
    await context.setGeolocation({ latitude: 51.5, longitude: -0.12 });
    await page.getByRole("button", { name: "Use my location" }).click();
    await expect(page.getByRole("alert")).toHaveText(/outside India/);
  });

  test("without WebGL the map page falls back to search and lists", async ({ page }) => {
    await page.addInitScript(() => {
      const orig = HTMLCanvasElement.prototype.getContext;
      // @ts-expect-error: simulate a device whose browser cannot create a WebGL context
      HTMLCanvasElement.prototype.getContext = function (type: string, ...rest: unknown[]) {
        return /webgl/.test(type) ? null : orig.call(this, type as "2d", ...(rest as []));
      };
    });
    await mockV2(page);
    await mockGeocode(page);
    await page.goto("/");
    await expect(page.getByText("The map could not load on this device")).toBeVisible();
    await expect(page.getByRole("table").filter({ hasText: "Lucknow" })).toBeVisible();
    const search = page.getByLabel("Search places in India");
    await search.fill("Hazratganj");
    await search.press("Enter");
    await page.getByRole("list", { name: "Matching places" }).getByRole("button").first().click();
    await expect(spotPanel(page)).toContainText("230 Poor");
  });

  test("tapping the map opens the same panel for that point, named when possible", async ({ page }) => {
    await mockV2(page);
    await mockGeocode(page);
    await page.goto("/");
    const map = page.getByRole("region", { name: "Noise map", exact: true });
    await expect(map).toBeVisible();
    await page.waitForTimeout(1500); // let MapLibre finish its first render and attach the click handler
    const box = (await map.boundingBox())!;
    await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
    const panel = spotPanel(page);
    await expect(panel).toContainText("Point on the map");
    await expect(panel.getByRole("heading", { name: "Vidhan Sabha Marg, Hazratganj, Lucknow" })).toBeVisible();
    await expect(panel).toContainText("230 Poor");
  });

  test("low-bandwidth mode: search works and loaded measurements are described in words", async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem("decibreath.lowData", "1"));
    await mockV2(page);
    await mockGeocode(page);
    await page.goto("/");
    await expect(page.getByRole("button", { name: "Show map" })).toBeVisible();
    await page.getByLabel("Search places in India").fill("Lucknow");
    await page.getByRole("list", { name: "Places found" }).getByRole("button", { name: /Lucknow/ }).click();
    const detail = page.getByRole("complementary").filter({ has: page.getByRole("heading", { name: /Lucknow/ }) });
    await detail.getByRole("button", { name: "Load measurements" }).click();
    await expect(detail.getByRole("status")).toHaveText("3 measured squares. Night levels from 52.3 to 61.0 dB(A); middle value 57.5.");
  });
});
