# Governance

How Deci-Breath decides what to publish, how mistakes get corrected, and what it is not.

## The golden rule

> **Deci-Breath must never confuse a compelling map with scientific evidence.**

It applies to Deci-Breath as a whole. In practice:

- A number is published only if a committed script produces it from committed or archived data.
  No hand-typed figures in the README or the app ([CONTRIBUTING.md](../CONTRIBUTING.md)).
- Measured and modelled values are never mixed without saying so; every value carries its kind,
  source, time and uncertainty ([ADR 0003](adr/0003-modelled-air-open-meteo.md),
  [ADR 0005](adr/0005-confidence-tiers.md)).
- Where data is thin, we say "not enough data" rather than draw a confident colour.
- We report results that go against us (for example, that "flag every cell" beats the hotspot
  model on F1, [evaluation.md](evaluation.md)) as prominently as results that go for us.
- We do not describe the platform as scientifically validated or independently audited. It is
  neither.

## Independence and no endorsement

Deci-Breath is an **independent open project — not a Government of India service.** It is not
affiliated with, funded by or endorsed by the Central Pollution Control Board, any State
Pollution Control Board, any ministry, municipal body or Smart City SPV, NoiseCapture, Open-Meteo
or Copernicus. Using their published data does not imply their endorsement. Deci-Breath does not use
government emblems, flags or names that suggest official status. Any future partnership will be
announced with its terms, and the data it brings will be labelled with its source.

Deci-Breath is non-commercial. It does not sell data, accept advertising, or rank businesses for
payment.

## Data stewardship

| Role | Responsibility |
|---|---|
| Maintainer | Owns releases, merges data and model changes, answers correction requests |
| Reviewer (any second person, when available) | Reviews data and model pull requests before merge |
| Contributors | Own their readings; can export or delete them at any time ([privacy.md](privacy.md)) |
| Upstream sources | Own their data and licences; we republish under their terms ([data-sources.md](data-sources.md)) |

Stewardship rules:

- **Provenance:** every source snapshot is hashed in a manifest; every published artifact
  records the snapshot hashes and code version it was built from.
- **Licences:** each source's licence is recorded before first use and respected downstream
  (ODbL share-alike for NoiseCapture and OSM derivatives, CC BY attribution for Open-Meteo,
  GODL for CPCB). Sources whose terms forbid redistribution (for example WAQI) are not used
  ([data-collection-strategy.md](data-collection-strategy.md)).
- **No substitutes:** a missing or broken source is shown as missing or stale, never replaced
  with generated data.
- **Archive:** archived public data (CPCB station snapshots, model output) is kept so past
  published numbers can be reproduced.

## Correction requests

Anyone can ask for a correction: a resident, a business owner, a researcher, an official.

1. Open a GitHub issue with the place, the number shown, what you believe is wrong and any
   evidence (for example a calibrated meter reading with its certificate, or an official
   document). For anything personal or sensitive, contact the maintainer privately instead.
2. The maintainer acknowledges it, aiming for 7 days, and labels it `correction`.
3. Outcomes:
   - **Error in our processing** (bug, wrong unit, wrong place name, wrong boundary join): fixed
     in code, numbers regenerated, change noted in [CHANGELOG.md](../CHANGELOG.md).
   - **Upstream data issue**: reported to the source; the value is flagged in the app with a
     note until the source corrects it. We do not edit upstream values by hand.
   - **Disagreement with a model estimate**: the estimate stays if the method was followed, but
     the evidence is recorded and, if it is a calibrated measurement, considered as validation
     data.
4. Closed issues stay public, so the record of corrections is open.

## Model-change review rule

Any change that can move a published number — cleaning rules, aggregation, the noise or air
model, confidence-tier thresholds, AQI breakpoints, boundaries, or a new source — follows this
rule:

1. **Pull request only.** No direct pushes to the release branch for data or model changes.
2. **Show the effect.** The pull request regenerates the affected artifacts and tables
   (`scripts/render_tables.py`) and summarises how headline numbers moved, including any that
   got worse.
3. **Pre-declare the test.** If the change is claimed to be an improvement, the evaluation and
   the decision rule are stated before the result is seen, as in [evaluation.md](evaluation.md).
4. **CI green**, including the docs-drift check.
5. **Second review** by someone other than the author when available; if the maintainer is the
   only reviewer, the pull request stays open at least 48 hours before merge.
6. **Record it** in the CHANGELOG, and in an ADR if it changes a decision in [adr/](adr/).

Automatic publication without review is allowed only for feeds republished as they are
(station readings, upstream model output with its run time), as set out in
[data-collection-strategy.md](data-collection-strategy.md#update-pipeline).

## Translations

Hindi, Tamil and Kannada interface strings were drafted with machine assistance. They are marked
as such until a native speaker has reviewed them. Health and legal wording (AQI categories,
noise limits) must be reviewed before release in that language.
