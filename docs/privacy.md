# Privacy

This page describes what Deci-Breath (including the Maunam noise layer) stores and why, for v2. It is
written with India's Digital Personal Data Protection Act, 2023 (DPDP Act) in mind; it is a
maintainer's review, not legal advice, and has not been reviewed by a lawyer.

## Principles

- **Collect the minimum.** The map, the address report and the air report work without an
  account. An account is needed only to contribute readings, file complaints, use API keys or
  act as an official.
- **Coarsen before storing.** Locations are rounded or snapped on the server before anything is
  written.
- **Never audio.** The noise recorder computes levels on the phone; only numbers are sent.
- **Purpose-bound.** Data is used to publish aggregate noise and air information and to route
  complaints to officials. It is not sold, not used for advertising and not shared with third
  parties beyond those listed below. The web app has no third-party analytics or tracking
  scripts.

## Without an account

**Map, address report, quiet routes and (v2) air lookups** send the place you are looking at to
our server. The server uses it to answer and does not save it to the database; cached answers
are keyed by place, not by person. See [Query locations and logs](#query-locations-and-logs)
for what server logs contain.

**Shared report links** store a place rounded to ~11 m and a label you chose. Anyone with the
link can see them; do not share a link to your own home if that concerns you.

## With an account

**What we store about you:** email, display name, password hash (argon2id) or Google account
ID, role, language, and sign-in records in the audit log (IP address, time, action).

**Readings you contribute:** your phone sends its position; the server snaps it to the centre
of a 100 m grid square before anything is written. The exact coordinate is never stored. Only
levels (LAeq, Lmax, duration, calibration offset), the time and the GPS accuracy are sent; no
audio is recorded or transmitted. Map cells built only from Deci-Breath contributors are published
only once at least three different people have contributed there.

**Complaints:** stored with location, time, category and your description. Photos are decoded,
re-encoded and stripped of all metadata (including camera GPS). Photos and descriptions are
visible only to verified officials. The public sees case centroids rounded to ~100 m, counts
and status — never people.

## Query locations and logs

Air-quality and noise lookups carry a location, often a person's home. Decision for v2:

1. **Not stored by the application.** Lookup coordinates are not written to the database, the
   audit log or analytics. The air layer is cached by model grid cell and hour, so the upstream
   provider (Open-Meteo) receives a request from our server for a grid location, never the
   user's identity, and should not receive the user's exact point.
2. **Not logged at full precision.** Request logs must not contain query coordinates finer
   than ~1 km (two decimal places) or place-search text, and must not keep them alongside a
   full IP address beyond the host's minimum retention.
3. **No analytics on locations.** Usage statistics, if added, count requests per endpoint and
   per coarse region only.

**Current state (gap).** The application writes no request log of its own, but the API server
(Uvicorn) runs with its default access log, which records each request's path **including the
query string** (so the `lat` and `lon` of report, route and air lookups, and geocoder search
text) together with the client IP. The hosting platform keeps those logs for its own retention
period. Until this is fixed, treat lookups as visible to the operator and the host. The fix
belongs to the ops workstream (logging that drops or rounds coordinates and search text, or the
access log disabled) and is tracked in [threat-model.md](threat-model.md#top-gaps-in-priority-order).

## Your rights and controls

Under the DPDP Act you can access, correct and erase your personal data, and withdraw consent.

- Account → *Download my data* (JSON) and *Delete my account*. Deleting removes your account,
  every reading you contributed, and your complaint photos and descriptions. Complaints stay in
  their case as anonymous reports so a case is not erased by one person withdrawing.
- Correct your name or language in Account. For anything else, or to raise a grievance, contact
  the maintainer through the GitHub repository (use a private security advisory for anything
  sensitive). Deci-Breath is a volunteer project and has no appointed Data Protection Officer.
- **Consent:** contributing readings and filing complaints are opt-in actions, explained where
  the data is collected. Withdrawing consent means deleting the data above.
- **Children:** accounts are intended for adults (18+). The DPDP Act requires verifiable
  parental consent before processing children's data, which Deci-Breath does not implement; school
  projects should record through a teacher's account.

## Retention

| Data | Kept |
|---|---|
| Account data | Until you delete the account |
| Contributed readings | Until you delete them or the account |
| Complaints | Photos and descriptions until you delete the account; anonymised case records thereafter |
| Audit log | Indefinitely at present (gap: a retention limit should be set) |
| Server access logs | Host platform's retention (see the gap above) |
| Archived public data (CPCB snapshots, model output) | Indefinitely; contains no personal data |

## Third parties

Address search goes through our server to Nominatim (OpenStreetMap Foundation); route requests
go to routing.openstreetmap.de. Map tiles come from OpenFreeMap: your browser fetches them
directly, so OpenFreeMap sees your IP address and the map area you view. In v2, air-quality model
data is fetched by our server from Open-Meteo, and CPCB station data from data.gov.in. We send
them the place or grid location queried, not your identity. Hosting: Vercel (web app) and Render
(API, database, cache). Sign-in with Google only if you choose it.
