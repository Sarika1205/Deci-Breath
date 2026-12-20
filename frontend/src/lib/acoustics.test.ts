import { describe, expect, it } from "vitest";
import { aWeightedFrameDb, aWeightingDb, levelKey, leq, toSpl } from "./acoustics";

describe("A-weighting", () => {
  it("matches IEC 61672-1 reference points", () => {
    expect(aWeightingDb(1000)).toBeCloseTo(0, 1);
    expect(aWeightingDb(100)).toBeCloseTo(-19.1, 1);
    expect(aWeightingDb(10000)).toBeCloseTo(-2.5, 1);
    expect(aWeightingDb(31.5)).toBeCloseTo(-39.4, 0);
  });
  it("weights a 1 kHz tone at full level and suppresses a 50 Hz hum", () => {
    const sr = 48000, n = 4096;
    const spec = new Float32Array(n / 2).fill(-200);
    const bin1k = Math.round(1000 / (sr / n));
    spec[bin1k] = -20;
    expect(aWeightedFrameDb(spec, sr, n)).toBeCloseTo(-20, 0);
    const hum = new Float32Array(n / 2).fill(-200);
    hum[Math.round(50 / (sr / n))] = -20;
    expect(aWeightedFrameDb(hum, sr, n)).toBeLessThan(-45);
  });
});

describe("leq", () => {
  it("is energetic", () => {
    expect(leq([60, 70])).toBeCloseTo(67.4, 1);
    expect(() => leq([])).toThrow();
  });
  it("applies calibration offset", () => {
    expect(toSpl(-40, 3)).toBe(63);
  });
});

describe("levelKey", () => {
  it("maps levels to the everyday comparison keys used in the locales", () => {
    expect([35, 45, 55, 65, 75, 85].map(levelKey)).toEqual(["library", "quietStreet", "conversation", "busyRoad", "heavyTraffic", "horns"]);
    expect(levelKey(40)).toBe("quietStreet"); // boundaries belong to the louder band
  });
});
