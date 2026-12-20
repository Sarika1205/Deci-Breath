// Builds the Deci-Breath social-preview SVGs and renders them (and the logo) to PNG.
//
//   npm i playwright@1 @fontsource/fraunces @fontsource/schibsted-grotesk @fontsource/ibm-plex-mono
//   npx playwright install chromium
//   cp <repo>/docs/brand/render.mjs . && node render.mjs <repo-root> ./node_modules
//
// Outputs: docs/brand/social-preview.{svg,png} (1280x640), frontend/public/og.{svg,png}
// (1200x630), docs/brand/logo-{32,512}.png. Palette and copy: docs/brand/github.md.
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { chromium } from "playwright";

const [repo, nm] = process.argv.slice(2);
if (!repo || !nm) throw new Error("usage: node render.mjs <repo-root> <node_modules-dir>");

const C = { ink: "#14172E", indigo: "#3A3F8F", peri: "#9DB4FF", lav: "#B8A1FF", sand: "#F4EFE6", slate: "#5B6178" };
const SERIF = "Fraunces, Georgia, 'Times New Roman', serif";
const SANS = "'Schibsted Grotesk', 'Segoe UI', Arial, sans-serif";
const MONO = "'IBM Plex Mono', Consolas, monospace";

// The mark (docs/brand/logo.svg, 64x64 units): a breath curl whose stream flows into a
// decibel waveform. `inner` is everything but the root <svg>, so it can be placed in a card.
const MARK = `<rect width="64" height="64" rx="14" fill="${C.ink}"/>
      <path d="M21.5 26a6.5 6.5 0 1 0-6.5 6H26" fill="none" stroke="url(#mark-g)" stroke-width="4.6" stroke-linecap="round" stroke-linejoin="round"/>
      <g fill="url(#mark-g)">
        <rect x="29" y="25" width="5" height="14" rx="2.5"/>
        <rect x="36" y="16" width="5" height="32" rx="2.5"/>
        <rect x="43" y="21" width="5" height="22" rx="2.5"/>
        <rect x="50" y="26" width="5" height="12" rx="2.5"/>
      </g>`;

