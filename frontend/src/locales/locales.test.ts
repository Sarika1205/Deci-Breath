import { describe, expect, it } from "vitest";
import en from "./en";
import hi from "./hi";
import kn from "./kn";
import ta from "./ta";

function leaves(o: object, prefix = ""): string[] {
  return Object.entries(o).flatMap(([k, v]) => (typeof v === "string" ? [`${prefix}${k}`] : leaves(v as object, `${prefix}${k}.`))).sort();
}
const placeholders = (s: string) => (s.match(/\{\{\w+\}\}/g) ?? []).sort();
function lookup(o: object, path: string): string {
  return path.split(".").reduce<unknown>((acc, k) => (acc as Record<string, unknown>)[k], o) as string;
}

describe("locales", () => {
  const enKeys = leaves(en);
  for (const [code, dict] of Object.entries({ hi, ta, kn })) {
    it(`${code} has exactly the English key set`, () => {
      expect(leaves(dict)).toEqual(enKeys);
    });
    it(`${code} keeps every {{placeholder}}`, () => {
      for (const k of enKeys) expect(placeholders(lookup(dict, k)), `${code}:${k}`).toEqual(placeholders(lookup(en, k)));
    });
    it(`${code} has no empty strings`, () => {
      for (const k of enKeys) expect(lookup(dict, k).trim().length, `${code}:${k}`).toBeGreaterThan(0);
    });
  }
});
