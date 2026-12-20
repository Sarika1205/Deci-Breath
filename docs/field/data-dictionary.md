# Field data dictionary

Generated from the column specs in `backend/decibreath/field/calibration.py` and `campaign.py` by
`python -m decibreath.field.dictionary --write`, so the code and this page cannot disagree (a test
checks it). Blank templates (header only) are in `data/field/templates/`. Copy a template to
`data/field/<name>.csv` and fill it in.

General rules:

- UTF-8 CSV, comma separated, first row is the header exactly as in the template.
- Decimal point `.`; no units in cells (units are in this table).
- Times: ISO 8601 **with the UTC offset**, e.g. `2027-01-09T21:40:00+05:30`.
- `yes`/`no` and other allowed values are case-insensitive.
- Leave optional cells empty rather than writing `NA` or `-`.
- Any row containing the word `EXAMPLE` is rejected — never leave example rows in.
- No personal data: no names (initials only), phone numbers, home addresses, faces.
- The scripts check every row and print *all* problems at once; nothing is written until the sheet is clean.

## `device_registry.csv`

One row per physical phone in the calibration study.

| column | required | type | unit | allowed / range | meaning |
|---|---|---|---|---|---|
| `device_id` | yes | str |  |  | Your label for one physical phone, e.g. P01 |
| `make` | yes | str |  |  | Manufacturer as printed in Settings → About, e.g. Samsung |
| `model` | yes | str |  |  | Marketing model name, e.g. Galaxy A14 |
| `model_code` | no | str |  |  | Model number from Settings → About, e.g. SM-A145F |
| `os` | yes | enum |  | android / ios / other |  |
| `os_version` | yes | str |  |  | e.g. 14 |
| `browser` | yes | str |  |  | Browser and version used to run the app, e.g. Chrome 131 |
| `app_version` | yes | str |  |  | App URL and date used, e.g. web app URL + 2027-01-09 |
| `case_on` | yes | enum |  | yes / no | Phone case fitted during the study |
| `notes` | no | str |  |  | No personal data (no owner names or numbers) |

## `calibration_sessions.csv`

One row per calibration session (one environment, one place, one before/after SLM check).

| column | required | type | unit | allowed / range | meaning |
|---|---|---|---|---|---|
| `session_id` | yes | str |  |  | e.g. S01; one environment, one place, one SLM check pair |
| `start_local` | yes | datetime |  | ISO 8601 with offset, e.g. 2027-01-09T07:30:00+05:30 | Session start, local time with offset |
| `environment` | yes | enum |  | quiet_indoor / moderate / loud_roadside |  |
| `place` | yes | str |  |  | Short description, e.g. 'closed bedroom, fan off' |
| `lat` | no | float | deg | -90 – 90 |  |
| `lon` | no | float | deg | -180 – 180 |  |
| `slm_model` | yes | str |  |  | Sound level meter make/model |
| `slm_class` | yes | enum |  | 1 / 2 | IEC 61672-1 class stated by maker |
| `slm_serial` | no | str |  |  |  |
| `calibrator_model` | yes | str |  |  | Acoustic calibrator make/model (IEC 60942) |
| `calibrator_level_db` | yes | float | dB | 90 – 125 | Nominal, e.g. 94.0 |
| `slm_check_before_db` | yes | float | dB | 80 – 130 | SLM reading on calibrator before |
| `slm_check_after_db` | yes | float | dB | 80 – 130 | SLM reading on calibrator after |
| `windscreen` | yes | enum |  | yes / no | Foam windscreen on the SLM |
| `temperature_c` | no | float | °C | -10 – 55 |  |
| `wind_ms` | no | float | m/s | 0 – 40 | Outdoor only |
| `rain` | yes | enum |  | none / drizzle / rain | Outdoor sessions: must be none |
| `operator` | yes | str |  |  | Initials |
| `notes` | no | str |  |  |  |

## `calibration_readings.csv`

One row per 30 s app recording with the SLM LAeq over the same window. Key: session_id + device_id + rep.

| column | required | type | unit | allowed / range | meaning |
|---|---|---|---|---|---|
| `session_id` | yes | str |  |  |  |
| `device_id` | yes | str |  |  |  |
| `rep` | yes | int |  | 1 – 99 | Repeat number within session for this phone |
| `start_local` | yes | datetime |  | ISO 8601 with offset, e.g. 2027-01-09T07:30:00+05:30 | When you pressed Start in the app and on the SLM |
| `duration_s` | yes | float | s | 10 – 600 | Same window on phone and SLM |
| `phone_laeq_db` | yes | float | dB(A) | 10 – 140 | App result LAeq |
| `phone_lmax_db` | no | float | dB(A) | 10 – 150 | App Lmax |
| `phone_clipped` | yes | enum |  | yes / no | App showed the clipping warning |
| `app_offset_db` | yes | float | dB | -20 – 20 | Offset field in the app; should be 0 |
| `slm_laeq_db` | yes | float | dB(A) | 10 – 140 | SLM LAeq over the same window |
| `slm_lafmax_db` | no | float | dB(A) | 10 – 150 | SLM LAFmax |
| `separation_cm` | yes | float | cm | 0 – 100 | Phone mic to SLM mic |
| `orientation` | yes | enum |  | same / different | Phone mic facing as SLM mic |
| `valid` | yes | enum |  | yes / no | no = something went wrong (touched, moved, call came in) |
| `notes` | no | str |  |  | e.g. horn right next to phone |

