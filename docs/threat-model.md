# Threat model

Scope: the Deci-Breath web app, API, data pipeline and repository as of `main` after the v2
merge (December 2026). Method: list assets and actors, walk STRIDE (Spoofing, Tampering, Repudiation,
Information disclosure, Denial of service, Elevation of privilege) over the main flows, and map
each threat to the control in the code today. **Gaps are marked as gaps.** This is a
maintainer's review, not an independent audit or penetration test.

Code references are relative to `backend/decibreath/`. Security contact: [SECURITY.md](../SECURITY.md).

## Assets

| Asset | Why it matters |
|---|---|
| Published numbers (noise levels, hotspots, AQI, tiers) | People and officials act on them; credibility is the project's only currency |
| Source snapshots and committed artifacts | Every number must trace to them (`data/snapshots/manifest.json`) |
| Accounts: email, password hash, Google ID, role | Personal data; roles gate official and admin functions |
| Contributor readings | Location (snapped to 100 m) and time: a movement trace if aggregated per person |
| Complaints: location, description, photo | Personal data; may identify complainant or the accused source |
| Query locations (address report, air lookups, routes) | Reveal where a person lives or goes |
| API keys, JWT secret, data.gov.in key, OAuth secrets | Abuse of quotas, impersonation |
| Audit log | Accountability for role changes, case updates, exports |
| Admin and official accounts | Can change roles, case statuses and export evidence packs |
| CI/CD and dependencies | A compromised build ships to every user |

## Actors

- **Anonymous visitors** and **scrapers** (benign or abusive).
- **Contributors** (verified email, opted in) — honest, careless or malicious.
- **Complainants** and the **subjects of complaints** (a venue, a factory, a neighbour).
- **Officials** (granted by an admin after a request) and **admins**.
- **External attacker** targeting accounts, infrastructure or the supply chain.
- **Upstream sources** that change, break or return bad data (CPCB, NoiseCapture, Open-Meteo).
- **Readers who mis-read** modelled data as measurement (not malicious, but the most likely harm).

## Threats and controls

Status: **In place** (control exists in code), **Partial**, **Gap** (not implemented), **v2**
(added by a v2 workstream, now merged; re-verify against the code when changing it).

### 1. Abuse of complaints and recordings

| STRIDE | Threat | Control | Status |
|---|---|---|---|
| S | Fake accounts file complaints against a rival venue or neighbour | Complaints need a verified email (`VerifiedUser`, `api/routes/complaints.py`); write limit 30/min per account (`auth/deps.py`, `config.py: rate_write`); complaints are grouped into cases, and public view shows only case centroids rounded to ~100 m and counts (`api/routes/complaints.py`) | Partial: no per-target throttling or reputation; disposable emails pass verification |
| T | Photos carrying hidden data or exploits | Upload decoded and re-encoded, size- and pixel-limited, EXIF stripped (`services/complaints.py`) | In place |
| I | Complaint text or photo identifies the complainant | Descriptions and photos visible only to officials (`api/routes/dashboard.py`, `Official` dependency) | In place |
| R | Official changes a case status and denies it | Case updates written to the audit log (`api/routes/dashboard.py` → `services/audit.py`) | In place |
| — | Defamation: a case or hotspot labelled as a named business | No business names on hotspots; cases are places, not accusations | Partial: free-text descriptions are not moderated before officials see them |

### 2. Data poisoning of crowd data

| STRIDE | Threat | Control | Status |
|---|---|---|---|
| T | A contributor submits fabricated loud (or quiet) readings to move a cell or hotspot | Contributor role needs verified email and opt-in (`api/routes/me.py`); value ranges enforced (`ReadingIn`: LAeq 20–130 dB, duration 10–600 s); 30 readings per hour per account (`api/routes/contributions.py`); confidence capped at 0.6; each track counts once in a cell (`ml/aggregate.py`) | Partial |
| T | Many sock-puppet accounts outvote real data in a cell | Track weighting limits one person's weight per cell, but not many accounts | **Gap**: no consistency check against neighbouring cells or NoiseCapture, no quarantine of new contributors' readings, no anomaly report |
| T | Poisoned upstream data (NoiseCapture export, CPCB tables) | Snapshots committed and sha256-verified; validation and render checks in CI (`scripts/render_tables.py --check`); India-wide noise updates arrive as a reviewed pull request ([ADR 0002](adr/0002-static-artifacts-for-india-noise.md)) | In place for snapshots; v2 for the weekly PR |
| T | Bad modelled air values (upstream model error, unit change) | Range checks and source/run time on each value | v2: verify in the air workstream |

The published validation numbers use NoiseCapture data only, not app contributions
(`decibreath validate`), so poisoning of contributions cannot change README figures; it can change
the live map.

### 3. Scraping and denial of service

