import { afterEach, describe, expect, it, vi } from "vitest";
import { coordsLabel, findAddress, findMe, inIndia, locateErrorKey, LocateFailed, locateMe, myPosition, reverseName, searchErrorKey, shortLabel } from "./geo";
import { ApiError } from "./api";

type Cb = (p: unknown) => void;
/** A fake navigator.geolocation that answers each call from a script: a position or an error code. */
function fakeGeo(script: (number | { lat: number; lon: number; acc?: number })[]) {
  const calls: PositionOptions[] = [];
  const geolocation = {
    getCurrentPosition: (ok: Cb, fail: Cb, opts: PositionOptions) => {
      calls.push(opts);
      const step = script[Math.min(calls.length - 1, script.length - 1)];
      if (typeof step === "number") fail({ code: step, message: "x" });
      else ok({ coords: { latitude: step.lat, longitude: step.lon, accuracy: step.acc ?? 12.4 } });
    },
  };
  vi.stubGlobal("navigator", { geolocation, onLine: true });
  vi.stubGlobal("window", { isSecureContext: true });
  return calls;
}

const jsonResponse = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

describe("inIndia", () => {
  it.each([
    ["Delhi", 28.61, 77.21], ["Kanyakumari", 8.08, 77.54], ["Port Blair", 11.62, 92.73], ["Leh", 34.15, 77.58], ["Kibithu", 28.28, 97.0], ["Bhuj", 23.25, 69.67],
  ])("accepts %s", (_, lat, lon) => expect(inIndia(lat, lon)).toBe(true));
  it.each([["London", 51.5, -0.12], ["Singapore", 1.35, 103.8], ["Dubai", 25.2, 55.27], ["NaN", Number.NaN, 77]])("rejects %s", (_, lat, lon) =>
    expect(inIndia(lat, lon)).toBe(false));
});

describe("shortLabel", () => {
  it("drops the country, PIN codes and repeats, keeps the first parts", () => {
    expect(shortLabel("Shivajinagar, Pune, Pune District, Maharashtra, 411005, India")).toBe("Shivajinagar, Pune, Pune District");
    expect(shortLabel("Chennai, Chennai, Tamil Nadu, 600001, India")).toBe("Chennai, Tamil Nadu");
    expect(shortLabel("कनॉट प्लेस, नई दिल्ली, 110001, भारत", 4)).toBe("कनॉट प्लेस, नई दिल्ली");
    expect(shortLabel("India")).toBe("");
    expect(shortLabel(" , ,")).toBe("");
  });
});

describe("myPosition", () => {
  it("returns the precise fix", async () => {
    const calls = fakeGeo([{ lat: 13.05, lon: 80.25 }]);
    const c = await myPosition();
    expect([c.latitude, c.longitude]).toEqual([13.05, 80.25]);
    expect(calls[0].enableHighAccuracy).toBe(true);
  });
  it("maps permission denied without retrying", async () => {
    const calls = fakeGeo([1]);
    await expect(myPosition()).rejects.toMatchObject({ reason: "denied" });
    expect(calls).toHaveLength(1);
  });
  it("falls back to a coarse network fix when GPS times out", async () => {
    const calls = fakeGeo([3, { lat: 26.85, lon: 80.95, acc: 2500 }]);
    expect((await myPosition()).accuracy).toBe(2500);
    expect(calls.map((o) => o.enableHighAccuracy)).toEqual([true, false]);
  });
  it("reports the first reason when both attempts fail", async () => {
    fakeGeo([3, 2]);
    await expect(myPosition()).rejects.toMatchObject({ reason: "timeout" });
    fakeGeo([2, 2]);
    await expect(myPosition()).rejects.toMatchObject({ reason: "unavailable" });
  });
  it("needs a geolocation API and a secure page", async () => {
    vi.stubGlobal("navigator", {});
    vi.stubGlobal("window", { isSecureContext: true });
    await expect(myPosition()).rejects.toMatchObject({ reason: "unsupported" });
    vi.stubGlobal("window", { isSecureContext: false });
    await expect(myPosition()).rejects.toMatchObject({ reason: "insecure" });
  });
});

