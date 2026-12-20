# GitHub repository presentation

For the repository owner. The orchestrator or owner sets these; this file only proposes them.

## Description (≤ 350 characters)

> Deci-Breath (v2 of Maunam): open, non-commercial air-quality and noise-pollution data for India. Measured and modelled layers kept separate, with confidence tiers and open methods. For citizens, researchers and pollution control boards. Independent project; not affiliated with CPCB or any government body.

300 characters. Notes on wording:

- "for India", not "for all of India": until the v2 workstreams merge, the live demo covers
  noise in Chennai (Bengaluru returns 503). Switch to "for all of India" once the air layer and
  India-wide places are live.
- No "forecasts", "real-time", "citizen sensors" or "validated": none of these is true of the
  live product today. The modelled air source has forecasts, but v2 does not publish them as a
  feature.

Website field: `https://deci-breath.vercel.app`.

## Topics (15)

```
air-quality
noise-pollution
india
open-data
environmental-data
aqi
geospatial
postgis
fastapi
react
pwa
maplibre
kriging
citizen-science
public-health
```

## Social preview

File: [`docs/brand/social-preview.png`](social-preview.png) (1280 × 640, under 1 MB), rendered
from [`social-preview.svg`](social-preview.svg) by [`render.mjs`](render.mjs).

1. Open <https://github.com/Sarika1205/Deci-Breath> and go to **Settings → General**.
2. Under **Social preview**, choose **Edit → Upload an image…**.
3. Upload `docs/brand/social-preview.png` (download it from the repository first).
4. Check the preview in a link unfurl (for example paste the repo URL into a chat) after a few
   minutes; caches can take time to update.

`frontend/public/og.png` (1200 × 630) is the Open Graph image for the web app; the frontend
workstream wires it into `index.html` (`og:image`, `twitter:card`).

## Brand reference

- Name: **Deci-Breath** (decibel + breath: the noise you hear and the air you breathe) — "Deci-Breath: air & noise for India". The noise
  layer is **Maunam** (मौनम्, silence).
- Taglines: EN "Clean air. Quiet streets. Open data for every Indian city." HI "साफ़ हवा, शांत
  शहर — हर भारतीय के लिए खुला डेटा।"
- Palette: ink `#14172E`, indigo `#3A3F8F`, periwinkle `#9DB4FF`, lavender `#B8A1FF`, sand
  `#F4EFE6`, slate `#5B6178`. Never use AQI category colours in brand elements.
- Mark: a wind curve over sound bars that fade to silence ([`logo.svg`](logo.svg),
  [`favicon.svg`](favicon.svg); also in `frontend/public/deci-breath-logo.svg` and
  `deci-breath-favicon.svg`). Original artwork made for this project.
- Footer line on every public image: "Independent open project — not a Government of India
  service". No government emblems, no flags.
- Avoid the names Vayu, Saans and Pavan (used by existing air-quality apps or government
  platforms).
- **Trademark:** no search has been done. Run a search on IP India's public search
  (<https://tmrsearch.ipindia.gov.in/>) for "Deci-Breath" and "Maunam" in at least classes 9
  (software), 35, 42 (SaaS) and 44 before any formal launch, and consider a professional
  clearance opinion.

## Re-rendering the images

Install into a scratch directory on a drive with space (the renderer needs ~400 MB):

```sh
mkdir brand-tmp && cd brand-tmp && npm init -y
npm i playwright@1 @fontsource/fraunces @fontsource/schibsted-grotesk @fontsource/ibm-plex-mono @fontsource/noto-serif-devanagari
npx playwright install chromium
cp <repo>/docs/brand/render.mjs . && node render.mjs <repo> ./node_modules
```

Outputs: `docs/brand/social-preview.{svg,png}`, `frontend/public/og.{svg,png}`,
`docs/brand/logo-{32,512}.png`. Open the PNGs and check the text renders, not boxes.
