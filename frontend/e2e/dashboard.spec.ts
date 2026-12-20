import { accountLink, expect, loginAs, test } from "./fixtures";

test.describe("official dashboard", () => {
  test("citizen cannot open the dashboard", async ({ page }) => {
    await loginAs(page, "citizen");
    await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Dashboard" })).toHaveCount(0);
    await page.goto("/dashboard");
    await expect(page).toHaveURL(/\/signin\?next=\/dashboard$/);
    await expect(page.getByRole("heading", { name: "Noise cell dashboard" })).toHaveCount(0);
    expect((await page.request.get("/api/v1/dashboard/chennai/cases")).status()).toBe(403);
    expect((await page.request.get("/api/v1/dashboard/chennai/overview")).status()).toBe(403);
  });

  test("official triages the seeded case and records a note", async ({ page, isMobile }) => {
    // Mutates the shared seeded case: run once (desktop) so the two projects never race on it.
    test.skip(isMobile, "shared seeded case is triaged by the desktop project only");
    await loginAs(page, "official");
    await page.goto("/dashboard");
    await expect(page.getByRole("heading", { name: "Noise cell dashboard" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Triage queue" })).toBeVisible();
    const caseButton = page.getByRole("button", { name: /\d+ reports?$/ }).first();
    await expect(caseButton).toBeVisible({ timeout: 15_000 });
    await caseButton.click();
    await expect(caseButton).toHaveAttribute("aria-expanded", "true");

    const card = page.locator("article.card");
    const moves = card.getByRole("group", { name: "Move case to" });
    await expect(moves.getByRole("button").first()).toBeVisible();
    // Prefer a transition that keeps the case in the open queue.
    const next = moves.getByRole("button").filter({ hasNotText: /^(Resolved|Rejected)$/ }).first();
    const target = (await next.innerText()).trim();
    const note = `Inspection booked by e2e ${Date.now()}`;
    await card.getByLabel("Note for the case history (optional)").fill(note);
    await next.click();

    await expect(card.getByRole("heading", { level: 3 })).toContainText(`· ${target}`);
    await expect(card.getByRole("listitem").filter({ hasText: note })).toContainText(`→ ${target}`);
    await expect(page.getByRole("status").getByText(new RegExp(`: ${target}$`))).toBeVisible();
  });

  test("official reaches the dashboard from the navigation", async ({ page, isMobile }) => {
    await loginAs(page, "official");
    if (isMobile) {
      await accountLink(page).click();
      await expect(page.getByRole("navigation", { name: "More in Deci-Breath" }).getByRole("link", { name: "Admin" })).toHaveCount(0);
      await page.getByRole("navigation", { name: "More in Deci-Breath" }).getByRole("link", { name: "Dashboard" }).click();
    } else {
      await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Dashboard" }).click();
    }
    await expect(page.getByRole("heading", { name: "Noise cell dashboard" })).toBeVisible();
  });

  test("evidence pack downloads as PDF and CSV", async ({ page }) => {
    await loginAs(page, "official");
    await page.goto("/dashboard");
    await expect(page.getByRole("heading", { name: /Ranked hotspots/ })).toBeVisible();
    const pdf = page.getByRole("link", { name: "PDF", exact: true }).first();
    await expect(pdf).toBeVisible({ timeout: 20_000 });
    await expect(pdf).toHaveAttribute("download", "");
    // The hotspots table scrolls inside its own box; the page itself never scrolls sideways on a phone.
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBeTruthy();
    // Every row names a real zone class (or "—"), never a raw i18n key.
    await expect(page.getByRole("cell", { name: /^zone\./ })).toHaveCount(0);

    const [pdfDownload] = await Promise.all([page.waitForEvent("download"), pdf.click()]);
    expect(pdfDownload.suggestedFilename()).toMatch(/^decibreath-hotspot-\d+-run\d+\.pdf$/);
    expect(await pdfDownload.failure()).toBeNull();

    const csv = page.getByRole("link", { name: "CSV", exact: true }).first();
    const [csvDownload] = await Promise.all([page.waitForEvent("download"), csv.click()]);
    expect(csvDownload.suggestedFilename()).toMatch(/^decibreath-hotspot-\d+-run\d+\.csv$/);
    expect(await csvDownload.failure()).toBeNull();

    // Same requests over HTTP to check the content types and bodies.
    const pdfRes = await page.request.get((await pdf.getAttribute("href"))!);
    expect(pdfRes.headers()["content-type"]).toBe("application/pdf");
    expect((await pdfRes.text()).startsWith("%PDF")).toBeTruthy();
    const csvRes = await page.request.get((await csv.getAttribute("href"))!);
    expect(csvRes.headers()["content-type"]).toMatch(/^text\/csv/);
    expect(csvRes.headers()["content-disposition"]).toMatch(/attachment; filename="decibreath-hotspot-\d+-run\d+\.csv"/);
    expect((await csvRes.text()).length).toBeGreaterThan(0);
  });
});
