# M5 field work — your checklist

Two studies, both done by you with a calibrated sound level meter (SLM). The code to analyse
them is ready; the data is not and must not be made up.

| | M5a phone calibration | M5b ground-truth campaign |
|---|---|---|
| Protocol | [calibration-protocol.md](calibration-protocol.md) | [field-campaign-protocol.md](field-campaign-protocol.md) |
| Measuring time | ~4.5 h (6 sessions × 45 min) + travel | ~140 pair-hours for 36 sites × 4 visits (minimum: ~60 h for 30 sites × 2 visits) |
| People | 2 (synchronised start) | 2 per outing (always at night) |
| Output | `calibration_table.json` | `field_results.json` |

Column definitions: [data-dictionary.md](data-dictionary.md). Printable sheet:
[paper-sheet.md](paper-sheet.md). How the calibration table gets into the app (M6):
[calibration-in-app.md](calibration-in-app.md).

## 1. Get the equipment (buy or borrow)

- [ ] **SLM, Class 1 or 2 per IEC 61672-1**, A-weighted LAeq integrating mode, ideally LAFmax,
      LA10/LA90 and data logging — **with an in-date calibration certificate** from an
      accredited lab (in India, NABL-accredited). Ask a university physics /
      environmental-engineering department, or rent from an instrument supplier.
- [ ] **Acoustic calibrator per IEC 60942** that fits the SLM's microphone (usually ½"), 94 or 114 dB.
- [ ] Foam windscreen for the SLM.
- [ ] Tripod for the SLM (1.2–1.5 m) and a clamp/stand for phones.
- [ ] Tape measure; handheld anemometer (recommended); torch, reflective vests, power bank.
- [ ] ≥ 5 phone models (Android + iOS; two units of the same model for 2 models if possible).
- [ ] A GPS app that shows accuracy in metres.
- [ ] Printed copies of `paper-sheet.md` and a short note explaining the study.

## 2. Decide

- [ ] **City.** The plan is generated for **Chennai** (it has OSM road and land-use snapshots;
      Bengaluru does not, so a Bengaluru plan would lose road bands and land-use zones).
      To switch: add the Bengaluru OSM snapshots first, then `--city bengaluru`.
- [ ] **Campaign size.** Full: 36 sites, 2 day + 2 night visits. Minimum: 30 sites, 1 + 1.
- [ ] **Night timing.** Whether a pre-dawn (04:30–05:45) visit is safe for you; otherwise
      document that night values are early-night only.
- [ ] **Timing.** Avoid monsoon months for outdoor work (rain invalidates visits); avoid
      festival weeks unless you want them (and then say so).

## 3. Do — M5a calibration (first; it also trains you on the meter)

1. Copy `data/field/templates/device_registry.csv`, `calibration_sessions.csv`,
   `calibration_readings.csv` to `data/field/`.
2. Run the 6 sessions (2 × quiet indoor, 2 × moderate, 2 × loud roadside) per the protocol.
3. Type the paper sheets into the CSVs the same day.
4. After the first two sessions, run the analysis to catch mistakes early:

   ```
   cd backend
   python -m decibreath.field.calibration --readings ../data/field/calibration_readings.csv \
       --sessions ../data/field/calibration_sessions.csv \
       --devices ../data/field/device_registry.csv \
       --out ../data/field/calibration_table.json
   ```

   It prints every problem in the sheets, or the per-model offsets with status.
5. When all sessions are in, run it again and commit the CSVs and `calibration_table.json`.

## 4. Do — M5b campaign

1. **Before any visit**, freeze the model's predictions and commit them — full steps in
   [field-campaign-protocol.md §1.3](field-campaign-protocol.md):
   1. Scout the five "near CPCB monitor" sites (CHE-01 … CHE-05), find each actual monitor and
      record its GPS position in `data/field/field_sites.csv` (copy the template first).
   2. Export what the app shows:

      ```
      cd backend
      python -m decibreath.field.campaign predict --sites ../data/field/site_plan.csv \
          --field-sites ../data/field/field_sites.csv --out ../data/field/predictions.csv
      ```

   3. Export the unmasked model: run the GitHub workflow "Field predictions (offline,
      unmasked)" and save the `field-predictions` artifact's CSV as
      `data/field/predictions_offline.csv` (or run `python -m decibreath.field.campaign
      predict-offline …` where scikit-learn is available).
   4. Commit both CSVs, and write the "how many sites are masked" line in the protocol from the
      export's summary.

   (The site plan `data/field/site_plan.csv` is already generated: Chennai, 36 sites, seed 1,
   plus reserves. Do not edit it; use a site's `…R` reserve if it is impossible.)
2. Open `site_plan.csv` in a spreadsheet or load the lat/lon into a map app; plan routes so each
   site gets day and night visits on different days.
3. Fill in `data/field/field_sites.csv` (started in step 1) and a copy of
   `templates/field_visits.csv` in `data/field/`. Photos go in `data/field/photos/` named `<site_id>-<n>.jpg` (no faces, no plates).
4. Run the evaluation any time to check the sheets; final run when the campaign is done:

   ```
   python -m decibreath.field.campaign evaluate --visits ../data/field/field_visits.csv \
       --predictions ../data/field/predictions.csv \
       --predictions-offline ../data/field/predictions_offline.csv \
       --plan ../data/field/site_plan.csv \
       --sites ../data/field/field_sites.csv --out ../data/field/field_results.json
   ```

5. Commit the sheets and `field_results.json`; the lead writes up the results.

## Files

```
data/field/
  templates/                     blank sheets (header only) — copy, don't edit
  site_plan.csv                  generated plan (committed)
  predictions.csv                frozen app output, masked (you generate, commit before visits)
  predictions_offline.csv        frozen unmasked GP output (CI artifact, commit before visits)
  device_registry.csv            ┐
  calibration_sessions.csv       ├ M5a, you fill in
  calibration_readings.csv       ┘
  field_sites.csv                ┐ M5b, you fill in
  field_visits.csv               ┘
  calibration_table.json         generated
  field_results.json             generated
```
