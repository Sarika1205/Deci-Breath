import { describe, expect, it } from "vitest";
import { checkWhen, cityAt, localInput, MAX_AGE_DAYS } from "./complain";

const CITIES = [
  { id: "chennai", bbox: [80.1, 12.85, 80.33, 13.2] as [number, number, number, number] },
  { id: "bengaluru", bbox: [77.45, 12.83, 77.78, 13.14] as [number, number, number, number] },
];

describe("complaint rules", () => {
  it("finds the modelled city for a point, and none elsewhere in India", () => {
    expect(cityAt(CITIES, 13.0418, 80.2337)?.id).toBe("chennai");
    expect(cityAt(CITIES, 12.97, 77.59)?.id).toBe("bengaluru");
    expect(cityAt(CITIES, 26.85, 80.95)).toBeNull(); // Lucknow
    expect(cityAt(CITIES, 28.61, 77.21)).toBeNull(); // Delhi
  });

  it("accepts now and the recent past, refuses empty, future and too-old times", () => {
    const now = new Date("2026-06-15T12:00:00Z");
    expect(checkWhen(localInput(now), now)).toBeNull();
    expect(checkWhen(localInput(new Date(now.getTime() - 3 * 86_400_000)), now)).toBeNull();
    expect(checkWhen("", now)).toBe("whenMissing");
    expect(checkWhen("not a date", now)).toBe("whenMissing");
    expect(checkWhen(localInput(new Date(now.getTime() + 3_600_000)), now)).toBe("whenFuture");
    expect(checkWhen(localInput(new Date(now.getTime() - (MAX_AGE_DAYS + 1) * 86_400_000)), now)).toBe("whenOld");
  });

  it("formats datetime-local values in local time without seconds", () => {
    expect(localInput(new Date())).toMatch(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/);
  });
});
