import { describe, expect, it } from "vitest";
import { formatWhen, groupOf, splitSources, type Source } from "./sources";

const src = (id: string, extra: Partial<Source> = {}): Source => ({ id, name: id, licence: "CC BY 4.0", provenance: "official", status: "verified", ...extra });

describe("sources", () => {
  it("groups air, noise, standards and services; old rows without a kind are noise", () => {
    expect(groupOf({ kind: "air" })).toBe("air");
    expect(groupOf({})).toBe("noise");
    expect(groupOf({ kind: "base" })).toBe("service");
    expect(groupOf({ kind: "validation" })).toBe("noise");
  });

  it("puts air first and keeps unusable or test-only datasets apart", () => {
    const { groups, notUsed } = splitSources([
      src("noisecapture-india", { kind: "noise", provenance: "crowd" }),
      src("cams-openmeteo-air", { kind: "air", provenance: "modelled", status: "live" }),
      src("naqi-2014", { kind: "standard", status: "reference" }),
      src("sonyc", { kind: "noise", status: "unavailable" }),
      src("nyc-311-noise", { kind: "validation", status: "validation-only" }),
    ]);
    expect(groups.map(([g]) => g)).toEqual(["air", "noise", "standard"]);
    expect(groups[0][1].map((s) => s.id)).toEqual(["cams-openmeteo-air"]);
    expect(notUsed.map((s) => s.id)).toEqual(["sonyc", "nyc-311-noise"]);
  });

  it("never throws on a bad payload", () => {
    expect(splitSources(null)).toEqual({ groups: [], notUsed: [] });
    expect(splitSources({ detail: "x" })).toEqual({ groups: [], notUsed: [] });
    expect(splitSources([null, { name: "no id" }])).toEqual({ groups: [], notUsed: [] });
  });

  it("formats times in IST and rejects missing or broken ones", () => {
    expect(formatWhen("2026-12-20T05:16:15Z", "en")).toMatch(/10:46.*IST$/);
    expect(formatWhen(null, "en")).toBeNull();
    expect(formatWhen("not a date", "en")).toBeNull();
  });
});