describe("reverseName and locateMe", () => {
  it("names the device's spot via /geocode/reverse", async () => {
    fakeGeo([{ lat: 12.9716, lon: 77.5946, acc: 8.6 }]);
    const fetch = vi.fn(async () => jsonResponse({ lat: 12.97, lon: 77.59, label: "MG Road, Bengaluru" }));
    vi.stubGlobal("fetch", fetch);
    expect(await locateMe()).toEqual({ lat: 12.9716, lon: 77.5946, label: "MG Road, Bengaluru", accuracy_m: 9 });
    expect(String((fetch.mock.calls[0] as unknown[])[0])).toBe("/api/v1/geocode/reverse?lat=12.97200&lon=77.59500&lang=en");
  });
  it("refuses a fix outside India", async () => {
    fakeGeo([{ lat: 51.5, lon: -0.12 }]);
    await expect(locateMe()).rejects.toMatchObject({ reason: "outside" });
  });
  it("falls back to coordinates when naming fails or is slow", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ detail: "boom" }, 500)));
    expect(await reverseName(20.5, 78.9)).toBe(coordsLabel(20.5, 78.9));
    vi.stubGlobal("fetch", vi.fn((_u: string, init: RequestInit) => new Promise((_, reject) =>
      init.signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError"))))));
    expect(await reverseName(20.5, 78.9, 20)).toBe("20.5000°N, 78.9000°E");
  });
});

describe("findAddress / findMe: every outcome is a plain message key", () => {
  it("asks for 3 letters before calling the server", async () => {
    const fetch = vi.fn();
    vi.stubGlobal("fetch", fetch);
    expect(await findAddress("  ab ")).toEqual({ msg: "addr.tooShort" });
    expect(fetch).not.toHaveBeenCalled();
  });
  it("returns India hits, and says so when nothing matched", async () => {
    vi.stubGlobal("navigator", { onLine: true });
    const fetch = vi.fn(async () => jsonResponse([{ lat: 18.53, lon: 73.87, label: "Pune Junction, Pune, India" }, { lat: 51.5, lon: 0, label: "Elsewhere" }]));
    vi.stubGlobal("fetch", fetch);
    expect(await findAddress(" Pune   station ")).toEqual({ hits: [{ lat: 18.53, lon: 73.87, label: "Pune Junction, Pune, India" }] });
    expect(String((fetch.mock.calls[0] as unknown[])[0])).toBe("/api/v1/geocode?q=Pune%20station&lang=en");
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse([])));
    expect(await findAddress("zzzz")).toEqual({ hits: [], msg: "addr.noResults" });
  });
  it("never shows the server's English error text", async () => {
    vi.stubGlobal("navigator", { onLine: true });
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ detail: "Address search is unavailable right now." }, 502)));
    expect(await findAddress("Anna Nagar")).toEqual({ msg: "addr.searchFailed" });
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ detail: "slow down" }, 429)));
    expect(await findAddress("Anna Nagar")).toEqual({ msg: "addr.busy" });
    vi.stubGlobal("navigator", { onLine: false });
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
    expect(await findAddress("Anna Nagar")).toEqual({ msg: "addr.offline" });
  });
  it("maps location failures", async () => {
    fakeGeo([1]);
    expect(await findMe()).toEqual({ msg: "addr.denied" });
    expect(locateErrorKey(new LocateFailed("outside"))).toBe("addr.outside");
    expect(locateErrorKey(new Error("?"))).toBe("addr.unavailable");
    expect(searchErrorKey(new ApiError(422, "short"))).toBe("addr.tooShort");
  });
});

