import { accountLink, expect, loginAs, registerViaApi, test, TNAGAR, uniqueEmail } from "./fixtures";

const complaintForm = {
  category: "loudspeaker",
  lat: String(TNAGAR.lat),
  lon: String(TNAGAR.lon),
  occurred_at: new Date().toISOString(),
  description: "Loudspeaker audible with windows shut.",
};

test.describe("complaints", () => {
  test("verified citizen files a complaint and sees it in their account", async ({ page }) => {
    await loginAs(page, "citizen");
    await page.goto(`/complain?lat=${TNAGAR.lat}&lon=${TNAGAR.lon}`);
    await expect(page.getByRole("heading", { name: "Report a noise problem" })).toBeVisible();
    await page.getByRole("radio", { name: "Construction" }).check();
    // Validation first: the description is required in practice.
    await page.getByRole("button", { name: "Send report" }).click();
    await expect(page.getByRole("alert").filter({ hasText: "at least 10 characters" })).toBeVisible();
    await page.getByLabel("What happened", { exact: true }).fill(`Piling rig running past midnight (e2e ${Date.now()}).`);
    await page.getByRole("button", { name: "Send report" }).click();
    await expect(page.getByRole("heading", { name: "Report sent" })).toBeVisible({ timeout: 15_000 });
    await expect(page.getByRole("status").filter({ hasText: /case MNM-/i })).toBeVisible();

    await page.getByRole("main").getByRole("link", { name: "Account" }).click();
    await expect(page).toHaveURL(/\/account$/);
    const mine = page.locator("section").filter({ has: page.getByRole("heading", { name: "My complaints" }) });
    await expect(mine.getByRole("listitem").filter({ hasText: "Construction" }).first()).toBeVisible();
  });

  test("anonymous visitor is asked to sign in and the API refuses the complaint", async ({ page }) => {
    await page.goto("/complain");
    await expect(page.getByRole("heading", { name: "Report a noise problem" })).toBeVisible();
    await expect(page.getByText("Sign in to report a noise problem.")).toBeVisible();
    await expect(page.getByRole("main").getByRole("link", { name: "Sign in" })).toHaveAttribute("href", "/signin?next=/complain");
    await expect(page.getByRole("button", { name: "Send report" })).toHaveCount(0);
    const res = await page.request.post("/api/v1/complaints", { multipart: complaintForm });
    expect(res.status()).toBe(401);
  });

  test("unverified account cannot complain until the email is confirmed", async ({ page }) => {
    // Registering with the page's own cookie jar signs the browser in, unverified.
    await registerViaApi(page.request, uniqueEmail("unverified"), "Unverified-Resident-1");
    await page.goto("/complain");
    await expect(accountLink(page)).toBeVisible();
    await expect(page.getByText("Check your inbox to confirm your email.")).toBeVisible();
    await expect(page.getByRole("button", { name: "Send report" })).toHaveCount(0);
    const csrf = (await page.context().cookies()).find((c) => c.name === "decibreath_csrf")?.value ?? "";
    const res = await page.request.post("/api/v1/complaints", { multipart: complaintForm, headers: { "x-csrf-token": decodeURIComponent(csrf) } });
    expect(res.status()).toBe(403);
    expect(await res.text()).toContain("Confirm your email address first.");
  });
});
