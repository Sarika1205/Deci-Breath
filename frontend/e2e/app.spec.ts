import { expect, test } from "@playwright/test";

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("maunam.onboarded", "1"));
});

test("map loads with legend and time control", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("region", { name: /map/i })).toBeVisible();
  await expect(page.getByRole("radiogroup", { name: /time/i })).toBeVisible();
  await expect(page.getByText(/dB\(A\)/).first()).toBeVisible();
});

test("address report flow shows day and night", async ({ page }) => {
  await page.goto("/report?lat=13.0418&lon=80.2337&label=T.%20Nagar");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("T. Nagar");
  await expect(page.getByText(/night/i).first()).toBeVisible();
});

test("sign-in validates before submitting", async ({ page }) => {
  await page.goto("/signin");
  await page.getByRole("button", { name: /sign in/i }).click();
  await expect(page.getByText(/enter your email/i)).toBeVisible();
});
