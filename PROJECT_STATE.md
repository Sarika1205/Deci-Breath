# Project state

Last updated: 2026-12-19. Working branch: `m1-reconcile`.

This file records what is done, what is next and what is risky. Numbers quoted here must come from
`data/validation/results.json`, `data/snapshots/manifest.json` or a CI log linked below.

## Milestones

| # | Milestone | Status |
|---|---|---|
| M1 | Number reconciliation, green CI, scripted README tables, ≥ 15 e2e journeys | in progress |
| M2 | Selection-bias analysis and bias-aware headline estimates | not started |
| M3 | Stronger baselines, spatial-block CV, uncertainty calibration | not started |
| M4 | Live deployment hardening, scheduled ingestion, city onboarding | not started |
| M5 | Phone calibration study and ground-truth field campaign (needs field data) | not started |
| M6 | UX, i18n, accessibility, privacy/DPDP review, abuse protection | not started |
| M7 | Real stakeholder pilot, open dataset with DOI, methods write-up | not started |

## Audit baseline (before M1, 2026-12-19)

Verified:
- CI on `main`: ruff, mypy clean; pytest 48 passed with PostGIS; line coverage 68 % (no gate).
- Frontend lint, typecheck, 8 unit tests and build pass.
- Numbers that exist in `results.json` are quoted correctly. In the committed content only 3 of 9
  snapshot files matched `manifest.json`: the 2 CPCB CSVs were hashed with CRLF but committed with
  LF (they matched only in a Windows working tree; fixed in M1 with `.gitattributes`), and the 4
  OSM files had no hash.
- Live demo responds: https://maunam.vercel.app (API on https://maunam.onrender.com). Bengaluru
  returns 503 (model never built on the host).

Wrong or unproven at baseline:
- README said 9 of 10 Chennai stations exceed the night limit; the data says 10 of 10.
- Headline cell-exceedance figures (e.g. "98 %"), night-cell counts and hotspot figures were not
  produced by any committed script; they came from a live database.
- "Hotspots" counts were all HDBSCAN clusters, not only clusters ≥ 3 dB over the limit.
- Test-cell base rates are 0.941 (Chennai) and 0.896 (Bengaluru): flagging every cell would beat
  both the clustering and the threshold method on F1. To be re-evaluated in M3.
- Night levels are mostly imputed; imputed flags were not stored, and hotspot ranking used them.
- e2e: 3 tests, 2 failing on `main`.

## M1 progress

Done: (filled in as work lands)

Next:
- Regenerate `results.json` in CI with provenance and headline blocks; commit; render tables.
- Get backend, e2e, docs-drift and reproduce jobs green on the branch.

## Risks

1. Hotspot model does not beat the trivial "flag all" predictor at current base rates (M3).
2. Night claims rest on imputed values from ~15 measured cells (M2/M3).
3. Exceedance shares describe cells along measured routes, not the city (M2).
4. Evidence packs lack report ID, versions, integrity hash and legal citation (M6/§8E).
5. Backend cannot be tested on the maintainer's machine; CI is the only test environment.
