import { describe, expect, it } from "vitest";
import { documentTitle, titleKey } from "./titles";

describe("document titles", () => {
  it("names each route, and unknown paths as not found", () => {
    expect(titleKey("/")).toBe("");
    expect(titleKey("/here")).toBe("nav.here");
    expect(titleKey("/r/abc-123")).toBe("nav.here");
    expect(titleKey("/verify")).toBe("auth.verifyTitle");
    expect(titleKey("/no-such-page")).toBe("app.notFoundTitle");
  });
  it("formats page · app, and drops a trailing ellipsis", () => {
    expect(documentTitle("Quiet routes", "Deci-Breath — home", "Deci-Breath")).toBe("Quiet routes · Deci-Breath");
    expect(documentTitle("Confirming your email…", "h", "Deci-Breath")).toBe("Confirming your email · Deci-Breath");
    expect(documentTitle("", "Deci-Breath — air & noise for India", "Deci-Breath")).toBe("Deci-Breath — air & noise for India");
  });
});
