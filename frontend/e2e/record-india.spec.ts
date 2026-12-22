/**
 * Measuring noise and checking a place anywhere in India, without a map (mocked API).
 *
 * Every API call these journeys need is answered here with `page.route`, so they run without the
 * backend. Positions are test inputs (Lucknow, outside the modelled cities), not real readings.
 */
import type { Page, Route } from "@playwright/test";
import { expect, fakeSessionCookie, test } from "./fixtures";
import { mockV2 } from "./v2mocks";

const LKO = { lat: 26.84712, lon: 80.94617 };
const GOMTI = { lat: 26.8512, lon: 81.0046, label: "Gomti Nagar, Lucknow, Uttar Pradesh, 226010, India" };
const CONTRIBUTOR = { id: "u1", email: "c@example.org", display_name: "C", role: "contributor", organisation: null, email_verified: true, locale: "en" };

const json = (route: Route, body: unknown, status = 200) =>
  route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });

interface Calls { reverse: string[]; posted: Record<string, unknown>[] }

async function mockApi(page: Page, { signedIn = true }: { signedIn?: boolean } = {}): Promise<Calls> {
  const calls: Calls = { reverse: [], posted: [] };
  if (signedIn) await fakeSessionCookie(page);
  await page.route(/\/api\/v1\/auth\/(me|refresh)$/, (route) => (signedIn ? json(route, CONTRIBUTOR) : json(route, { detail: "Not signed in" }, 401)));
  await page.route(/\/api\/v1\/geocode\/reverse\?/, (route) => {
    calls.reverse.push(new URL(route.request().url()).search);
    return json(route, { lat: LKO.lat, lon: LKO.lon, label: "Hazratganj, Lucknow, Uttar Pradesh, 226001, India" });
  });
  await page.route(/\/api\/v1\/geocode\?/, (route) => {
    const q = new URL(route.request().url()).searchParams.get("q") ?? "";
    return json(route, /gomti/i.test(q) ? [GOMTI] : []);
  });
  await page.route(/\/api\/v1\/contributions$/, (route) => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    calls.posted.push(body);
    return json(route, { id: 1, stored_lat: 26.8475, stored_lon: 80.9465, confidence: body.location_source === "typed" ? 0.31 : 0.46, period: "day", provenance: "crowd", city: null, location_source: body.location_source }, 201);
  });
  return calls;
}

/** Replace the browser's geolocation with a fixed answer: a position, or an error code. */
async function fakeGeo(page: Page, answer: { lat: number; lon: number; accuracy: number } | { code: 1 | 2 | 3 }) {
  await page.addInitScript((a) => {
    const geo = {
      getCurrentPosition(ok: PositionCallback, fail?: PositionErrorCallback) {
        setTimeout(() => {
          if ("code" in a) fail?.({ code: a.code, message: "test", PERMISSION_DENIED: 1, POSITION_UNAVAILABLE: 2, TIMEOUT: 3 } as GeolocationPositionError);
          else ok({ coords: { latitude: a.lat, longitude: a.lon, accuracy: a.accuracy, altitude: null, altitudeAccuracy: null, heading: null, speed: null }, timestamp: Date.now() } as GeolocationPosition);
        }, 50);
      },
      watchPosition: () => 0,
      clearWatch: () => undefined,
    };
    Object.defineProperty(navigator, "geolocation", { value: geo, configurable: true });
  }, answer);
}

async function measure(page: Page) {
  await page.getByRole("button", { name: "Start 30-second reading" }).click();
  await expect(page.getByRole("progressbar", { name: "Recording progress" })).toBeVisible();
  await page.waitForTimeout(1_500);
  await page.getByRole("button", { name: /^Stop/ }).click();
  await expect(page.getByText(/LAeq .* dB · Lmax .* dB/)).toBeVisible();
}

test.use({ permissions: ["microphone"] });

