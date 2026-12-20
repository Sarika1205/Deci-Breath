/**
 * Quiet routes anywhere in India, with typed addresses (mocked API: geocoder, reverse names and
 * routes). The real-backend journey lives in routes.spec.ts.
 */
import type { Page, Route } from "@playwright/test";
import { expect, test } from "./fixtures";

const HAZRATGANJ = { lat: 26.8503, lon: 80.9462, label: "Hazratganj, Lucknow, Uttar Pradesh, 226001, India" };
const CHARBAGH = { lat: 26.8320, lon: 80.9230, label: "Charbagh, Lucknow, Uttar Pradesh, 226004, India" };

const line = (a: { lat: number; lon: number }, b: { lat: number; lon: number }, bend = 0) =>
  Array.from({ length: 9 }, (_, k) => [a.lon + ((b.lon - a.lon) * k) / 8 + (k % 2 ? bend : 0), a.lat + ((b.lat - a.lat) * k) / 8]);

/** Measured basis: the direct route is 82% measured, the other only 20% (so: no "quietest"). */
const ROUTES = {
  band: "day", basis: "measured",
  routes: [
    { geometry: { type: "LineString", coordinates: line(HAZRATGANJ, CHARBAGH) }, distance_m: 3120, duration_s: 2346, exposure_leq_db: 68.4, loud_share: 0.61, coverage: 0.82, profile_db: [], extra_minutes: 0, quieter_by_db: null, comparable: true, tags: ["fastest"], basis: "measured", measured_cells: 14 },
    { geometry: { type: "LineString", coordinates: line(HAZRATGANJ, CHARBAGH, 0.002) }, distance_m: 3590, duration_s: 2699, exposure_leq_db: 61.0, loud_share: 0, coverage: 0.2, profile_db: [], extra_minutes: 5.9, quieter_by_db: null, comparable: false, tags: [], basis: "measured", measured_cells: 3 },
  ],
  air: { status: "ok", provenance: "modelled", naqi: 182, category: "moderate", prominent: "pm25", grid_points: 1 },
};

const json = (route: Route, body: unknown, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });

async function mockRoutes(page: Page, routes: (route: Route) => unknown = (r) => json(r, ROUTES)) {
  const calls: URL[] = [];
  await page.route(/\/api\/v1\/geocode(\?|\/reverse\?)/, (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith("/reverse")) return json(route, { lat: Number(url.searchParams.get("lat")), lon: Number(url.searchParams.get("lon")), label: "Hazratganj, Lucknow" });
    const q = (url.searchParams.get("q") ?? "").toLowerCase();
    return json(route, q.includes("charbagh") ? [CHARBAGH] : q.includes("hazrat") ? [HAZRATGANJ] : []);
  });
  await page.route(/\/api\/v1\/routes\/quiet\?/, (route) => { calls.push(new URL(route.request().url())); return routes(route); });
  return calls;
}

async function choose(page: Page, end: "From" | "To", query: string, result: RegExp) {
  const group = page.getByRole("group", { name: end, exact: true });
  await group.getByRole("searchbox", { name: end }).fill(query);
  await group.getByRole("button", { name: "Search" }).click();
  await group.getByRole("list", { name: "Matching places" }).getByRole("button", { name: result }).click();
  await expect(group).toContainText(result);
}