## `field_sites.csv`

One row per campaign site as actually established (where the SLM stood). Rows for sites near CPCB monitors are filled in on a scouting visit *before* predictions are frozen, so the predictions use the monitor's true position.

| column | required | type | unit | allowed / range | meaning |
|---|---|---|---|---|---|
| `site_id` | yes | str |  |  | ID from site_plan.csv (use the reserve's ID if you used it) |
| `lat` | yes | float | deg | -90 – 90 | Where the SLM actually stood |
| `lon` | yes | float | deg | -180 – 180 |  |
| `gps_accuracy_m` | yes | float | m | 0 – 500 | Accuracy shown by the GPS app |
| `location_desc` | yes | str |  |  | e.g. 'footpath outside bus stop, east side' |
| `reflect_m` | yes | float | m | 0 – 100 | Distance to nearest wall/vehicle |
| `road_dist_observed_m` | no | float | m | 0 – 2000 |  |
| `zone_observed` | no | enum |  | silence / residential / commercial / industrial | Your judgement on site. Used for the exceedance comparison where given; otherwise the plan's zone is used unless it was only assumed |
| `permission` | yes | enum |  | not_needed / obtained / refused |  |
| `photo_refs` | no | str |  |  | File names; no identifiable faces |
| `notes` | no | str |  |  |  |

## `field_visits.csv`

One row per SLM measurement visit (≥ 15 min, entirely in one legal period).

| column | required | type | unit | allowed / range | meaning |
|---|---|---|---|---|---|
| `visit_id` | yes | str |  |  | e.g. CHE-04-D1 (site, D/N, visit number) |
| `site_id` | yes | str |  |  |  |
| `start_local` | yes | datetime |  | ISO 8601 with offset, e.g. 2027-01-09T07:30:00+05:30 | SLM start, local time with offset |
| `end_local` | yes | datetime |  | ISO 8601 with offset, e.g. 2027-01-09T07:30:00+05:30 | SLM stop |
| `period` | yes | enum |  | day / night | day 06:00–22:00, night 22:00–06:00 |
| `laeq_db` | yes | float | dB(A) | 20 – 140 | SLM LAeq over the whole visit |
| `laeq_at_10min_db` | no | float | dB(A) | 20 – 140 | LAeq shown at 10 min; if it differs from the final by > 1 dB, run 30 min |
| `lafmax_db` | no | float | dB(A) | 20 – 150 |  |
| `la10_db` | no | float | dB(A) | 20 – 150 |  |
| `la90_db` | no | float | dB(A) | 20 – 150 |  |
| `slm_model` | yes | str |  |  |  |
| `slm_class` | yes | enum |  | 1 / 2 |  |
| `calibrator_level_db` | yes | float | dB | 90 – 125 |  |
| `cal_before_db` | yes | float | dB | 80 – 130 |  |
| `cal_after_db` | yes | float | dB | 80 – 130 |  |
| `height_m` | yes | float | m | 0.5 – 3.0 | Microphone height, target 1.2–1.5 |
| `windscreen` | yes | enum |  | yes / no |  |
| `wind_ms` | no | float | m/s | 0 – 40 | Leave empty if not measured; the results count such visits |
| `rain` | yes | enum |  | none / drizzle / rain |  |
| `road_dry` | yes | enum |  | yes / no | Road surface dry (wet roads add tyre noise); no = excluded |
| `dominant_sources` | no | str |  |  | Semicolon list: traffic; horns; construction; people; music; aircraft; rail; religious; industry; generator; animals; other |
| `operator` | yes | str |  |  | Initials |
| `valid` | yes | enum |  | yes / no | no = interrupted, meter moved, etc. |
| `notes` | no | str |  |  |  |

## `predictions.csv` / `predictions_offline.csv`

Written by `campaign predict` (the app's masked values) and `campaign predict-offline` (unmasked GP posterior) — do not type by hand. Extra columns (limit_db, confidence, coord_source, source, and for the offline export kernel, n_train, prior_mean_db, mask_sd_db, snapshot_file, snapshot_sha256, git_sha, sklearn_version) are kept for the record.

| column | required | type | unit | allowed / range | meaning |
|---|---|---|---|---|---|
| `site_id` | yes | str |  |  |  |
| `period` | yes | enum |  | day / night |  |
| `pred_db` | no | float | dB(A) | 0 – 150 | Model level. API export: empty where the app masks it; offline: unmasked GP mean |
| `pred_sd_db` | no | float | dB | 0 – 50 | Predictive SD: GP latent SD plus the fitted white-noise (nugget) term — the app's 'uncertainty'. Coverage is scored with this |
| `pred_lo90_db` | no | float | dB(A) | 0 – 150 |  |
| `pred_hi90_db` | no | float | dB(A) | 0 – 150 |  |
| `lat` | no | float |  | -90 – 90 |  |
| `lon` | no | float |  | -180 – 180 |  |
| `retrieved_at` | yes | datetime |  | ISO 8601 with offset, e.g. 2027-01-09T07:30:00+05:30 | When the prediction was frozen; must be earlier than the first visit |
| `latent_sd_db` | no | float | dB | 0 – 50 | Offline export only: SD of the smooth GP surface, without the nugget |
| `masked` | no | enum |  | yes / no | Offline export only: yes where the app would mask (predictive SD > 4.5 dB) |