test.describe("record anywhere in India (mocked API)", () => {
  test("explains what is used before recording, then places a reading from the phone's GPS outside the modelled cities", async ({ page }) => {
    const calls = await mockApi(page);
    await fakeGeo(page, { lat: LKO.lat, lon: LKO.lon, accuracy: 15 });
    await page.goto("/record");
    const note = page.getByRole("note", { name: "Before you start: what this uses" });
    await expect(note).toContainText("No sound is recorded, saved or sent.");
    await expect(note).toContainText("rounded to a 100 m square");
    await expect(note).toContainText("type the address");
    await expect(page.getByRole("heading", { name: "Where are you measuring?" })).toBeVisible();

    await page.getByRole("button", { name: "Use my phone's location" }).click();
    await expect(page.getByText("Hazratganj, Lucknow, Uttar Pradesh")).toBeVisible();
    await expect(page.getByText("from your phone, accurate to about 15 m")).toBeVisible();
    // The name lookup gets a ~100 m position, never the exact fix.
    expect(calls.reverse).toEqual([expect.stringMatching(/^\?lat=26\.84700&lon=80\.94600(&lang=\w+)?$/)]);

    await measure(page);
    await page.getByRole("button", { name: "Submit reading" }).click();
    await expect(page.getByText(/Saved\. Stored at 26\.8475, 80\.9465 \(rounded\) with confidence 0\.46/)).toBeVisible();
    expect(calls.posted).toHaveLength(1);
    expect(calls.posted[0]).toMatchObject({ lat: LKO.lat, lon: LKO.lon, gps_accuracy_m: 15, location_source: "gps" });
  });

  test("location denied: a plain reason, then a typed address is used instead (marked as typed)", async ({ page }) => {
    const calls = await mockApi(page);
    await fakeGeo(page, { code: 1 });
    await page.goto("/record");
    await page.getByRole("button", { name: "Use my phone's location" }).click();
    await expect(page.getByRole("alert")).toHaveText("Location permission is off. Allow it for this site in your browser settings, or type an address.");

    const box = page.getByRole("searchbox", { name: "Or type the address, area or landmark" });
    await box.fill("Gomti Nagar");
    await box.press("Enter");
    await page.getByRole("list", { name: "Matching places" }).getByRole("button", { name: /Gomti Nagar, Lucknow/ }).click();
    await expect(page.getByText("· typed address")).toBeVisible();
    await expect(page.getByText("A typed address is less precise than GPS", { exact: false })).toBeVisible();

    await measure(page);
    await page.getByRole("button", { name: "Submit reading" }).click();
    await expect(page.getByText(/Saved\. Stored at/)).toBeVisible();
    expect(calls.posted[0]).toMatchObject({ lat: GOMTI.lat, lon: GOMTI.lon, location_source: "typed" });
    expect(calls.posted[0]).not.toHaveProperty("gps_accuracy_m");
  });

  test("a coarse GPS fix is not used, and the page says why and what to do", async ({ page }) => {
    await mockApi(page);
    await fakeGeo(page, { lat: LKO.lat, lon: LKO.lon, accuracy: 850 });
    await page.goto("/record");
    await page.getByRole("button", { name: "Use my phone's location" }).click();
    await expect(page.getByRole("alert")).toContainText("only accurate to about 850 m; we need 100 m or better");
    await measure(page);
    await expect(page.getByRole("button", { name: "Submit reading" })).toBeDisabled();
    await expect(page.getByText("Add where you are measuring first", { exact: false }).first()).toBeVisible();
  });

  test("a position outside India is refused before anything is sent", async ({ page }) => {
    const calls = await mockApi(page);
    await fakeGeo(page, { lat: 51.5, lon: -0.12, accuracy: 10 });
    await page.goto("/record");
    await page.getByRole("button", { name: "Use my phone's location" }).click();
    await expect(page.getByRole("alert")).toHaveText("That place is outside India. Readings are accepted from anywhere in India only.");
    expect(calls.reverse).toEqual([]);
  });

  test("the location step fits a 390 px phone without horizontal overflow", async ({ page }) => {
    await mockApi(page);
    await fakeGeo(page, { code: 1 });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/record");
    await page.getByRole("button", { name: "Use my phone's location" }).click();
    await expect(page.getByRole("alert")).toBeVisible();
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBeLessThanOrEqual(0);
  });

  test("the record page in Hindi has no English left in the new location step", async ({ page }) => {
    await mockApi(page);
    await page.addInitScript(() => localStorage.setItem("decibreath.lang", "hi"));
    await page.goto("/record");
    await expect(page.getByRole("heading", { name: "आप कहाँ माप रहे हैं?" })).toBeVisible();
    await expect(page.getByRole("button", { name: "मेरे फ़ोन की लोकेशन इस्तेमाल करें" })).toBeVisible();
  });
});

// "/here" is now the address report (/report). Typed addresses, outside-India points and the report body
// are covered in report-india.spec.ts; these keep the phone-location paths that only this file fakes.
test.describe("'Air & noise here' (the address report) from the phone's location (mocked API)", () => {
  test("use my location: a plain reason when it fails", async ({ page }) => {
    await mockApi(page);
    await mockV2(page);
    await fakeGeo(page, { code: 3 });
    await page.goto("/report");
    await page.getByRole("button", { name: "Use my location" }).click();
    await expect(page.getByRole("alert")).toHaveText("Finding your location took too long. Try again outdoors, or type an address.");
  });

  test("use my location finds the place and names it", async ({ page }) => {
    const calls = await mockApi(page);
    await mockV2(page);
    await fakeGeo(page, { lat: LKO.lat, lon: LKO.lon, accuracy: 40 });
    await page.goto("/report");
    await page.getByRole("button", { name: "Use my location" }).click();
    await expect(page).toHaveURL(/\/report\?lat=26\.84712&lon=80\.94617&label=Hazratganj/);
    await expect(page.getByRole("heading", { level: 1 })).toContainText("Hazratganj, Lucknow");
    await expect(page.getByText(/^The air is poor\./)).toBeVisible();
    expect(calls.reverse).toHaveLength(1);
  });

  // The name lookup goes to an outside service, so it gets the spot rounded to ~100 m, not the exact fix.
  test("use my location sends only a rounded position to the reverse geocoder", async ({ page }) => {
    const calls = await mockApi(page);
    await mockV2(page);
    await fakeGeo(page, { lat: LKO.lat, lon: LKO.lon, accuracy: 40 });
    await page.goto("/report");
    await page.getByRole("button", { name: "Use my location" }).click();
    await expect(page.getByRole("heading", { level: 1 })).toContainText("Hazratganj, Lucknow");
    expect(calls.reverse).toEqual([expect.stringMatching(/^\?lat=26\.84700&lon=80\.94600(&lang=\w+)?$/)]);
  });

  test("a rough phone fix is flagged", async ({ page }) => {
    await mockApi(page);
    await mockV2(page);
    await fakeGeo(page, { lat: LKO.lat, lon: LKO.lon, accuracy: 400 });
    await page.goto("/report");
    await page.getByRole("button", { name: "Use my location" }).click();
    await expect(page.getByText(/only accurate to about 400 m/).first()).toBeVisible();
  });
});
