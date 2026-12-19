// Builds the Anila social-preview SVGs and renders them (and the logo) to PNG.
//
//   npm i playwright@1 @fontsource/fraunces @fontsource/schibsted-grotesk \
//         @fontsource/ibm-plex-mono @fontsource/noto-serif-devanagari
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
const DEVA = "'Noto Serif Devanagari', 'Nirmala UI', 'Mangal', serif";
const SANS = "'Schibsted Grotesk', 'Segoe UI', Arial, sans-serif";
const MONO = "'IBM Plex Mono', Consolas, monospace";

function card(W, H) {
  const s = H / 640; // layout is drawn for 640 px height and scaled
  const L = 84 * s;
  const n = (v) => +(v * s).toFixed(1);
  // Wind: three flowing strokes, the first ending in a curl.
  const x0 = W - 600 * s;
  const wind = [
    { y: 196, a: 26, len: 470, op: 1, col: C.indigo, w: 7, curl: true },
    { y: 262, a: 18, len: 520, op: 0.75, col: C.peri, w: 6, curl: false },
    { y: 318, a: 12, len: 400, op: 0.55, col: C.lav, w: 5, curl: true },
  ]
    .map(({ y, a, len, op, col, w, curl }, i) => {
      const xs = x0 + i * 30 * s;
      let d = "";
      const seg = 60;
      for (let k = 0; k <= seg; k++) {
        const t = k / seg;
        const x = xs + t * len * s;
        const yy = y + a * Math.sin(t * Math.PI * 2 + i * 0.9) * (1 - 0.5 * t);
        d += `${k ? " L" : "M"}${x.toFixed(1)} ${n(yy)}`;
      }
      if (curl) {
        const ex = xs + len * s;
        const ey = n(y + a * Math.sin(Math.PI * 2 + i * 0.9) * 0.5);
        const r = n(26 - i * 6);
        d += ` A${r} ${r} 0 1 0 ${(ex - r).toFixed(1)} ${(ey - r).toFixed(1)}`;
      }
      return `<path d="${d}" fill="none" stroke="${col}" stroke-opacity="${op}" stroke-width="${n(w)}" stroke-linecap="round" stroke-linejoin="round"/>`;
    })
    .join("\n    ");
  // Sound: bars symmetric about a centre line, decaying to silence (a dot).
  const bars = [];
  const cy = n(470);
  const nb = 15;
  for (let k = 0; k < nb; k++) {
    const t = k / (nb - 1);
    const h = Math.max(6, 150 * Math.exp(-3.2 * t) * (0.75 + 0.25 * Math.cos(k * 1.7)));
    const x = x0 + k * 34 * s;
    const op = (1 - 0.88 * t).toFixed(2);
    const col = k < nb / 2 ? C.indigo : C.lav;
    if (k === nb - 1) bars.push(`<circle cx="${(x + 6 * s).toFixed(1)}" cy="${cy}" r="${n(5)}" fill="${C.slate}" fill-opacity="0.35"/>`);
    else bars.push(`<rect x="${x.toFixed(1)}" y="${(cy - (h * s) / 2).toFixed(1)}" width="${n(12)}" height="${n(h)}" rx="${n(6)}" fill="${col}" fill-opacity="${op}"/>`);
  }
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="Anila: air and noise for India. Clean air. Quiet streets. Open data for every Indian city.">
  <title>Anila — air and noise for India</title>
  <rect width="${W}" height="${H}" fill="${C.sand}"/>
  <g>
    ${wind}
  </g>
  <g>
    ${bars.join("\n    ")}
  </g>
  <g>
    <rect x="${L}" y="${n(78)}" width="${n(44)}" height="${n(44)}" rx="${n(10)}" fill="${C.ink}"/>
    <path d="M${n(84 + 7.6)} ${n(78 + 13.8)}H${n(84 + 25.3)}a${n(4.5)} ${n(4.5)} 0 1 0 -${n(4.5)} -${n(4.5)}" fill="none" stroke="${C.peri}" stroke-width="${n(3)}" stroke-linecap="round"/>
    <path d="M${n(84 + 7.6)} ${n(78 + 20.6)}H${n(84 + 30.2)}a${n(3.4)} ${n(3.4)} 0 1 1 -${n(3.4)} ${n(3.4)}" fill="none" stroke="${C.peri}" stroke-opacity=".7" stroke-width="${n(3)}" stroke-linecap="round"/>
    <g fill="${C.lav}">
      <rect x="${n(84 + 7.6)}" y="${n(78 + 28.9)}" width="${n(3.4)}" height="${n(8.9)}" rx="${n(1.7)}"/>
      <rect x="${n(84 + 13.8)}" y="${n(78 + 30.6)}" width="${n(3.4)}" height="${n(7.2)}" rx="${n(1.7)}" fill-opacity=".8"/>
      <rect x="${n(84 + 19.9)}" y="${n(78 + 32.3)}" width="${n(3.4)}" height="${n(5.5)}" rx="${n(1.7)}" fill-opacity=".6"/>
      <rect x="${n(84 + 26.1)}" y="${n(78 + 34.0)}" width="${n(3.4)}" height="${n(3.8)}" rx="${n(1.7)}" fill-opacity=".42"/>
    </g>
    <text x="${n(84 + 60)}" y="${n(107)}" font-family="${MONO}" font-weight="500" font-size="${n(17)}" letter-spacing="${n(2.4)}" fill="${C.slate}">AIR &amp; NOISE FOR INDIA</text>
  </g>
  <text x="${L}" y="${n(262)}" font-family="${SERIF}" font-weight="600" font-size="${n(138)}" letter-spacing="${n(-2)}" fill="${C.ink}">Anila</text>
  <text x="${L}" y="${n(352)}" font-family="${DEVA}" font-weight="600" font-size="${n(64)}" fill="${C.indigo}">अनिल</text>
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
@font-face{font-family:'IBM Plex Mono';font-weight:500;src:url(${font("ibm-plex-mono", "ibm-plex-mono-latin-500-normal.woff2")})}
@font-face{font-family:'Noto Serif Devanagari';font-weight:600;src:url(${font("noto-serif-devanagari", "noto-serif-devanagari-devanagari-600-normal.woff2")})}`;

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
