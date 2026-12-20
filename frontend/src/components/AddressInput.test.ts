import i18next from "i18next";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { initReactI18next } from "react-i18next";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { findAddress, findMe } from "../lib/geo";
import en from "../locales/en";
import { AddressInput, AddressView, type AddressViewProps } from "./AddressInput";

// No DOM in these unit tests (no jsdom): AddressInput's state machine is findAddress/findMe (lib/geo)
// feeding AddressView. Each outcome below runs the real step against a mocked server or device, then
// renders the view with what AddressInput would hold. The clicking itself is in e2e/location.spec.ts.
beforeAll(async () => {
  await i18next.use(initReactI18next).init({ lng: "en", resources: { en: { translation: en } }, interpolation: { escapeValue: false } });
});

const html = (props: Partial<Parameters<typeof AddressInput>[0]> = {}) =>
  renderToStaticMarkup(createElement(AddressInput, { label: "Home", value: null, onChange: () => undefined, ...props }));

describe("AddressInput", () => {
  it("renders a labelled search with 'use my location'", () => {
    const out = html();
    expect(out).toContain('role="search"');
    expect(out).toContain(">Home</label>");
    expect(out).toContain(`placeholder="${en.addr.placeholder}"`);
    expect(out).toContain(en.addr.useMine);
  });
  it("can hide 'use my location'", () => {
    expect(html({ allowMyLocation: false })).not.toContain(en.addr.useMine);
  });
  it("shows the chosen place with its accuracy and a change button", () => {
    const out = html({ value: { lat: 13, lon: 80.2, label: "Adyar, Chennai", accuracy_m: 25 } });
    expect(out).toContain("Adyar, Chennai");
    expect(out).toContain("accurate to about 25 m");
    expect(out).toContain('aria-label="Change Home"');
    expect(out).not.toContain(en.addr.rough);
  });
  it("warns when the device fix is rough", () => {
    expect(html({ value: { lat: 13, lon: 80.2, label: "Chennai", accuracy_m: 4000 } })).toContain(en.addr.rough);
  });
});

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const noop = () => undefined;
const view = (p: Partial<AddressViewProps>) => renderToStaticMarkup(createElement(AddressView, {
  id: "a", label: "Home", value: null, q: "", hits: null, busy: null, msg: null, allowMyLocation: true,
  onQ: noop, onSearch: noop, onMine: noop, onChoose: noop, onClear: noop, ...p,
}));
/** What AddressInput holds after one search or locate step. */
const after = (r: Awaited<ReturnType<typeof findAddress>>) => ({ hits: r.hits?.length ? r.hits : null, msg: r.msg ? i18next.t(r.msg) : null });

describe("AddressInput outcomes", () => {
  afterEach(() => { vi.unstubAllGlobals(); });

  it("search success lists shortened India results", async () => {
    vi.stubGlobal("navigator", { onLine: true });
    vi.stubGlobal("fetch", vi.fn(async () => json([{ lat: 26.85, lon: 80.95, label: "Hazratganj, Lucknow, Lucknow District, Uttar Pradesh, 226001, India" }])));
    const out = view({ q: "Hazratganj", ...after(await findAddress("Hazratganj")) });
    expect(out).toContain(`aria-label="${en.addr.results}"`);
    expect(out).toContain(">Hazratganj, Lucknow, Lucknow District, Uttar Pradesh</button>");
    expect(out).not.toContain('role="alert"');
  });
  it("no results says what to try", async () => {
    vi.stubGlobal("navigator", { onLine: true });
    vi.stubGlobal("fetch", vi.fn(async () => json([])));
    const out = view({ q: "qqqq", ...after(await findAddress("qqqq")) });
    expect(out).toContain(`role="alert"`);
    expect(out).toContain(en.addr.noResults);
    expect(out).not.toContain(en.addr.results);
  });
  it("a server error shows a translated message, never the server's text", async () => {
    vi.stubGlobal("navigator", { onLine: true });
    vi.stubGlobal("fetch", vi.fn(async () => json({ detail: "Upstream geocoder exploded" }, 502)));
    const out = view({ q: "Anna Nagar", ...after(await findAddress("Anna Nagar")) });
    expect(out).toContain(en.addr.searchFailed);
    expect(out).not.toContain("exploded");
  });
  it("use my location, permission denied: plain next step", async () => {
    vi.stubGlobal("window", { isSecureContext: true });
    vi.stubGlobal("navigator", { onLine: true, geolocation: { getCurrentPosition: (_ok: unknown, fail: (e: unknown) => void) => fail({ code: 1, message: "denied" }) } });
    const r = await findMe();
    expect(r.place).toBeUndefined();
    const out = view({ msg: i18next.t(r.msg ?? "addr.unavailable") });
    expect(out).toContain(en.addr.denied);
    expect(out).toContain(en.addr.useMine); // the person can still type an address
  });
  it("while busy, both buttons are disabled and the state is announced", () => {
    const out = view({ busy: "locate" });
    expect(out).toContain(en.addr.locating);
    expect(out.match(/disabled=""/g)?.length).toBe(2);
  });
});
