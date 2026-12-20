# 0006. Map boundary policy

Date: 2026-12-20. Status: accepted.

## Context

v2 aggregates data by district and draws India-wide maps. Depicting India's external boundary
differently from the official position is legally sensitive: the Criminal Law Amendment Act,
1961 makes questioning the territorial integrity of India an offence, and the Survey of India
is the authority on the external boundary. Many open global datasets draw disputed areas
differently. District boundaries also change (new districts are created), so any open ADM2
dataset is out of date somewhere.

## Decision

- District geometry for aggregation: **geoBoundaries ADM2** for India (ODbL; 736 districts in
  the release used), with its version recorded.
- India's external outline shown on maps: **Datameet's composite India boundary** (CC BY 4.0),
  which follows the official claims, rather than an outline from a global dataset.
- All boundaries are labelled **indicative** ("Boundaries are indicative and not authoritative")
  in the map attribution and API metadata. Deci-Breath does not publish its own boundary claims.
- The basemap (OpenFreeMap/OSM) is checked for how it renders disputed areas at India zoom
  levels; if it conflicts with the official outline, the outline layer is drawn on top.

## Consequences

- District names and codes may not match the newest notified districts; the place report says
  which boundary release a place comes from.
- Attribution for geoBoundaries and Datameet is required on the map and in the licence notes.
- Any change of boundary source needs a new ADR.
