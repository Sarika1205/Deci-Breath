import { accountLink, expect, loginAs, registerViaApi, test, uniqueEmail } from "./fixtures";

test.describe("administration", () => {
  test("admin changes a user's role and the audit log records it", async ({ page, request, isMobile }) => {
    const email = uniqueEmail("role");
    const user = await registerViaApi(request, email, "Role-Change-Target-1", "Role Target");
    await loginAs(page, "admin");
    if (isMobile) {
      // The phone bottom bar holds the five core tools; Admin is reached from the account page.
      await accountLink(page).click();
      await page.getByRole("navigation", { name: "More in Deci-Breath" }).getByRole("link", { name: "Admin" }).click();
    } else {
      await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Admin" }).click();
    }
    await expect(page).toHaveURL(/\/admin$/);
    await expect(page.getByRole("heading", { name: "Administration" })).toBeVisible();

    await page.getByRole("searchbox", { name: "Search users" }).fill(email);
    const row = page.getByRole("row").filter({ hasText: email });
    await expect(row).toHaveCount(1);
    const role = row.getByRole("combobox", { name: "Role for Role Target" });
    await expect(role).toHaveValue("citizen");
    await role.selectOption("contributor");
    await expect(page.getByRole("status").getByText("Role set to Contributor.")).toBeVisible();
    await expect(row.getByRole("combobox")).toHaveValue("contributor");

    await page.getByRole("radio", { name: "Audit log" }).click();
    const entry = page.getByRole("row").filter({ hasText: "role.changed" }).filter({ hasText: user.id });
    await expect(entry.first()).toBeVisible();
    await expect(entry.first()).toContainText(`user:${user.id}`);
  });
});
