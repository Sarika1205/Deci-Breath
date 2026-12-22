import { describe, expect, it } from "vitest";
import { looksCold, waitForServer } from "./wake";

describe("looksCold", () => {
  it("treats network errors and gateway failures as a sleeping host", () => {
    for (const s of [undefined, 0, 502, 504, 522]) expect(looksCold(s)).toBe(true);
  });
  it("treats answers from the app as answers", () => {
    for (const s of [400, 404, 422, 429, 500, 503]) expect(looksCold(s)).toBe(false);
  });
});

describe("waitForServer", () => {
  const clock = () => {
    let t = 0;
    return { now: () => t, sleep: async (ms: number) => { t += ms; } };
  };

  it("resolves true as soon as the health check answers", async () => {
    const c = clock();
    let calls = 0;
    const ok = await waitForServer({ ...c, every: 5000, within: 90_000, check: async () => ++calls >= 4 });
    expect(ok).toBe(true);
    expect(calls).toBe(4);
    expect(c.now()).toBe(15_000);
  });

  it("gives up after the time limit", async () => {
    const c = clock();
    let calls = 0;
    const ok = await waitForServer({ ...c, every: 5000, within: 90_000, check: async () => { calls++; return false; } });
    expect(ok).toBe(false);
    expect(calls).toBe(19);
    expect(c.now()).toBeLessThanOrEqual(90_000);
  });
});
