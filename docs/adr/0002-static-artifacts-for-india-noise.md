# 0002. India-wide noise as committed static artifacts, not a database

Date: 2026-12-20. Status: accepted.

## Context

The NoiseCapture India export is the only open crowd noise source for the whole country. v2
publishes per-place summaries for every district with data. The live API runs on free tiers
(Render web service, free Postgres that expires after 30 days, see
[architecture.md](../architecture.md#deployment)). The v1 path (snapshot → PostGIS → pipeline)
takes minutes per city at container start and does not scale to hundreds of districts on that
hardware. The source is updated nightly, but noise climatology changes slowly.

## Decision

Build India-wide noise summaries offline from a pinned export and commit them as static,
hashed artifacts (files in the repository, served by the API and cacheable by the CDN). The
database stays for the v1 city models, accounts, contributions and complaints.

## Consequences

- Reproducible and reviewable: a change in numbers is a diff in a pull request, with the
  source snapshot hash recorded.
- Cold starts do not depend on a long pipeline; the free Postgres expiry does not lose the
  India layer.
- Updates are batch, not live. A scheduled job checks the export weekly and opens a pull
  request for human review instead of publishing automatically
  ([data-collection-strategy.md](../data-collection-strategy.md#update-pipeline)).
- Repository size grows with each artifact version; artifacts must stay compact (aggregates,
  not raw points). Raw points are never committed.
- App contributions are not in these artifacts; they stay in the database under the
  k-anonymity rule in [privacy.md](../privacy.md).
