import hi from "../src/locales/hi";
import { chooseCity, expect, openMapOptions, test } from "./fixtures";
import { LUCKNOW, mockV2 } from "./v2mocks";

test.describe("v2: India-wide air and noise (mocked endpoints)", () => {
  test("air layer toggle shows modelled points, freshness, legend and point details", async ({ page }) => {
    await mockV2(page);
    await page.goto("/");
    await page.getByRole("radio", { name: "Air" }).click();
    await expect(page.getByRole("heading", { name: "Air quality across India, now" })).toBeVisible();
    await expect(page.getByRole("region", { name: "Air quality map", exact: true })).toHaveCount(1);
    const controls = page.getByRole("region", { name: "Layers" });
    await expect(controls.getByText("Modelled (CAMS, ~45 km), not a measurement")).toBeVisible();
    await expect(controls.getByText(/Updated 1[12] min ago/)).toBeVisible();
    const legend = page.getByRole("complementary", { name: "Air Quality Index (NAQI)" });
    await expect(legend.getByText("Very poor")).toBeVisible();
    // The same points as a list (keyboard reachable), then the point's details panel.
    await page.getByRole("button", { name: "List view" }).click();
    const list = page.getByRole("region", { name: "Air quality points" });
    await expect(list.getByRole("table")).toBeVisible();
    await list.getByRole("button", { name: "Details for Lucknow" }).click();
    const detail = page.getByRole("complementary").filter({ has: page.getByRole("heading", { name: "Lucknow" }) });
    await expect(detail).toContainText("180 Moderate");
    await expect(detail).toContainText("Modelled (CAMS, ~45 km), not a measurement");
    await expect(detail).toContainText("PM2.5");
  });

  test("India search finds a place by alias and loads its measured cells", async ({ page }) => {
    await mockV2(page);
    await page.goto("/");
    await page.getByLabel("Search places in India").fill("Lakhnau");
    const results = page.getByRole("list", { name: "Places found" });
    await results.getByRole("button", { name: /Lucknow/ }).click();
    const detail = page.getByRole("complementary").filter({ has: page.getByRole("heading", { name: /Lucknow/ }) });
    await expect(detail).toBeVisible();
    // Noise tiers are coverage levels; India cells are all measured, so the word "modelled" never appears.
    await expect(detail).toContainText("Some coverage");
    await expect(detail).not.toContainText(/modelled/i);
    await expect(page.getByRole("complementary", { name: "Average level, dB(A)" })).toContainText("Thin data — help measure");
    await expect(detail).toContainText("42 recordings");
    // The tier is explained by both numbers (recordings AND measured squares), not left to look odd.
    await expect(detail).toContainText("Not rated “Good coverage”: that needs at least 100 recordings and 300 measured squares; this place has 42 and 3.");
    await expect(detail.getByRole("status")).toHaveText("3 measured squares shown, coloured by night level.");
    await expect(detail).toContainText("Zone unknown here, so the legal limit is not assessed.");
    // Day/night follows the time control.
    await openMapOptions(page);
    await page.getByRole("radio", { name: "Day" }).click();
    await expect(detail.getByRole("status")).toHaveText("3 measured squares shown, coloured by day level.");
  });

  test("'Is it healthy here?' answers with AQI, the forecast, best hours and nearby noise", async ({ page }) => {
    await mockV2(page);
    await page.goto(`/here?lat=${LUCKNOW.lat}&lon=${LUCKNOW.lon}`);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Is it healthy here?");
    await expect(page.getByText(/^The air is poor\./)).toBeVisible();
    await expect(page.getByText("230 Poor").first()).toBeVisible();
    await expect(page.getByText("Modelled (CAMS, ~45 km), not a measurement")).toBeVisible();
    // The heading states the real horizon of the data (48 hourly values from now reach 47 h ahead).
    await expect(page.getByRole("heading", { name: /^Forecast for the next 47 h \(until / })).toBeVisible();
    await page.locator("summary", { hasText: "Forecast for the next 47 h" }).click(); // hour-by-hour runs sit in a disclosure
    await expect(page.getByRole("list", { name: /^Forecast for the next 47 h/ }).getByRole("listitem").first()).toBeVisible();
    const best = page.getByRole("list", { name: "Best hours to be outdoors" });
    await expect(best.getByRole("listitem")).toHaveCount(3);
    await expect(best).toContainText("55 Satisfactory");
    await expect(best).toContainText("60 Satisfactory");
    await expect(best).toContainText("70 Satisfactory");
    const noise = page.getByRole("list", { name: "Noise nearby" });
    await expect(noise).toContainText("from 7 recordings");
    // The matched place comes with how far its nearest recording is (no district boundaries in the data).
    await expect(page.getByText("nearest recording 120 m away")).toBeVisible();
    await expect(page.getByText("Zone unknown here, so the legal limit is not assessed.")).toBeVisible();
    await expect(page.getByRole("heading", { name: "What is measured and what is modelled" })).toBeVisible();
    await expect(page.getByRole("link", { name: "Help measure here" })).toHaveAttribute("href", "/record");
    await expect(page.getByText(/over the limit/i)).toHaveCount(0);
    await expect(page.getByText(/not a Government of India service/)).toBeVisible();
  });

  test("low-bandwidth mode keeps the map unloaded until asked, and persists", async ({ page }) => {
    await mockV2(page);
    await page.goto("/");
    await expect(page.getByRole("region", { name: "Noise map", exact: true })).toHaveCount(1);
    await page.getByRole("button", { name: "Settings" }).click();
    await page.getByRole("checkbox", { name: "Low-bandwidth mode" }).check();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("button", { name: "Show map" })).toBeVisible();
    await expect(page.getByRole("region", { name: "Noise map", exact: true })).toHaveCount(0);
    await expect(page.getByRole("table").filter({ hasText: "Lucknow" })).toBeVisible();
    await page.reload();
    await expect(page.getByRole("button", { name: "Show map" })).toBeVisible();
    await page.getByRole("button", { name: "Show map" }).click();
    await expect(page.getByRole("region", { name: "Noise map", exact: true })).toHaveCount(1);
    await page.getByRole("button", { name: "Settings" }).click();
    await page.getByRole("checkbox", { name: "Low-bandwidth mode" }).uncheck();
    expect(await page.evaluate(() => localStorage.getItem("anila.lowData"))).toBe("0");
  });

  test("language switch to Hindi translates the UI, marks it machine-assisted and persists", async ({ page }) => {
    await mockV2(page);
    await page.goto("/");
    await page.getByRole("button", { name: "Settings" }).click();
    const lang = page.getByRole("combobox", { name: "Language" });
    await expect(lang.locator("option[value=hi]")).toHaveText(/machine-assisted, needs native review/);
    await lang.selectOption("hi");
    await expect(page.locator("html")).toHaveAttribute("lang", "hi");
    await expect(page.getByRole("navigation", { name: hi.nav.main }).getByRole("link", { name: hi.nav.map })).toBeVisible();
    await page.reload();
    await expect(page.locator("html")).toHaveAttribute("lang", "hi");
    await expect(page.getByRole("radio", { name: hi.layer.air })).toBeVisible();
  });

  test("air endpoints warming up (503) and places missing (404) degrade without crashing", async ({ page }) => {
    await mockV2(page, { air: "warming", places: "missing" });
    await page.goto("/");
    await expect(page.getByText("India-wide places are not available yet.").first()).toBeVisible();
    await page.getByRole("radio", { name: "Air" }).click();
    await expect(page.getByText("Air quality data is warming up. Try again in a few minutes.").first()).toBeVisible();
    await page.goto(`/here?lat=${LUCKNOW.lat}&lon=${LUCKNOW.lon}`);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Is it healthy here?");
    await expect(page.getByText("Air quality data is warming up. Try again in a few minutes.")).toBeVisible();
    await expect(page.getByText("Noise data for this spot is not available yet.")).toBeVisible();
    await expect(page.getByRole("link", { name: "Help measure here" })).toBeVisible();
  });

  test("new controls fit a 390 px phone without horizontal overflow", async ({ page }) => {
    await mockV2(page);
    await page.setViewportSize({ width: 390, height: 844 });
    for (const path of ["/", `/here?lat=${LUCKNOW.lat}&lon=${LUCKNOW.lon}`, "/sources"]) {
      await page.goto(path);
      await expect(page.getByRole("heading").first()).toBeVisible();
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect(overflow, path).toBeLessThanOrEqual(0);
    }
  });
});

test.describe("v2: city model not built (mocked surface)", () => {
  // The app's service worker fetches surfaces itself (runtime cache), which page.route cannot see.
  test.use({ serviceWorkers: "block" });

  test("a city whose noise model is not built says so, not 'too few measurements'", async ({ page }) => {
    await mockV2(page);
    await page.route(/\/api\/v1\/cities\/[a-z]+\/surface\/\w+$/, (route) =>
      route.fulfill({ status: 503, contentType: "application/json", body: JSON.stringify({ detail: "The model for this city is still being built." }) }));
    await page.goto("/");
    await chooseCity(page);
    await openMapOptions(page);
    const controls = page.getByRole("region", { name: "Layers" });
    await expect(controls.getByRole("status").filter({ hasText: "has not been built yet" })).toBeVisible();
    await expect(controls.getByText(/Too few measurements at this hour/)).toHaveCount(0);
  });
});
