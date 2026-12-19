# 0001. Umbrella brand "Anila"; keep Maunam as the noise layer

Date: 2026-12-20. Status: accepted.

## Context

v1 was "Maunam" (मौनम्, silence): noise only, two cities. v2 adds air quality for all of India.
A noise-only name no longer describes the product. Several air-related names are already in
use by existing air-quality apps or government platforms (for example Vayu, Saans, Pavan), and
reusing them would confuse users and invite conflict.

## Decision

- The product is **Anila** (अनिल, Sanskrit for air or wind): "Anila: air & noise for India".
- **Maunam** remains the name of the noise layer.
- The GitHub repository (`Sarika1205/Maunam`), the Python package (`maunam`), the CLI
  (`maunam …`), API paths and environment variables keep their names. The Vercel and Render
  integrations are bound to the repository name, and renaming would break deploys, links and
  existing API clients for no user benefit.
- Brand palette (ink `#14172E`, indigo `#3A3F8F`, periwinkle `#9DB4FF`, lavender `#B8A1FF`,
  sand `#F4EFE6`, slate `#5B6178`) never uses AQI category colours, so brand elements cannot be
  mistaken for an air-quality reading.
- Every public surface says "Independent open project — not a Government of India service".
  No government emblems or flags.

## Consequences

- README, social preview and app header say Anila; code keeps saying maunam. CONTRIBUTING
  explains the split.
- **Not yet done:** a trademark search on IP India (classes 9, 35, 42 at least) must be run
  before any formal launch. Until then "Anila" is a working name.
