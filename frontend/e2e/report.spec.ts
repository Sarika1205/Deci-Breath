import { expect, test, TNAGAR } from "./fixtures";

const REPORT_TIMEOUT = { timeout: 20_000 };

test.describe("address report", () => {
  test("address report flow shows day and night against the legal limits", async ({ page }) => {
    await page.goto(`/report?lat=${TNAGAR.lat}&lon=${TNAGAR.lon}&label=T.%20Nagar`);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("T. Nagar");
    const night = page.getByRole("group", { name: "At night" });
    const day = page.getByRole("group", { name: "By day" });
    await expect(night).toBeVisible(REPORT_TIMEOUT);
    await expect(day).toBeVisible();
    await expect(night).toContainText(/Limit: \d+ dB\(A\)/);
    await expect(day).toContainText(/Limit: \d+ dB\(A\)/);
    await expect(night).toContainText(/Confidence: /);
    await expect(page.getByText("Zone:", { exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { name: "What this is based on" })).toBeVisible();
  });

  test("search an address and open its report", async ({ page }) => {
    await page.goto("/report");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("What is it like here?");
    await page.getByRole("searchbox", { name: "Which place?" }).fill("T. Nagar");
    await page.getByRole("button", { name: "Search" }).click();
    const results = page.getByRole("list", { name: "Matching places" });
    await expect(results.getByRole("button").first()).toBeVisible();
    await results.getByRole("button", { name: /T\. Nagar/ }).first().click();
    await expect(page).toHaveURL(/\/report\?lat=13\.\d+&lon=80\.\d+&label=/);
    await expect(page.getByRole("heading", { level: 1 })).toContainText("T. Nagar");
    await expect(page.getByRole("group", { name: "At night" })).toBeVisible(REPORT_TIMEOUT);
    await expect(page.getByRole("group", { name: "By day" })).toBeVisible();
  });

  test("share link reopens the same report", async ({ page, context, browserName }) => {
    if (browserName === "chromium") await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    // Use the clipboard path everywhere: a native share sheet would wait for a person.
    await page.addInitScript(() => { Object.defineProperty(navigator, "share", { value: undefined, configurable: true }); });
    await page.goto(`/report?lat=${TNAGAR.lat}&lon=${TNAGAR.lon}&label=Shared%20spot`);
    const share = page.getByRole("button", { name: "Share this report" });
    await expect(share).toBeVisible(REPORT_TIMEOUT);
    const [res] = await Promise.all([
      page.waitForResponse((r) => r.url().endsWith("/api/v1/reports/share") && r.request().method() === "POST"),
      share.click(),
    ]);
    expect(res.status()).toBe(201);
    const { slug, label } = (await res.json()) as { slug: string; label: string };
    expect(label).toBe("Shared spot");
    await page.goto(`/r/${slug}`);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Shared spot");
    await expect(page.getByRole("group", { name: "At night" })).toBeVisible(REPORT_TIMEOUT);
  });
});
