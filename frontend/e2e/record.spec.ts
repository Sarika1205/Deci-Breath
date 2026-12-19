import { expect, loginAs, test, TNAGAR } from "./fixtures";

// Chromium runs with a fake microphone (see playwright.config.ts); grant it plus a T. Nagar position.
test.use({ permissions: ["microphone", "geolocation"], geolocation: { latitude: TNAGAR.lat, longitude: TNAGAR.lon, accuracy: 10 } });

test.describe("record a reading", () => {
  test("uncalibrated-microphone notice, calibration choice, and contributor gate", async ({ page }) => {
    await page.goto("/record");
    await expect(page.getByRole("heading", { name: "Measure the noise where you are" })).toBeVisible();
    await expect(page.getByRole("note")).toContainText("Phone microphones are not calibrated");
    await expect(page.getByRole("note")).toContainText("rounded to a 100 m square");
    const offset = page.getByLabel("Calibration offset (dB)");
    await expect(offset).toHaveValue("0");
    await offset.fill("3.5");
    await page.reload();
    await expect(page.getByLabel("Calibration offset (dB)")).toHaveValue("3.5");

    await page.getByRole("button", { name: "Start 30-second reading" }).click();
    await expect(page.getByRole("progressbar", { name: "Recording progress" })).toBeVisible();
    await expect(page.getByLabel("Calibration offset (dB)")).toBeDisabled();
    await page.waitForTimeout(1_500);
    await page.getByRole("button", { name: /^Stop/ }).click();
    await expect(page.getByText(/LAeq .* dB · Lmax .* dB/)).toBeVisible();
    // Signed out: a measurement can be taken but not submitted.
    await expect(page.getByRole("button", { name: "Submit reading" })).toBeDisabled();
    await expect(page.getByText("Contributors can submit readings.", { exact: false })).toBeVisible();
    await expect(page.getByRole("link", { name: /Become a contributor/ })).toHaveAttribute("href", "/signin");
  });

  test("contributor records with the microphone and submits a fuzzed reading", async ({ page }) => {
    await loginAs(page, "contributor");
    await page.goto("/record");
    // Fake devices are quiet; a positive offset keeps the level inside the API's accepted range.
    await page.getByLabel("Calibration offset (dB)").fill("15");
    await page.getByRole("button", { name: "Start 30-second reading" }).click();
    await expect(page.getByRole("progressbar", { name: "Recording progress" })).toBeVisible();
    await page.waitForTimeout(3_000);
    await page.getByRole("button", { name: /^Stop/ }).click();
    await expect(page.getByText(/LAeq .* dB · Lmax .* dB/)).toBeVisible();
    const submit = page.getByRole("button", { name: "Submit reading" });
    await expect(submit).toBeEnabled();
    const [res] = await Promise.all([
      page.waitForResponse((r) => r.url().endsWith("/api/v1/contributions") && r.request().method() === "POST"),
      submit.click(),
    ]);
    expect(res.status(), await res.text()).toBe(201);
    await expect(page.getByText(/Saved\. Stored at 13\.\d{4}, 80\.\d{4} \(rounded\) with confidence/)).toBeVisible();
    await expect(page.getByRole("button", { name: "Measure again" })).toBeVisible();
  });
});
