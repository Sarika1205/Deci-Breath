# 0005. Confidence tiers instead of hiding sparse places

Date: 2026-12-20. Status: accepted.

## Context

v1 masked map cells whose model uncertainty was too high (σ > 4.5 dB) and modelled only two
cities. India-wide, most districts have little crowd noise data: a few tracks, often from one
person on one day. Hiding them hides that data exists; showing them like dense places overstates
them.

## Decision

Every India-wide place carries a confidence tier, computed from the evidence behind it (for
example the number of independent tracks, contributors and days):

- **measured** — enough independent measurements to report a level, still from uncalibrated
  phones;
- **modelled** — the level comes from a model, not directly from measurements at that place;
- **sparse** — some measurements exist but too few to report a level; the place is shown with
  its counts and an explicit "not enough data" message.

The thresholds and the exact rule are defined in code and documented in
[india-coverage.md](../india-coverage.md) (v2, in review); they are changed only through the
model-change review in [governance.md](../governance.md).

## Consequences

- Users see where data is thin and can help (record there) instead of seeing a blank.
- Rankings and "loudest district" lists must exclude sparse places, or the thinnest data would
  produce the most extreme numbers.
- The tier is part of every API response, so downstream users cannot drop it silently by
  accident.
