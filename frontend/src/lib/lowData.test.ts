import { describe, expect, it } from "vitest";
import { connectionLooksSlow, resolveLowData } from "./lowData";

describe("low-bandwidth detection", () => {
  it("detects Data Saver and slow connections", () => {
    expect(connectionLooksSlow(undefined)).toBe(false);
    expect(connectionLooksSlow({ saveData: true, effectiveType: "4g" })).toBe(true);
    expect(connectionLooksSlow({ effectiveType: "3g" })).toBe(true);
    expect(connectionLooksSlow({ effectiveType: "slow-2g" })).toBe(true);
    expect(connectionLooksSlow({ effectiveType: "4g" })).toBe(false);
  });
  it("a stored choice overrides the connection", () => {
    expect(resolveLowData(null, true)).toEqual({ on: true, auto: true });
    expect(resolveLowData(null, false)).toEqual({ on: false, auto: false });
    expect(resolveLowData("0", true)).toEqual({ on: false, auto: false });
    expect(resolveLowData("1", false)).toEqual({ on: true, auto: false });
  });
});
