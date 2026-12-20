import i18next from "i18next";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { initReactI18next } from "react-i18next";
import { beforeAll, describe, expect, it } from "vitest";
import en from "../locales/en";
import { AddressInput } from "./AddressInput";

// Interaction (search, results, errors, "use my location") lives in lib/geo findAddress/findMe and is
// tested there; the browser flow is covered by the mocked Playwright spec e2e/location.spec.ts.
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
