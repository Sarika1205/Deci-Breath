# 0004. Indian National AQI computed by us, labelled as not official

Date: 2026-12-20. Status: accepted.

## Context

Residents understand AQI categories better than µg/m³. CPCB publishes the National AQI method
(sub-indices from published breakpoints, overall AQI as the maximum sub-index, with minimum
pollutant and averaging-period requirements) and a daily official bulletin. Our inputs differ
from the bulletin's: modelled concentrations, or station snapshots with gaps, and our own
averaging windows.

## Decision

- Deci-Breath computes the NAQI itself from the published breakpoints, for both measured and modelled
  inputs, and shows which pollutants and averaging windows were used.
- Every AQI value is labelled **"Computed by Deci-Breath — not the official CPCB bulletin"**, and a
  modelled AQI is labelled as modelled.
- Where the method's data requirements are not met (for example too few pollutants or hours),
  the value is marked incomplete or not shown, rather than filled.
- AQI category colours are used only for AQI values, never in the brand (see ADR 0001).

## Consequences

- Our AQI can differ from the CPCB bulletin for the same place and day; the UI and docs say
  that this is expected and link to CPCB for the official figure.
- The breakpoint table lives in code with unit tests against worked examples, so a CPCB revision
  is a reviewed code change.
