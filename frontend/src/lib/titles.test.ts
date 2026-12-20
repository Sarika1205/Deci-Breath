import { describe, expect, it } from "vitest";
import { documentTitle, titleKey } from "./titles";

describe("document titles", () => {
  it("names each route, and unknown paths as not found", () => {
    expect(titleKey("/")).toBe("");
    expect(titleKey("/here")).toBe("nav.here");
    expect(titleKey("/r/abc-123")).toBe("nav.report");
    expect(titleKey("/verify")).toBe("auth.verifyTitle");
    expect(titleKey("/no-such-page")).toBe("app.notFoundTitle");
  });
  it("formats page · app, and drops a trailing ellipsis", () => {
    expect(documentTitle("Quiet routes", "Anila — home", "Anila")).toBe("Quiet routes · Anila");
    expect(documentTitle("Confirming your email…", "h", "Anila")).toBe("Confirming your email · Anila");
    expect(documentTitle("", "Anila — air & noise for India", "Anila")).toBe("Anila — air & noise for India");
  });
});