test.describe("quiet routes anywhere in India (mocked API)", () => {
  test("typed From and To outside the modelled cities give honest measured routes and air", async ({ page }) => {
    const calls = await mockRoutes(page);
    await page.goto("/routes");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Walk the quieter way");
    const find = page.getByRole("button", { name: "Find routes" });
    await expect(find).toBeDisabled();
    await choose(page, "From", "Hazratganj", /Hazratganj, Lucknow/);
    await choose(page, "To", "Charbagh", /Charbagh, Lucknow/);
    await expect(page).toHaveURL(/\/routes\?from=80\.94620,26\.85030&to=80\.92300,26\.83200$/);
    await find.click();

    const list = page.getByRole("list", { name: "Routes" });
    await expect(list).toBeVisible();
    expect(calls).toHaveLength(1);
    expect(calls[0].searchParams.get("origin")).toBe("80.94620,26.85030");
    expect(calls[0].searchParams.get("destination")).toBe("80.92300,26.83200");
    expect(calls[0].searchParams.get("when")).toBe("day");
    const cards = list.getByRole("button");
    await expect(cards).toHaveCount(2);
    await expect(cards.first()).toHaveAttribute("aria-pressed", "true");
    await expect(cards.first()).toContainText("Fastest");
    await expect(cards.first()).toContainText("39 min walk · 3.1 km");
    await expect(cards.first()).toContainText("Average noise where measured: 68.4 dB(A) · measured on 82% of the route");
    await expect(cards.first()).toContainText("Loud (65 dB or more) on 61% of the part with data");
    await expect(cards.first()).toContainText("Measured squares along the way: 14");
    // Too little data on the second route: no "quietest", no "quieter" claim.
    await expect(cards.nth(1)).toContainText("Route 2");
    await expect(cards.nth(1)).toContainText("Too little of this route has data to compare it with the others.");
    await expect(page.getByText(/quieter than the fastest/)).toHaveCount(0);
    await expect(page.getByText("Quietest", { exact: true })).toHaveCount(0);
    await cards.nth(1).click();
    await expect(cards.nth(1)).toHaveAttribute("aria-pressed", "true");

    await expect(page.getByText(/Noise here comes only from phone measurements/)).toBeVisible();
    const air = page.getByRole("region", { name: "Air on this walk" });
    await expect(air).toContainText("182 Moderate");
    await expect(air).toContainText("Modelled (CAMS, about 45 km grid), not a measurement.");
    await expect(page.getByText(/legal limit is not assessed/)).toBeVisible();
    await expect(page.getByRole("link", { name: "Record noise on your walk" })).toHaveAttribute("href", "/record");

    // Night is a new question: old results go away until asked again.
    await page.getByRole("radio", { name: "Night" }).click();
    await expect(list).toHaveCount(0);
    await find.click();
    await expect(list).toBeVisible();
    expect(calls[1].searchParams.get("when")).toBe("night");
  });

  test("swap, too far, same place and no-data routes are explained in plain words", async ({ page }) => {
    const calls = await mockRoutes(page, (r) => json(r, { ...ROUTES, routes: ROUTES.routes.map((x) => ({ ...x, exposure_leq_db: null, loud_share: null, coverage: 0, measured_cells: 0, comparable: false })) }));
    await page.goto("/routes?from=80.94620,26.85030&to=77.20900,28.61390");
    await expect(page.getByRole("group", { name: "From", exact: true })).toContainText("Hazratganj, Lucknow");
    await page.getByRole("button", { name: "Find routes" }).click();
    await expect(page.getByRole("alert")).toHaveText("These places are 417 km apart. Walking routes are limited to 25 km.");
    expect(calls).toHaveLength(0);

    await page.goto("/routes?from=80.94620,26.85030&to=80.94621,26.85031");
    await page.getByRole("button", { name: "Find routes" }).click();
    await expect(page.getByRole("alert")).toHaveText("From and To are the same place. Choose a different destination.");

    await page.goto("/routes?from=80.94620,26.85030&to=80.92300,26.83200");
    await page.getByRole("button", { name: "Swap From and To" }).click();
    await expect(page).toHaveURL(/\?from=80\.92300,26\.83200&to=80\.94620,26\.85030$/);
    await page.getByRole("button", { name: "Find routes" }).click();
    await expect(page.getByText("No noise measurements on these routes yet, so we cannot say which is quieter.")).toBeVisible();
    await expect(page.getByRole("list", { name: "Routes" }).getByRole("button").first()).toContainText("No noise measurements on this route yet.");
    expect(calls[0].searchParams.get("origin")).toBe("80.92300,26.83200");
  });

  test("router failure and no route found show friendly messages with retry", async ({ page }) => {
    let fail = true;
    await mockRoutes(page, (r) => (fail ? json(r, { detail: "The routing service didn't answer." }, 502) : json(r, { band: "day", basis: "measured", routes: [], air: null })));
    await page.goto("/routes?from=80.94620,26.85030&to=80.92300,26.83200");
    await page.getByRole("button", { name: "Find routes" }).click();
    await expect(page.getByText("The walking-route service did not answer. Try again in a minute.")).toBeVisible();
    fail = false;
    await page.getByRole("button", { name: "Try again" }).click();
    await expect(page.getByText("No walking routes found between these places.")).toBeVisible();
  });

  test("'Use my location' fills From without touching the map", async ({ page, context }) => {
    await context.grantPermissions(["geolocation"]);
    await context.setGeolocation({ latitude: HAZRATGANJ.lat, longitude: HAZRATGANJ.lon, accuracy: 20 });
    await mockRoutes(page);
    await page.goto("/routes");
    const from = page.getByRole("group", { name: "From", exact: true });
    await from.getByRole("button", { name: "Use my location" }).click();
    await expect(from).toContainText("Hazratganj, Lucknow");
    await expect(from).toContainText("accurate to about 20 m");
    // "To" is a destination: no "my location" there.
    await expect(page.getByRole("group", { name: "To", exact: true }).getByRole("button", { name: "Use my location" })).toHaveCount(0);
  });

  test("results fit a 390 px phone without horizontal overflow", async ({ page }) => {
    await mockRoutes(page);
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/routes?from=80.94620,26.85030&to=80.92300,26.83200");
    await page.getByRole("button", { name: "Find routes" }).click();
    await expect(page.getByRole("list", { name: "Routes" })).toBeVisible();
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBeLessThanOrEqual(0);
  });
});
