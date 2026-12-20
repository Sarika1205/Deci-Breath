# Calibration table in the app — design note (for M6; not implemented)

Today a contributor types an offset by hand (RecordPage, clamped to ±20 dB), and almost everyone
leaves it at 0, so every phone reading is "uncalibrated" and the server caps its confidence.

**One definition of the offset (fixed in M5):** offset = meter − phone. The app adds it to every
frame (`toSpl` in `frontend/src/lib/acoustics.ts`), so the `laeq_db` it shows and submits is
already corrected. `measurement.calibration_offset_db` stores the offset only as a record of
what was applied. The pipeline (`ml/pipeline.py: load_points`) and the validation suite read
`laeq_db` as is and **never add the offset again** (before M5 they did, so a contributor's
offset was applied twice; NoiseCapture rows have offset 0, so `data/validation/results.json` was
not affected). `backend/tests/test_calibration_offset.py` guards this. After M5a we will have
`data/field/calibration_table.json` with measured per-model offsets and uncertainties. This note
proposes how they reach the app. Nothing here is built yet.

## 1. Backend

**Table `device_calibration`** (one row per phone model per table version)

| column | type | notes |
|---|---|---|
| id | serial PK | |
| table_version | text | from the JSON, e.g. `cal-20270215-1a2b3c4d` |
| model_key | text | normalised `make model` (casefolded), unique with table_version |
| make, model | text | display |
| model_codes | text[] | optional aliases (e.g. SM-A145F) to help matching |
| offset_db | float | SLM − phone (mean of session means) |
| ci95_lo_db, ci95_hi_db | float | t-interval over session means (df = sessions − 1) |
| single_reading_sd_db | float | shown to users as "±"; it is **1 SD** (about 68%), not a 95% interval |
| unit_to_unit | text | `measured` or `unknown (1 unit)`; when unknown, the ± excludes phone-to-phone spread |
| status | enum `ok` / `provisional` | |
| flags | text[] | e.g. non-linear, environment-dependent |
| per_environment | jsonb | offsets by environment, for later level-dependent correction |
| n_readings, n_sessions, n_devices | int | |
| is_current | bool | one current version at a time |

Loaded by a small idempotent loader (`decibreath field load-calibration <json>`, added to the CLI by
the lead) that refuses tables with a different `schema_version` and records the input hashes.

**Measurement row additions**

- `device_model_key` (nullable) and `calibration_version` (nullable): which table entry was used.
- `calibration_source` enum: `none` / `user` (typed by hand) / `table`.
- Keep `calibration_offset_db` as the offset already applied to `laeq_db` (metadata, never added
  again), so old rows stay valid.

**API**

- `GET /api/v1/calibration/models` → `[{model_key, make, model, offset_db, single_reading_sd_db,
  status, flags}]` plus `table_version`. Public, cacheable.
- `POST /api/v1/contributions` accepts optional `device_model_key`. The server — not the client —
  looks up the offset in the current table and records `calibration_source = "table"`, so an old
  client cannot send a stale offset under a new version. A user-typed offset still works and is
  recorded as `user`. Keep the invariant above: in the `table` case the client sends the raw
  (offset 0) level and the server stores `laeq_db` = raw + table offset, with the offset in
  `calibration_offset_db`; in every case the stored `laeq_db` is the corrected level and nothing
  downstream adds the offset.
- Server confidence: replace the flat cap for calibrated rows with a value derived from
  `single_reading_sd_db` (e.g. the same σ thresholds as the map's confidence labels); keep the
  existing cap for `none`/`user`.
- Pipeline: the per-cell noise term (α = 4 + 25/n_tracks dB²) could use the measured SD for
  table-calibrated readings instead of the generic value. Decide after seeing the real SDs.

## 2. RecordPage flow

1. First visit: "Which phone is this?" picker, searchable, populated from
   `/calibration/models`. Pre-select a best guess from `navigator.userAgentData` (Chromium
   only; model names in UA strings are unreliable, so never auto-apply without the user
   confirming). Options: a listed model, "Not listed", "Enter my own offset (I have a meter)".
2. Stored in `localStorage` like the current offset; changeable under the record button.
3. Result card:
   - calibrated (`ok`): "LAeq 68.4 dB **± 1.6 dB** (calibrated for Galaxy A14, table
     cal-20270215)" — the ± is `single_reading_sd_db` (1 SD), rounded to 0.5 dB; a tooltip says
     "about 2 in 3 readings fall within this"; if the model's `unit_to_unit` is unknown, add
     "your phone may differ more";
   - `provisional`: same, plus "provisional calibration (few test sessions)";
   - flagged non-linear: show the ± from the environment closest to the reading's level, and a
     short note "less accurate in very quiet places" if that is what the data shows;
   - not listed: "uncalibrated — typical error unknown; readings are still useful for
     comparing places", as now.
4. The offset input stays for people with their own meter.

## 3. Things to decide in M6

- Whether to apply per-environment (level-dependent) correction when the linearity check fails,
  or only widen the uncertainty. Start with widening; it is simpler and honest.
- Whether historical contributions get re-processed when a model's table entry appears
  (store raw + offset, so it is possible; default: do not rewrite history, apply at modelling
  time with the version recorded).
- iOS: every iPhone reports a generic UA, so the picker must be manual there.
- Browser dependence: if the study shows Chrome vs Samsung Internet differ for the same phone,
  key the table by (model, browser family).
