/**
 * Shared e2e setup: seeded accounts, service URLs and login helpers.
 *
 * The stack is expected to be running with `decibreath seed-e2e` applied (see docker-compose.e2e.yml):
 * verified accounts for every role, a complaint case near T. Nagar, stub geocoder and router,
 * and Mailpit catching outgoing mail.
 */
import { expect, test as base, type APIRequestContext, type Page } from "@playwright/test";

export type Role = "citizen" | "contributor" | "official" | "admin";

export const PASSWORD = "Quiet-Streets-2026";
export const USERS: Record<Role, { email: string; password: string }> = {
  citizen: { email: "citizen@decibreath.test", password: PASSWORD },
  contributor: { email: "contributor@decibreath.test", password: PASSWORD },
  official: { email: "official@decibreath.test", password: PASSWORD },
  admin: { email: "admin@decibreath.test", password: PASSWORD },
};

/** T. Nagar, Chennai: the stub geocoder's first result and the seeded complaint case. */
export const TNAGAR = { lat: 13.0418, lon: 80.2337 };
const env = (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env ?? {};
export const MAILPIT_URL = env.MAILPIT_URL ?? "http://localhost:8025";

/** Every test starts past onboarding, so the dialog never covers the page. */
export const test = base.extend<{ skipOnboarding: void; offlinePhoton: void }>({
  // The browser-side address fallback (Photon) must never reach the internet from tests: it answers
  // "unavailable", so server-mocked outcomes stay what each test expects. Tests can override per page.
  offlinePhoton: [
    async ({ page }, use) => {
      await page.route(/^https:\/\/(photon\.komoot\.io|nominatim\.openstreetmap\.org)\//, (route) => route.fulfill({ status: 503, contentType: "application/json", body: "{}" }));
      await use();
    },
    { auto: true },
  ],
  skipOnboarding: [
    async ({ page }, use) => {
      // The map opens on the air layer (or the last one used); these journeys start on noise, as a returning user.
      await page.addInitScript(() => {
        localStorage.setItem("decibreath.onboarded", "1");
        if (!localStorage.getItem("decibreath.mapLayer")) localStorage.setItem("decibreath.mapLayer", "noise");
      });
      await use();
    },
    { auto: true },
  ],
});
export { expect };

/** Phones fold the noise map's time and layer options behind "Map options"; open them if folded. */
/** The map opens India-wide; the detailed noise model needs a city to be chosen first. */
export async function chooseCity(page: Page, id = "chennai"): Promise<void> {
  await page.getByRole("combobox", { name: "City" }).first().selectOption(id);
}

export async function openMapOptions(page: Page): Promise<void> {
  const toggle = page.getByRole("button", { name: "Map options" });
  if (await toggle.isVisible() && (await toggle.getAttribute("aria-expanded")) === "false") await toggle.click();
}

/** Mocked sign-in: the app asks /auth/me only when the readable CSRF cookie that real sign-in sets is present. */
export async function fakeSessionCookie(page: Page): Promise<void> {
  await page.addInitScript(() => { document.cookie = "decibreath_csrf=e2e-mock; path=/"; });
}

/** A fresh address per call so tests never collide, across projects and retries. */
export function uniqueEmail(tag: string): string {
  return `e2e-${tag}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}@example.org`;
}

/** Sign in through the real form, the way a person does. */
export async function loginAs(page: Page, role: Role): Promise<void> {
  await loginWith(page, USERS[role].email, USERS[role].password);
}

export async function loginWith(page: Page, email: string, password: string): Promise<void> {
  await page.goto("/signin");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page).toHaveURL((u) => u.pathname === "/");
  await expect(accountLink(page)).toBeVisible();
}

/** The header's account button: points at /account when signed in, /signin when not. */
export const accountLink = (page: Page) => page.locator('header a[href="/account"]');
export const signinLink = (page: Page) => page.locator('header a[href="/signin"]');

/**
 * Sign in over HTTP with the page's own cookie jar (faster than the form; the browser is signed in
 * afterwards). Login is CSRF-exempt; later unsafe calls must echo the decibreath_csrf cookie.
 */
export async function apiLogin(page: Page, role: Role): Promise<void> {
  const res = await page.request.post("/api/v1/auth/login", { data: USERS[role] });
  expect(res.status(), await res.text()).toBe(200);
}

/** Unsafe API call with the double-submit CSRF header taken from the context's cookies. */
export async function apiWrite(page: Page, method: "POST" | "PATCH" | "DELETE", path: string, data?: unknown) {
  const cookies = await page.context().cookies();
  const csrf = cookies.find((c) => c.name === "decibreath_csrf")?.value ?? "";
  return page.request.fetch(`/api/v1${path}`, { method, data, headers: { "x-csrf-token": decodeURIComponent(csrf) } });
}

/** Create an account over HTTP in an isolated request context (does not sign the page in). */
export async function registerViaApi(request: APIRequestContext, email: string, password: string, name = "E2E Resident") {
  const res = await request.post("/api/v1/auth/register", { data: { email, password, display_name: name, locale: "en" } });
  expect(res.status(), await res.text()).toBe(201);
  return (await res.json()) as { id: string; email: string; email_verified: boolean };
}

interface MailSummary { ID: string; Subject: string; To: { Address: string }[] }

/** Wait for the newest Mailpit message to `to` (optionally matching a subject) and return its text body. */
export async function waitForMail(request: APIRequestContext, to: string, subject?: RegExp): Promise<string> {
  let found: MailSummary | undefined;
  await expect
    .poll(
      async () => {
        const res = await request.get(`${MAILPIT_URL}/api/v1/search`, { params: { query: `to:"${to}"`, limit: "20" } });
        if (!res.ok()) return false;
        const body = (await res.json()) as { messages: MailSummary[] };
        found = body.messages.find((m) => m.To.some((r) => r.Address.toLowerCase() === to.toLowerCase()) && (!subject || subject.test(m.Subject)));
        return !!found;
      },
      { message: `email to ${to} in Mailpit`, timeout: 20_000, intervals: [500, 1000, 2000] },
    )
    .toBe(true);
  const msg = await request.get(`${MAILPIT_URL}/api/v1/message/${found!.ID}`);
  expect(msg.ok()).toBeTruthy();
  return ((await msg.json()) as { Text: string }).Text;
}

/** Pull the app link (e.g. /verify?token=…) out of an email and return it as a path for baseURL. */
export function linkFrom(text: string, path: "/verify" | "/reset"): string {
  const m = text.match(new RegExp(`https?://[^\\s]+${path}\\?token=[^\\s]+`));
  expect(m, `${path} link in email`).not.toBeNull();
  const u = new URL(m![0]);
  return `${u.pathname}${u.search}`;
}
