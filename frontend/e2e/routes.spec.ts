import type { Page } from "@playwright/test";
import { expect, test } from "./fixtures";

/** Search on the report page and pick the nth result; returns the chosen point from the URL. */
async function searchPlace(page: Page, query: string, nth: number) {
  await page.goto("/report");
  await page.getByLabel("Address or landmark in Chennai").fill(query);
  await page.getByRole("button", { name: "Search" }).click();
  const results = page.getByRole("list", { name: "Search results" }).getByRole("button");
  await expect(results.nth(nth)).toBeVisible();
  await results.nth(nth).click();
  await expect(page).toHaveURL(/\/report\?lat=/);
  const url = new URL(page.url());
  return { lat: url.searchParams.get("lat")!, lon: url.searchParams.get("lon")! };
}

test.describe("quiet routes", () => {
  test("quiet route between two searched points", async ({ page }) => {
    const from = await searchPlace(page, "T. Nagar", 0);
    const to = await searchPlace(page, "Mylapore", 1);
    expect(to).not.toEqual(from);

    // The report links straight to routes with its place as the destination.
    const routeLink = page.locator('main a[href^="/routes?to="]');
    await expect(routeLink).toBeVisible({ timeout: 20_000 });
    await routeLink.click();
    await expect(page).toHaveURL(/\/routes\?to=80\.\d+,1[23]\.\d+$/);
    await expect(page.getByText("Tap the map to set From.")).toBeVisible();

    await page.goto(`/routes?from=${from.lon},${from.lat}&to=${to.lon},${to.lat}`);
    const panel = page.getByRole("region", { name: "Walk the quieter way" });
    await expect(panel).toContainText(`From: ${Number(from.lat).toFixed(4)}, ${Number(from.lon).toFixed(4)}`);
    await expect(panel.getByRole("radio", { name: "Day" })).toHaveAttribute("aria-checked", "true");
    await panel.getByRole("button", { name: "Find routes" }).click();
    const routes = panel.getByRole("listbox", { name: "Routes" });
    await expect(routes).toBeVisible({ timeout: 20_000 });
    const options = routes.getByRole("option");
    await expect(options.first()).toHaveAttribute("aria-selected", "true");
    await expect(options.first()).toContainText("Average exposure");
    await expect(options.first()).toContainText(/\d+ min · \d+\.\d km/);
    if ((await options.count()) > 1) {
      await options.nth(1).click();
      await expect(options.nth(1)).toHaveAttribute("aria-selected", "true");
    }
  });
});
