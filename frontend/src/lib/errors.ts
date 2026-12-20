/** Turn any thrown value into a sentence for people. Network failures, rate limits and server
 * outages get a translated message; API errors whose explanation we know (e.g. "That password
 * isn't right.") are shown in the reader's language; anything else keeps the server's own words. */
import type { TFunction } from "i18next";
import { ApiError } from "./api";

/** Server explanations (backend/decibreath: routes/auth.py, me.py, complaints.py, dashboard.py, admin.py,
 * auth/deps.py, auth/passwords.py, services/complaints.py) mapped to errors.* keys. */
const KNOWN: [RegExp, string][] = [
  [/^That email and password don't match\.$/, "badLogin"],
  [/^That email can't be used\./, "emailTaken"],
  [/^This link has expired or was already used\.$/, "linkExpired"],
  [/^Choose a stronger password\.$/, "weakPassword"],
  [/^Session ended\./, "sessionEnded"],
  [/^Sign in to continue\.$/, "signIn"],
  [/^Confirm your email address first\.$/, "confirmEmail"],
  [/^Your account doesn't have access to this\.$/, "noAccess"],
  [/^That password isn't right\.$/, "wrongPassword"],
  [/^You can have up to 5 active keys\./, "keyLimit"],
  [/^Officials must confirm their email first\.$/, "officialUnverified"],
  [/^You can't remove your own admin role\.$/, "ownAdmin"],
  [/^Complaints are passed to the noise cells of /, "complaintOutside"],
  [/^The noise must have happened within the last 30 days\.$/, "complaintOld"],
  [/^Photos must be under 6 MB\.$/, "photoBig"],
  [/^Use a JPEG, PNG or WebP photo\.$/, "photoType"],
  [/^That file isn't a readable image\.$/, "photoUnreadable"],
  [/^A \w+ case can't move to \w+\.$/, "caseMove"],
  [/^No such (case|user|key|hotspot)\.$/, "notFound"],
  [/^Some fields need attention\.$/, "fields"],
  [/^Use at least \d+ characters\.$/, "pwShort"],
  [/^Use at most \d+ characters\.$/, "pwLong"],
  [/^Don't include your email name in the password\.$/, "pwEmail"],
  [/^Use a less repetitive password\.$/, "pwRepetitive"],
  [/valid email address/i, "badEmail"],
];

/** A server sentence in the reader's language when we know it, else the sentence itself. */
export function serverText(message: string, t: TFunction): string {
  const hit = KNOWN.find(([re]) => re.test(message));
  return hit ? t(`errors.${hit[1]}`) : message;
}

/** Field-level messages from the server ({field: message}), translated where known. */
export function fieldTexts(fields: Record<string, string>, t: TFunction): Record<string, string> {
  return Object.fromEntries(Object.entries(fields).map(([k, v]) => [k, serverText(v, t)]));
}

export function errorText(e: unknown, t: TFunction): string {
  if (e instanceof ApiError) {
    if (e.status === 429) return t("errors.tooMany");
    if (e.status >= 500) return t("errors.server");
    return e.message ? serverText(e.message, t) : t("errors.generic");
  }
  // fetch() rejects with a TypeError when the network is down or the server can't be reached.
  if (e instanceof TypeError) return t("errors.offline");
  return t("errors.generic");
}

/** Only same-site paths may be used as a post-sign-in destination ("//evil.example" is not one). */
export function safeNext(next: string | null, fallback = "/"): string {
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.startsWith("/\\")) return fallback;
  return next;
}
