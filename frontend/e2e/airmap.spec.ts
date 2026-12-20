/** Map page, air layer: legend, status line, city list (sort, filter) and the point details. Mocked API. */
import { expect, test } from "./fixtures";
import { mockV2 } from "./v2mocks";

test.describe("Map air layer (mocked)", () => {
  test("legend explains colours, grey and the model; list sorts and filters cities", async ({ page }) => {
    await mockV2(page);
    await page.goto("/");
    await page.getByRole("radio", { name: "Air" }).click();
    const legend = page.getByRole("complementary", { name: "Air Quality Index (NAQI)" });
    await expect(legend).toContainText("Very poor 301–400");
    await expect(legend).toContainText("No data");
    await expect(legend).toContainText("Modelled, not measured. About 45 km per point.");
    await expect(page.getByRole("region", { name: "Layers" }).getByText(/^Values for .* IST$/)).toBeVisible();

    await page.getByRole("button", { name: "List view" }).click();
    const list = page.getByRole("region", { name: "Air quality points" });
    const names = list.getByRole("button", { name: /^Details for / });
    await expect(names).toHaveText(["Delhi", "Lucknow", "Chennai"]);
    await list.getByRole("combobox").selectOption("name");
    await expect(names).toHaveText(["Chennai", "Delhi", "Lucknow"]);
    await list.getByPlaceholder("Filter cities").fill("luck");
    await expect(names).toHaveText(["Lucknow"]);
    await list.getByPlaceholder("Filter cities").fill("zzz");
    await expect(list.getByText("No city matches.")).toBeVisible();
    await expect(list.getByRole("link", { name: /Air & noise here/ })).toHaveAttribute("href", "/report");
  });

  test("point details give units, the hour and the main pollutant by its real name", async ({ page }) => {
    await mockV2(page);
    await page.goto("/");
    await page.getByRole("radio", { name: "Air" }).click();
    await page.getByRole("button", { name: "List view" }).click();
    await page.getByRole("region", { name: "Air quality points" }).getByRole("button", { name: "Details for Delhi" }).click();
    const detail = page.getByRole("complementary").filter({ has: page.getByRole("heading", { name: "Delhi" }) });
    await expect(detail).toContainText("320 Very poor");
    await expect(detail).toContainText("Main pollutant: PM2.5");
    await expect(detail.getByRole("row", { name: /PM10/ })).toContainText("300.0 µg/m³");
    await expect(detail.getByRole("row", { name: /^CO/ })).toContainText("2.00 mg/m³");
    await expect(detail).toContainText("The AQI uses 24-hour averages");
  });
});
