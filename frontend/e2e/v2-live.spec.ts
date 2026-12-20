/**
 * v2 against the real API (no mocks): the committed India noise artifacts in data/india are served
 * by /api/v1/places, and the air API answers "warming up" because CI never calls Open-Meteo
 * (AIR_REFRESH=0). These catch contract drift between the frontend and the backend.
 */
import { expect, test } from "./fixtures";

const API = "http://localhost:8000/api/v1";

test.describe("v2 against the real API", () => {
  test("places API serves the committed India registry", async ({ request }) => {
    const list = await request.get(`${API}/places`, { params: { q: "poona" } });
    expect(list.ok()).toBeTruthy();
    const body = await list.json();
    expect(body.total).toBeGreaterThanOrEqual(1);
    const pune = body.items.find((p: { id: string }) => p.id === "pune");
    expect(pune.tier).toBe("measured");
    expect(pune.stats.publishable_cells).toBeGreaterThan(0);

    const cells = await (await request.get(`${API}/places/pune/cells`)).json();
    expect(cells.basis).toBe("measured");
    expect(cells.columns).toEqual(["lon", "lat", "laeq_day", "laeq_night", "n_tracks_day", "n_tracks_night"]);
    expect(cells.rows.length).toBe(pune.stats.publishable_cells);

    expect((await request.get(`${API}/places/at`, { params: { lat: 51.5, lon: -0.1 } })).status()).toBe(422);
    expect((await request.get(`${API}/places/no-such-place`)).status()).toBe(404);
  });

  test("air API says warming up when no snapshot exists", async ({ request }) => {
    const r = await request.get(`${API}/air/at`, { params: { lat: 28.61, lon: 77.21 } });
    expect(r.status()).toBe(503);
    expect((await r.json()).status).toBe("warming_up");
  });

  test("search a real place, see coverage and measured cell counts", async ({ page }) => {
    await page.goto("/");
    await page.getByLabel("Search places in India").fill("Poona");
    await page.getByRole("list", { name: "Places found" }).getByRole("button", { name: /Pune/ }).click();
    const detail = page.getByRole("complementary").filter({ has: page.getByRole("heading", { name: /Pune/ }) });
    await expect(detail).toContainText("Some coverage");
    await expect(detail).not.toContainText(/modelled/i);
    await expect(detail).toContainText(/90 recordings · 229 measured squares/);
  });

  test("air & noise here (the address report) degrades gracefully while air is warming up", async ({ page }) => {
    await page.goto("/here?lat=18.52&lon=73.85&name=Pune");
    await expect(page).toHaveURL(/\/report\?lat=18\.52&lon=73\.85&label=Pune$/);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Pune");
    await expect(page.getByRole("region", { name: "Air right now" })).toContainText("Air quality data is warming up. Try again in a few minutes.");
    await expect(page.getByRole("region", { name: "Noise measured nearby" })).toBeVisible();
    await expect(page.locator("body")).not.toContainText(/over the limit/i);
  });
});