| STRIDE | Threat | Control | Status |
|---|---|---|---|
| D | Request floods on map, report or routing endpoints | Redis fixed-window limits: anonymous reads 120/min per IP (or per account when signed in), auth 10/min, writes 30/min, API keys 60/min (`services/ratelimit.py`, `auth/deps.py`); in-process fallback if Redis is down | In place |
| D | Floods that exhaust upstream quotas (Nominatim, OSRM, Open-Meteo free tier of 10,000 calls/day) | Geocoding cached 7–30 days and held to ≤ 1 req/s; routes cached 6 h (`services/geocode.py`, `services/routing.py`); air cached per grid cell and hour | In place for v1; v2 for air |
| S/D | Per-IP limits bypassed by spoofing `X-Forwarded-For` | Uvicorn runs with `--proxy-headers --forwarded-allow-ips='*'` (`Dockerfile`), which trusts forwarded headers from any peer | **Gap (to verify)**: on hosts where a client can reach the app with its own `X-Forwarded-For`, per-IP limits can be evaded. Restrict trusted proxies to the platform's, or key limits on the platform's client-IP header |
| D | Bulk scraping of the whole dataset | Not a threat to protect against: the data is open. Bulk users are pointed to the committed artifacts and the public API | By design |
| D | Free-tier cold starts and resource limits | Operations workstream (caching, load test) | v2 ([operations.md](operations.md)) |

### 4. API keys and secrets

| STRIDE | Threat | Control | Status |
|---|---|---|---|
| I | Leaked user API key | Keys shown once, stored as SHA-256 hashes, up to 5 per account, revocable (`api/routes/me.py`, [api.md](api.md)) | In place |
| I | Leaked server secrets (JWT secret, data.gov.in key, OAuth) | Secrets only from environment variables; production refuses the development JWT secret (`config.py`); `.env` ignored | In place |
| I | data.gov.in key exposed to browsers | CAAQMS fetched server-side only; key never sent to the client | v2: verify |
| S | Forged session tokens | 10-minute JWT access tokens, rotating refresh tokens with reuse detection, sessions revoked on reset and role change (`auth/`) | In place |

### 5. Privacy of location traces

| STRIDE | Threat | Control | Status |
|---|---|---|---|
| I | Contributor's home or routine inferred from readings | Position snapped to the centre of a 100 m square before storage (`api/routes/contributions.py: fuzz`); cells built only from app contributors published only with ≥ 3 contributors (`ml/pipeline.py: MIN_PRIVATE_CONTRIBUTORS`); export and delete in Account | In place |
| I | Query coordinates (address report, quiet route, v2 air lookups) retained in logs with IP | The app writes no request log of its own, but Uvicorn's default access log records method, path **with query string** (so `lat`/`lon`) and client IP, and the host platform retains it | **Gap**: see [privacy.md](privacy.md#query-locations-and-logs) for the decision and the required change |
| I | Shared report links reveal a home | Stored rounded to ~11 m with a user-chosen label (`api/routes/reports.py`) | Partial: ~11 m can identify a building; the UI should warn |
| I | Third parties learn query locations | Geocoding and routing proxied by our server; no user identity forwarded | In place; air lookups to Open-Meteo should also be server-side and keyed by grid cell, not by the user's exact point (v2: verify) |

### 6. Admin or official account compromise

| STRIDE | Threat | Control | Status |
|---|---|---|---|
| E | Attacker gains an admin account and grants roles or exports data | Role checks on every route (`auth/deps.py: require_role`); argon2id passwords; role changes audited and revoke sessions; officials granted only by an admin after a verified-email request | Partial |
| E | Phishing of an admin password | — | **Gap**: no multi-factor authentication; no alert on new admin sign-in; recommend Google sign-in with MFA for admins as an interim measure |
| R | Admin action without trace | Audit log of sign-ins, failures, role changes, case updates, exports, deletions (`services/audit.py`) | Partial: the audit log lives in the same database an admin could alter; no off-site copy |

### 7. Supply chain

| STRIDE | Threat | Control | Status |
|---|---|---|---|
| T | Malicious or vulnerable dependency | pip-audit and npm audit in CI, Dependabot, CodeQL ([SECURITY.md](../SECURITY.md)) | In place |
| T | Compromised GitHub Action | Actions referenced by version tag | Partial: not pinned to commit SHAs |
| T | Tampered source data in a pull request | Manifest hashes and render checks in CI; human review of data PRs | In place |

### 8. Misinformation from mis-reading modelled data

| Threat | Control | Status |
|---|---|---|
| A modelled air value is read as a station measurement | Measured and modelled are separate layers with their kind, source, resolution and time on every value ([ADR 0003](adr/0003-modelled-air-open-meteo.md)) | v2 |
| Deci-Breath's computed AQI is cited as the official CPCB figure | Label "Computed by Deci-Breath — not the official CPCB bulletin" ([ADR 0004](adr/0004-naqi-computed-by-us.md)) | v2 |
| A sparse place's single reading is quoted as the district's level | Confidence tiers; sparse places excluded from rankings ([ADR 0005](adr/0005-confidence-tiers.md)) | v2 |
| "98% of cells exceed" quoted as a city-wide rate | README and case study state "along measured routes" next to every share and give the reweighted figure ([selection-bias.md](selection-bias.md)) | In place |
| Screenshots of the map used as legal proof | Evidence packs and docs state phone data is indicative | Partial: evidence packs lack report ID, versions and integrity hash (PROJECT_STATE risk 4) |
| The project is mistaken for a government service | "Independent open project — not a Government of India service" on README, social preview and app; no emblems | In place in docs and brand; app: v2 |

## Top gaps, in priority order

1. Query coordinates in access logs ([privacy.md](privacy.md#query-locations-and-logs)).
2. No MFA for admins and officials.
3. `--forwarded-allow-ips='*'` may let clients evade per-IP rate limits.
4. No consistency or quarantine checks on contributor readings before they reach the live map.
5. Audit log not copied off the primary database.
6. Evidence packs lack integrity metadata.
7. GitHub Actions not pinned to SHAs.

Review this document when a new data source, role or write endpoint is added.
