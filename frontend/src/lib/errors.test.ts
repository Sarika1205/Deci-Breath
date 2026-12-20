import type { TFunction } from "i18next";
import { describe, expect, it } from "vitest";
import { ApiError } from "./api";
import en from "../locales/en";
import hi from "../locales/hi";
import kn from "../locales/kn";
import ta from "../locales/ta";
import { errorText, fieldTexts, safeNext, serverText } from "./errors";

const t = ((k: string) => `<${k}>`) as unknown as TFunction;

describe("errorText", () => {
  it("translates network, rate-limit and server failures", () => {
    expect(errorText(new TypeError("Failed to fetch"), t)).toBe("<errors.offline>");
    expect(errorText(new ApiError(429, "Too Many Requests"), t)).toBe("<errors.tooMany>");
    expect(errorText(new ApiError(503, "Service Unavailable"), t)).toBe("<errors.server>");
  });
  it("translates server explanations it knows and keeps the rest", () => {
    expect(errorText(new ApiError(403, "That password isn't right."), t)).toBe("<errors.wrongPassword>");
    expect(errorText(new ApiError(409, "A resolved case can't move to new."), t)).toBe("<errors.caseMove>");
    expect(errorText(new ApiError(422, "Complaints are passed to the noise cells of Chennai and Bengaluru only for now."), t)).toBe("<errors.complaintOutside>");
    expect(errorText(new ApiError(418, "Something brand new."), t)).toBe("Something brand new.");
    expect(errorText(new ApiError(400, ""), t)).toBe("<errors.generic>");
    expect(errorText("weird", t)).toBe("<errors.generic>");
  });
});

describe("safeNext", () => {
  it("allows same-site paths only", () => {
    expect(safeNext("/complain")).toBe("/complain");
    expect(safeNext("/account?tab=keys")).toBe("/account?tab=keys");
    expect(safeNext(null)).toBe("/");
    expect(safeNext("https://evil.example/")).toBe("/");
    expect(safeNext("//evil.example")).toBe("/");
    expect(safeNext("/\\evil.example")).toBe("/");
  });
});

describe("server messages", () => {
  it("translate field messages and every key they use exists in every language", () => {
    expect(fieldTexts({ password: "Use at least 10 characters.", email: "value is not a valid email address: x" }, t))
      .toEqual({ password: "<errors.pwShort>", email: "<errors.badEmail>" });
    const used: string[] = [];
    const spy = ((k: string) => { used.push(k); return k; }) as unknown as TFunction;
    for (const m of ["That email and password don't match.", "That email can't be used. Try signing in, or reset your password.", "This link has expired or was already used.",
      "Choose a stronger password.", "Session ended. Sign in again.", "Sign in to continue.", "Confirm your email address first.", "Your account doesn't have access to this.",
      "That password isn't right.", "You can have up to 5 active keys. Revoke one first.", "Officials must confirm their email first.", "You can't remove your own admin role.",
      "The noise must have happened within the last 30 days.", "Photos must be under 6 MB.", "Use a JPEG, PNG or WebP photo.", "That file isn't a readable image.",
      "No such case.", "Some fields need attention.", "Use at most 256 characters.", "Don't include your email name in the password.", "Use a less repetitive password."]) serverText(m, spy);
    expect(used.every((k) => k.startsWith("errors."))).toBe(true);
    for (const loc of [en, hi, ta, kn]) for (const k of used) expect((loc.errors as Record<string, string>)[k.slice(7)], k).toBeTruthy();
  });
});