describe("browser fallback when our server cannot reach an address service", () => {
  const PHOTON_BODY = { features: [
    { geometry: { coordinates: [77.2194, 28.6318] }, properties: { name: "Connaught Place", city: "New Delhi", state: "Delhi", countrycode: "IN" } },
    { geometry: { coordinates: [-0.1, 51.5] }, properties: { name: "Elsewhere", countrycode: "GB" } },
  ] };

  it("asks Photon from the browser on a 502 and keeps only places in India", async () => {
    const fetch = vi.fn(async (u: string) => (String(u).startsWith("/api/") ? jsonResponse({ detail: "down" }, 502) : jsonResponse(PHOTON_BODY)));
    vi.stubGlobal("fetch", fetch);
    expect(await findAddress("Connaught Place")).toEqual({ hits: [{ lat: 28.6318, lon: 77.2194, label: "Connaught Place, New Delhi, Delhi" }] });
    expect(String((fetch.mock.calls[1] as unknown[])[0])).toMatch(/^https:\/\/photon\.komoot\.io\/api\?q=Connaught%20Place&limit=6&lang=en&bbox=68,6\.5,97\.5,37\.2$/);
  });

  it("prefers exact browser results over the server's approximate town centres", async () => {
    vi.stubGlobal("fetch", vi.fn(async (u: string) => (String(u).startsWith("/api/")
      ? jsonResponse([{ lat: 28.6, lon: 77.2, label: "Delhi", approximate: true }]) : jsonResponse(PHOTON_BODY))));
    expect((await findAddress("Connaught Place")).hits?.[0].label).toBe("Connaught Place, New Delhi, Delhi");
  });

  it("keeps the server's approximate answer if the browser lookup fails too", async () => {
    vi.stubGlobal("fetch", vi.fn(async (u: string) => (String(u).startsWith("/api/")
      ? jsonResponse([{ lat: 28.6, lon: 77.2, label: "Delhi", approximate: true }]) : jsonResponse({}, 503))));
    expect((await findAddress("Connaught Place")).hits?.[0].label).toBe("Delhi");
  });

  it("does not bypass our own 4xx answers (e.g. too many searches)", async () => {
    const fetch = vi.fn(async () => jsonResponse({ detail: "slow down" }, 429));
    vi.stubGlobal("fetch", fetch);
    expect(await findAddress("Connaught Place")).toEqual({ msg: "addr.busy" });
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("names a point from the browser when the server only has coordinates", async () => {
    vi.stubGlobal("fetch", vi.fn(async (u: string) => (String(u).startsWith("/api/")
      ? jsonResponse({ lat: 28.6, lon: 77.2, label: "28.6000°N, 77.2000°E" }) : jsonResponse(PHOTON_BODY))));
    expect(await reverseName(28.6318, 77.2194)).toBe("Connaught Place, New Delhi, Delhi");
  });
});

describe("second browser fallback: Nominatim when Photon is down too", () => {
  it("searches Nominatim from the browser after Photon fails", async () => {
    const fetch = vi.fn(async (u: string) => {
      const url = String(u);
      if (url.startsWith("/api/")) return jsonResponse({ detail: "down" }, 502);
      if (url.includes("photon")) throw new TypeError("Failed to fetch");
      return jsonResponse([{ lat: "26.8475", lon: "80.9432", display_name: "Hazratganj, Lucknow, Uttar Pradesh, 226001, India" }, { lat: "51.5", lon: "0", display_name: "London" }]);
    });
    vi.stubGlobal("fetch", fetch);
    expect(await findAddress("Hazratganj Lucknow")).toEqual({ hits: [{ lat: 26.8475, lon: 80.9432, label: "Hazratganj, Lucknow, Uttar Pradesh, 226001, India" }] });
    expect(String((fetch.mock.calls[2] as unknown[])[0])).toMatch(/^https:\/\/nominatim\.openstreetmap\.org\/search\?q=Hazratganj%20Lucknow&format=jsonv2&limit=6&countrycodes=in&accept-language=en$/);
  });

  it("names a point via Nominatim when Photon is down", async () => {
    vi.stubGlobal("fetch", vi.fn(async (u: string) => {
      const url = String(u);
      if (url.startsWith("/api/")) return jsonResponse({ lat: 26.8, lon: 80.9, label: "26.8000°N, 80.9000°E" });
      if (url.includes("photon")) return jsonResponse({}, 503);
      return jsonResponse({ display_name: "Hazratganj, Lucknow, Uttar Pradesh, 226001, India" });
    }));
    expect(await reverseName(26.8475, 80.9432)).toBe("Hazratganj, Lucknow, Uttar Pradesh");
  });
});
