import { expect, test } from "./fixtures";

test.describe("noise map", () => {
  test("map loads with legend and time control", async ({ page, isMobile }) => {
    await page.goto("/");
    // Exactly one labelled map region: the focusable MapLibre canvas.
    const map = page.getByRole("region", { name: "Noise map", exact: true });
    await expect(map).toHaveCount(1);
    await expect(map).toBeVisible();
    await expect(page.getByRole("radiogroup", { name: "Time of day" })).toBeVisible();
    await expect(page.getByRole("radio", { name: "Night" })).toHaveAttribute("aria-checked", "true");
    await expect(page.getByRole("heading", { name: "How loud is it here, at night?" })).toBeVisible();
    const legend = page.getByRole("complementary", { name: "Average level, dB(A)" });
    if (isMobile) {
      // The phone layout hides the colour key to keep the map usable; it must still be in the page.
      await expect(legend).toBeAttached();
    } else {
      await expect(legend).toBeVisible();
      await expect(legend.getByText("Average level, dB(A)")).toBeVisible();
    }
  });

  test("time control switches day, night and hour-by-hour with the keyboard", async ({ page }) => {
    await page.goto("/");
    await page.getByRole("radio", { name: "Day" }).click();
    await expect(page.getByRole("heading", { name: "How loud is it here, at day?" })).toBeVisible();
    await page.getByRole("radio", { name: "By hour" }).click();
    const slider = page.getByRole("slider", { name: "Time of day" });
    await expect(slider).toHaveAttribute("aria-valuetext", "21:00 to 0:00");
    await slider.focus();
    await page.keyboard.press("ArrowLeft");
    await expect(slider).toHaveAttribute("aria-valuetext", "18:00 to 21:00");
    await expect(page.getByRole("heading", { name: "How loud is it here, at 18:00?" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Play through the day" })).toBeVisible();
    const cases = page.getByRole("checkbox", { name: "Complaint cases" });
    await expect(cases).not.toBeChecked();
    await cases.check();
    await expect(cases).toBeChecked();
  });
});
