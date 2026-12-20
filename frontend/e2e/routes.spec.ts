import type { Page } from "@playwright/test";
import { expect, test } from "./fixtures";

/** Real backend (GEOCODER=stub, ROUTER=stub): type a place into one end and pick it by name. */
async function choose(page: Page, end: "From" | "To", query: string, result: RegExp) {
  const group = page.getByRole("group", { name: end, exact: true });
  await group.getByRole("searchbox", { name: end }).fill(query);
  await group.getByRole("button", { name: "Search" }).click();
  await group.getByRole("list", { name: "Matching places" }).getByRole("button", { name: result }).first().click();
  await expect(group).toContainText(result);
}

test.describe("quiet routes", () => {
  test("quiet route between two typed places", async ({ page }) => {
    await page.goto("/routes");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Walk the quieter way");
    await choose(page, "From", "T. Nagar", /T\. Nagar/);
    await choose(page, "To", "Adyar", /Adyar/);
    await expect(page).toHaveURL(/\/routes\?from=80\.\d+,13\.\d+&to=80\.\d+,13\.\d+$/);
    await expect(page.getByRole("radio", { name: "Day" })).toHaveAttribute("aria-checked", "true");
    await page.getByRole("button", { name: "Find routes" }).click();

    const list = page.getByRole("list", { name: "Routes" });
    await expect(list).toBeVisible({ timeout: 20_000 });
    const cards = list.getByRole("button");
    await expect(cards.first()).toHaveAttribute("aria-pressed", "true");
    await expect(cards.first()).toContainText(/\d+ min walk · \d+\.\d km/);
    // Modelled when the Chennai model is built, measured otherwise; never a blank card.
    await expect(cards.first()).toContainText(/Average noise|No noise/);
    if ((await cards.count()) > 1) {
      await cards.nth(1).click();
      await expect(cards.nth(1)).toHaveAttribute("aria-pressed", "true");
    }
  });

  test("a link with only a destination asks for the start", async ({ page }) => {
    await page.goto("/routes?to=80.25650,13.00120");
    await expect(page.getByRole("group", { name: "To", exact: true })).toContainText(/Stub Road|13\.0012°N/);
    await expect(page.getByText("Choose both From and To to find routes.")).toBeVisible();
    await expect(page.getByRole("button", { name: "Find routes" })).toBeDisabled();
  });
});
