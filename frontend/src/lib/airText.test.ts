import type { TFunction } from "i18next";
import { describe, expect, it } from "vitest";
import { adviceText, airNote } from "./airText";

const t = ((k: string, v?: Record<string, unknown>) => (v && Object.keys(v).length ? `${k}${JSON.stringify(v)}` : k)) as unknown as TFunction;

describe("air server text", () => {
  it("renders CPCB advice from our translations by category", () => {
    expect(adviceText({ category: "very_poor", health_statement: "x" }, null, t)).toEqual({
      health: "data.health.very_poor", suggestion: "air.suggest_very_poor", source: "air.adviceSource", disclaimer: "air.adviceDisclaimer",
    });
    expect(adviceText({ health_statement: "x" }, "good", t)?.health).toBe("data.health.good");
    expect(adviceText({ category: "bogus" }, null, t)).toBeNull();
  });
  it("translates the notes the air service sends, and passes unknown ones through", () => {
    expect(airNote("Measured CPCB station data is not configured on this server.", t)).toBe("air.noteNoStations");
    expect(airNote("No CPCB station with current data within 25 km.", t)).toBe('air.noteNoStationNear{"km":"25"}');
    expect(airNote("Modelled values come from the CAMS global model at about 45 km resolution. They are …", t)).toBe("air.noteModel");
    expect(airNote("Something new from the server.", t)).toBe("Something new from the server.");
  });
});
