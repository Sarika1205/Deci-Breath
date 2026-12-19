import { expect, loginAs, test, USERS } from "./fixtures";

test.describe("account", () => {
  test("create an API key, use it, and revoke it", async ({ page }) => {
    await loginAs(page, "citizen");
    await page.goto("/account");
    const keys = page.locator("section").filter({ has: page.getByRole("heading", { name: "API keys" }) });
    const name = `e2e notebook ${Date.now()}`;
    await keys.getByLabel("Key name").fill(name);
    await keys.getByRole("button", { name: "Create", exact: true }).click();
    const shown = keys.getByRole("status").filter({ hasText: "Copy this key now" });
    await expect(shown).toBeVisible();
    const key = (await shown.locator("code").innerText()).trim();
    expect(key.length).toBeGreaterThan(16);
    // The long key wraps: nothing pushes the page wider than the viewport (phones included).
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBeTruthy();
    await expect(keys.getByRole("listitem").filter({ hasText: name })).toBeVisible();

    const res = await page.request.get("/api/public/v1/cities", { headers: { "x-api-key": key } });
    expect(res.status()).toBe(200);

    await keys.getByRole("button", { name: `Revoke ${name}` }).click();
    await expect(keys.getByRole("listitem").filter({ hasText: name })).toHaveCount(0);
    const after = await page.request.get("/api/public/v1/cities", { headers: { "x-api-key": key } });
    expect(after.status()).toBe(401);
  });

  test("download all my data as JSON", async ({ page }) => {
    await loginAs(page, "citizen");
    await page.goto("/account");
    const link = page.getByRole("link", { name: "Download everything (JSON)" });
    await expect(link).toHaveAttribute("href", "/api/v1/me/export");
    const [download] = await Promise.all([page.waitForEvent("download"), link.click()]);
    expect(download.suggestedFilename()).toMatch(/export/);
    expect(await download.failure()).toBeNull();

    const res = await page.request.get("/api/v1/me/export");
    expect(res.status()).toBe(200);
    const body = (await res.json()) as { account: { email: string; role: string }; complaints: unknown[] };
    expect(body.account.email).toBe(USERS.citizen.email);
    expect(body.account.role).toBe("citizen");
    expect(Array.isArray(body.complaints)).toBeTruthy();
  });
});
