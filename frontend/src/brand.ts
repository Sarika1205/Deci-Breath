/** v2 brand. The app is Deci-Breath; Maunam remains the name of its noise layer. */
export const NAME = "Deci-Breath";
export const NOISE_LAYER = "Maunam";
export const TAGLINE_EN = "Clean air. Quiet streets. Open data for every Indian city.";
export const TAGLINE_HI = "साफ़ हवा, शांत शहर — हर भारतीय के लिए खुला डेटा।";
export const DISCLAIMER = "Independent open project — not a Government of India service; not affiliated with CPCB.";
export const TITLE = `${NAME} — air & noise for India`;
/** Brand palette. Never used for AQI categories (those are CPCB's, see lib/naqi.ts). */
export const PALETTE = { ink: "#14172E", indigo: "#3A3F8F", periwinkle: "#9DB4FF", lavender: "#B8A1FF", sand: "#F4EFE6", slate: "#5B6178" } as const;
/** Brand assets live in public/ (owned by the brand workstream); paths are stable. */
export const ASSETS = { logo: "/deci-breath-logo.svg", favicon: "/deci-breath-favicon.svg", og: "/og.png" } as const;