function card(W, H) {
  const s = H / 640; // layout is drawn for 640 px height and scaled
  const L = 84 * s;
  const n = (v) => +(v * s).toFixed(1);
  // Illustration (bottom right): the mark at large scale. A breath curl, a stream that
  // drifts on a gentle wave, then breaks into a decibel waveform that fades out.
  const xr = W - 560 * s;
  const cx = xr + 70 * s;
  const cy = n(392);
  const r = n(48);
  const base = n(440); // stream / waveform centre line
  let stream = `M${(cx + r).toFixed(1)} ${cy}A${r} ${r} 0 1 0 ${cx.toFixed(1)} ${(cy + r).toFixed(1)}`;
  const sx = cx, ex = xr + 214 * s;
  for (let k = 1; k <= 24; k++) {
    const t = k / 24;
    stream += ` L${(sx + t * (ex - sx)).toFixed(1)} ${(base + 10 * s * Math.sin(t * Math.PI * 2) * (1 - t)).toFixed(1)}`;
  }
  const heights = [56, 132, 92, 184, 120, 150, 76, 104, 44, 18];
  const bars = heights
    .map((h, k) => {
      const x = xr + (232 + k * 30) * s;
      const op = (1 - 0.06 * k).toFixed(2);
      return `<rect x="${x.toFixed(1)}" y="${(base - (h * s) / 2).toFixed(1)}" width="${n(14)}" height="${n(h)}" rx="${n(7)}" fill="url(#deco-g)" fill-opacity="${op}"/>`;
    })
    .join("\n    ");
  // A second, fainter breath of air above the stream.
  let air = "";
  for (let k = 0; k <= 40; k++) {
    const t = k / 40;
    const x = xr + (150 + t * 330) * s;
    air += `${k ? " L" : "M"}${x.toFixed(1)} ${n(318 + 12 * Math.sin(t * Math.PI * 2 + 0.6) * (1 - 0.4 * t))}`;
  }
  const ar = n(16);
  const ax = xr + 480 * s;
  const ay = n(318 + 12 * Math.sin(Math.PI * 2 + 0.6) * 0.6);
  air += ` A${ar} ${ar} 0 1 0 ${(ax - ar).toFixed(1)} ${(ay - ar).toFixed(1)}`;
  const ms = (44 * s) / 64; // small mark in the header: 44 px box
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="Deci-Breath — air and noise for India. Clean air. Quiet streets. Open data for every Indian city.">
  <title>Deci-Breath — air and noise for India</title>
  <defs>
    <linearGradient id="mark-g" x1="9" y1="0" x2="56" y2="0" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="${C.peri}"/><stop offset="1" stop-color="${C.lav}"/></linearGradient>
    <linearGradient id="deco-g" x1="${xr.toFixed(1)}" y1="0" x2="${(W - 40 * s).toFixed(1)}" y2="0" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="${C.indigo}"/><stop offset="1" stop-color="${C.lav}"/></linearGradient>
  </defs>
  <rect width="${W}" height="${H}" fill="${C.sand}"/>
  <path d="${air}" fill="none" stroke="${C.peri}" stroke-opacity="0.7" stroke-width="${n(6)}" stroke-linecap="round" stroke-linejoin="round"/>
  <path d="${stream}" fill="none" stroke="url(#deco-g)" stroke-width="${n(14)}" stroke-linecap="round" stroke-linejoin="round"/>
  <g>
    ${bars}
  </g>
  <g>
    <g transform="translate(${L.toFixed(1)} ${n(78)}) scale(${ms.toFixed(4)})">
      ${MARK}
    </g>
    <text x="${n(84 + 60)}" y="${n(107)}" font-family="${MONO}" font-weight="500" font-size="${n(17)}" letter-spacing="${n(2.4)}" fill="${C.slate}">AIR &amp; NOISE FOR INDIA</text>
  </g>
  <text x="${L}" y="${n(258)}" font-family="${SERIF}" font-weight="600" font-size="${n(118)}" letter-spacing="${n(-2)}" fill="${C.ink}">Deci-Breath</text>
  <text x="${L}" y="${n(338)}" font-family="${SERIF}" font-weight="600" font-size="${n(46)}" fill="${C.indigo}">decibel + breath</text>
  <rect x="${L}" y="${n(392)}" width="${n(64)}" height="${n(3)}" fill="${C.ink}"/>
  <text font-family="${SANS}" font-size="${n(31)}" fill="${C.ink}">
    <tspan x="${L}" y="${n(448)}">Clean air. Quiet streets.</tspan>
    <tspan x="${L}" y="${n(490)}">Open data for every Indian city.</tspan>
  </text>
  <text x="${L}" y="${n(578)}" font-family="${MONO}" font-weight="500" font-size="${n(15)}" letter-spacing="${n(0.6)}" fill="${C.slate}">Independent open project — not a Government of India service</text>
</svg>
`;
}

const font = (pkg, file) => pathToFileURL(join(nm, "@fontsource", pkg, "files", file)).href;
const faces = `
@font-face{font-family:Fraunces;font-weight:600;src:url(${font("fraunces", "fraunces-latin-600-normal.woff2")})}
@font-face{font-family:'Schibsted Grotesk';font-weight:400;src:url(${font("schibsted-grotesk", "schibsted-grotesk-latin-400-normal.woff2")})}
@font-face{font-family:'IBM Plex Mono';font-weight:500;src:url(${font("ibm-plex-mono", "ibm-plex-mono-latin-500-normal.woff2")})}`;

const browser = await chromium.launch();
async function shot(svg, W, H, out) {
  const page = await browser.newPage({ viewport: { width: W, height: H } });
  await page.setContent(`<!doctype html><meta charset="utf-8"><style>${faces}html,body{margin:0}svg{display:block}</style>${svg}`);
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({ path: out, omitBackground: true });
  await page.close();
}

for (const [W, H, svgOut, pngOut] of [
  [1280, 640, "docs/brand/social-preview.svg", "docs/brand/social-preview.png"],
  [1200, 630, "frontend/public/og.svg", "frontend/public/og.png"],
]) {
  const svg = card(W, H);
  writeFileSync(join(repo, svgOut), svg);
  await shot(svg, W, H, join(repo, pngOut));
}
const logo = readFileSync(join(repo, "docs/brand/logo.svg"), "utf8");
for (const px of [32, 512]) {
  await shot(logo.replace("<svg ", `<svg width="${px}" height="${px}" `), px, px, join(repo, `docs/brand/logo-${px}.png`));
}
await browser.close();
