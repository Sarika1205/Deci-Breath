import { describe, expect, it } from "vitest";
import { localStamp } from "./dates";

describe("localStamp", () => {
  it("formats a UTC timestamp for people and keeps unparseable input as is", () => {
    const s = localStamp("2026-12-18T22:00:00Z", "en");
    expect(s).toMatch(/2026/);
    expect(s).not.toContain("T22");
    expect(localStamp("2026-12-18T22:00:00Z", "en", false)).not.toMatch(/:\d\d/);
    expect(localStamp("not a date", "en")).toBe("not a date");
  });
});
