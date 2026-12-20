import { accountLink, expect, linkFrom, loginAs, loginWith, registerViaApi, signinLink, test, uniqueEmail, USERS, waitForMail } from "./fixtures";

test.describe("accounts", () => {
  test("sign-in validates before submitting", async ({ page }) => {
    await page.goto("/signin");
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    await expect(page.getByText("Enter your email address.")).toBeVisible();
    await expect(page.getByText("Enter your password.")).toBeVisible();
    await expect(page).toHaveURL(/\/signin$/);
  });

  test("wrong password shows an error and stays signed out", async ({ page }) => {
    await page.goto("/signin");
    await page.getByLabel("Email").fill(USERS.citizen.email);
    await page.getByLabel("Password", { exact: true }).fill("not-the-right-password");
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    await expect(page.getByRole("alert")).toContainText("That email and password don't match.");
    await expect(page).toHaveURL(/\/signin$/);
    await expect(signinLink(page)).toBeVisible();
  });

  test("sign in and sign out", async ({ page }) => {
    await loginAs(page, "citizen");
    await accountLink(page).click();
    await expect(page).toHaveURL(/\/account$/);
    await expect(page.getByText(USERS.citizen.email)).toBeVisible();
    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page).toHaveURL(/\/signin/);
    await expect(signinLink(page)).toBeVisible();
    expect((await page.request.get("/api/v1/auth/me")).status()).toBe(401);
  });

  test("register, confirm the email from the inbox, and end up signed in", async ({ page, request }) => {
    const email = uniqueEmail("register");
    await page.goto("/register");
    await expect(page.getByRole("heading", { name: "Create an account" })).toBeVisible();
    await page.getByLabel("Your name").fill("Asha E2E");
    await page.getByLabel("Email").fill(email);
    await page.getByLabel("Password", { exact: true }).fill("Calm-Evenings-2027");
    await page.getByRole("button", { name: "Create account" }).click();
    await expect(page.getByRole("status").filter({ hasText: "Check your inbox to confirm your email." })).toBeVisible();
    await expect(accountLink(page)).toBeVisible();

    const mail = await waitForMail(request, email, /Confirm your email/);
    await page.goto(linkFrom(mail, "/verify"));
    await expect(page.getByText("Email confirmed. You can now file complaints.")).toBeVisible();

    await page.goto("/account");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Asha E2E");
    await expect(page.getByText(email)).toBeVisible();
    await expect(page.getByRole("note").filter({ hasText: "Check your inbox" })).toHaveCount(0);
    await page.goto("/complain");
    await expect(page.getByRole("button", { name: "Send report" })).toBeVisible();
  });

  test("reset a forgotten password from the emailed link", async ({ page, request }) => {
    const email = uniqueEmail("reset");
    await registerViaApi(request, email, "Old-Password-Was-Fine");
    await page.goto("/signin");
    await page.getByRole("link", { name: "Forgot password?" }).click();
    await expect(page.getByRole("heading", { name: "Reset your password" })).toBeVisible();
    await page.getByLabel("Email").fill(email);
    await page.getByRole("button", { name: "Email me a link" }).click();
    await expect(page.getByText("If that address has an account, a reset link is on its way.")).toBeVisible();

    const mail = await waitForMail(request, email, /Reset your Deci-Breath password/);
    await page.goto(linkFrom(mail, "/reset"));
    await expect(page.getByRole("heading", { name: "Choose a new password" })).toBeVisible();
    await page.getByLabel("Password", { exact: true }).fill("Brand-New-Quiet-2027");
    await page.getByRole("button", { name: "Choose a new password" }).click();
    await expect(page.getByText("Password changed. Sign in with your new password.")).toBeVisible();

    await loginWith(page, email, "Brand-New-Quiet-2027");
  });
});
