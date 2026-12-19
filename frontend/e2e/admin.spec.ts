import { expect, loginAs, registerViaApi, test, uniqueEmail } from "./fixtures";

test.describe("administration", () => {
  test("admin changes a user's role and the audit log records it", async ({ page, request }) => {
    const email = uniqueEmail("role");
    const user = await registerViaApi(request, email, "Role-Change-Target-1", "Role Target");
    await loginAs(page, "admin");
    await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Admin" })).toBeAttached();
    await page.goto("/admin");
    await expect(page.getByRole("heading", { name: "Administration" })).toBeVisible();

    await page.getByRole("searchbox", { name: "Search users" }).fill(email);
    const row = page.getByRole("row").filter({ hasText: email });
    await expect(row).toHaveCount(1);
    const role = row.getByRole("combobox", { name: "Role for Role Target" });
    await expect(role).toHaveValue("citizen");
    await role.selectOption("contributor");
    await expect(page.getByRole("status").getByText("Role set to contributor.")).toBeVisible();
    await expect(row.getByRole("combobox")).toHaveValue("contributor");

    await page.getByRole("radio", { name: "Audit log" }).click();
    const entry = page.getByRole("row").filter({ hasText: "role.changed" }).filter({ hasText: user.id });
    await expect(entry.first()).toBeVisible();
    await expect(entry.first()).toContainText(`user:${user.id}`);
  });
});
