import { beforeEach, describe, expect, it } from "vitest";
import { readKey, readStored, writeKey } from "./storage";

class Mem {
  m = new Map<string, string>();
  getItem(k: string) { return this.m.has(k) ? this.m.get(k)! : null; }
  setItem(k: string, v: string) { this.m.set(k, String(v)); }
  removeItem(k: string) { this.m.delete(k); }
}

describe("stored settings", () => {
  let mem: Mem;
  beforeEach(() => { mem = new Mem(); (globalThis as { localStorage?: unknown }).localStorage = mem; });

  it("prefers the new key", () => {
    mem.setItem("decibreath.theme", "dark");
    mem.setItem("maunam.theme", "light");
    expect(readKey("theme")).toBe("dark");
  });

  it("migrates an old key once: copied to the new name, old one removed", () => {
    mem.setItem("anila.lang", "ta");
    expect(readKey("lang")).toBe("ta");
    expect(mem.getItem("decibreath.lang")).toBe("ta");
    expect(mem.getItem("anila.lang")).toBeNull();
  });

  it("returns null when nothing is stored", () => {
    expect(readStored("decibreath.x", "old.x")).toBeNull();
  });

  it("writes under the new name", () => {
    writeKey("onboarded", "1");
    expect(mem.getItem("decibreath.onboarded")).toBe("1");
  });

  it("survives blocked storage", () => {
    (globalThis as { localStorage?: unknown }).localStorage = { getItem() { throw new Error("blocked"); }, setItem() { throw new Error("blocked"); } };
    expect(readKey("theme")).toBeNull();
    expect(() => writeKey("theme", "dark")).not.toThrow();
  });
});
