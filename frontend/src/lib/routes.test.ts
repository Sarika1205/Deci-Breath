import { describe, expect, it } from "vitest";
import en from "../locales/en";
import { ApiError } from "./api";
import { errorKey, fmtPt, placeFromParam, routeProblem } from "./routes";

const lucknow = { lat: 26.84, lon: 80.94, label: "Hazratganj" };
const lucknow2 = { lat: 26.852, lon: 80.95, label: "Charbagh" };
const routes = en.routes as Record<string, string>;

describe("routes helpers", () => {
  it("parses lon,lat links inside India only", () => {
    expect(placeFromParam("80.2337,13.0418")).toEqual({ lon: 80.2337, lat: 13.0418, label: "13.0418°N, 80.2337°E" });
    for (const bad of [null, "", "abc", "80.2,13.0,1", "-0.1,51.5", "13.0418,80.2337", ","]) expect(placeFromParam(bad), String(bad)).toBeNull();
  });

  it("formats points the way the API expects (lon,lat)", () => {
    expect(fmtPt(lucknow)).toBe("80.94000,26.84000");
  });

  it("explains unroutable pairs before calling the server", () => {
    expect(routeProblem(lucknow, lucknow2)).toBeNull();
    expect(routeProblem(lucknow, { lat: 51.5, lon: -0.1, label: "London" })).toEqual({ key: "routes.outsideIndia" });
    expect(routeProblem(lucknow, { lat: 28.61, lon: 77.21, label: "Delhi" })).toEqual({ key: "routes.tooFar", km: 417 });
    expect(routeProblem(lucknow, { ...lucknow, lat: lucknow.lat + 0.0001 })).toEqual({ key: "routes.samePlace" });
  });

  it("maps failures to translated messages, never raw server text", () => {
    expect(errorKey(new ApiError(422, "Both ends must be in India."))).toBe("routes.errInvalid");
    expect(errorKey(new ApiError(429, "x"))).toBe("routes.errBusy");
    for (const s of [500, 502, 503, 504]) expect(errorKey(new ApiError(s, "x"))).toBe("routes.errRouter");
    expect(errorKey(new ApiError(404, "x"))).toBe("routes.errGeneric");
    expect(errorKey(new TypeError("Failed to fetch"), false)).toBe("routes.errOffline");
    expect(errorKey(new TypeError("Failed to fetch"), true)).toBe("routes.errGeneric");
    for (const k of ["errInvalid", "errBusy", "errRouter", "errOffline", "errGeneric", "outsideIndia", "tooFar", "samePlace"]) expect(routes[k]).toBeTruthy();
  });
});
