# Phone-microphone calibration study (M5a)

**Goal:** for each phone model people use with Deci-Breath, measure how far the app's reading is
from a calibrated sound level meter (SLM), with an honest uncertainty, so the app can apply a
per-model offset and show "±x dB" instead of "uncalibrated".

**What you produce:** three filled sheets (`device_registry.csv`, `calibration_sessions.csv`,
`calibration_readings.csv`) → `python -m decibreath.field.calibration` → `calibration_table.json`.

Nothing in this repository contains real offsets. Until you collect them, the app stays
"uncalibrated".

---

## 1. What the app actually measures (so you know what you are calibrating)

From `frontend/src/pages/RecordPage.tsx` and `frontend/src/lib/acoustics.ts`:

- The browser microphone is opened with echo cancellation, noise suppression and automatic gain
  control **requested off**. Browsers and phones do not always honour this, which is one reason
  offsets differ by model *and* by browser. Record the browser and its version.
- Every 125 ms the app takes a 4096-point FFT, applies the IEC 61672-1 A-weighting curve, and
  turns full-scale (dBFS) into dB by adding **100 dB** (`DEFAULT_FULL_SCALE_SPL`) plus the user's
  offset field.
- A recording lasts **30 s**. The result is the energetic mean (LAeq) of the frames, Lmax is the
  loudest *frame* (not an IEC Fast-weighted LAFmax), and a clipping flag is set if the waveform
  hits full scale.
- The offset field is limited to −20…+20 dB (the API rejects anything outside
  `calibration_offset_db ∈ [−20, 20]`).

So the quantity we calibrate is **app LAeq over 30 s with offset 0**, against **SLM LAeq over
the same 30 s**. The offset the app needs is

```
offset_db = SLM LAeq − phone LAeq
```

Lmax is recorded but is only indicative, because the app's Lmax is not time-weighted like the
SLM's LAFmax.

## 2. Equipment

| item | requirement | why |
|---|---|---|
| Sound level meter | **Class 1 or Class 2 per IEC 61672-1**, A-weighting, integrating LAeq, with a calibration certificate from an accredited lab (in India, a NABL-accredited lab) that is in date | The reference. "Class 2" printed on a cheap meter is not enough; you need the certificate. |
| Acoustic calibrator | Per **IEC 60942**, matching the SLM microphone diameter (usually ½"), nominal 94 dB or 114 dB at 1 kHz | Checks the meter before and after each session |
| Tripod for the SLM | Height adjustable to 1.2–1.5 m | Repeatable geometry |
| Phone holder | Clamp or second tripod/stand, so the phone does not touch your hand or the SLM | Hands and cases change the sound field and add handling noise |
| Foam windscreen | On the SLM in every session (keep it the same in all sessions) | Wind noise outdoors; consistency indoors |
| Ruler / tape | Measure phone-mic to SLM-mic distance | Recorded on every reading |
| Clock | Phone clocks set to network time; note the SLM clock offset if it logs | Readings must cover the same 30 s |
| Handheld anemometer (optional but recommended) | Outdoor sessions | Wind > 5 m/s invalidates the session |
| Printed sheets, pen | `docs/field/paper-sheet.md` | Paper first, CSV after |

Borrow if you can: a university physics / environmental-engineering / mechanical-engineering
department, or a rental from an instrument supplier. Check the calibration certificate date
before you rely on it.

## 3. Phones

- **At least 5 phone models**, ideally the ones most common among likely contributors, both
  Android and iOS, a spread of price points.
- **Two units of the same model** for at least 2 models, if you can — that gives the
  unit-to-unit spread, which the per-model table otherwise hides.
- Register each physical phone in `device_registry.csv`: make, model, model code (Settings →
  About phone), OS version, browser and version, app URL and date used, whether a case is on.
  Do not record owner names or phone numbers.
- Use the same browser you expect contributors to use (Chrome on Android, Safari on iOS).
- Phone setup during the study: **offset field = 0**, airplane mode on (Wi-Fi only if the app
  needs it), notifications and vibration off, case as people normally use it (record it), screen
  facing up.

## 4. Environments

Three environments, each visited in **at least two separate sessions** (different days or
different places) — six sessions in total.

| environment code | target SLM level | examples |
|---|---|---|
| `quiet_indoor` | about 35–45 dB(A) | closed room at night, fan/AC off, no TV |
| `moderate` | about 55–65 dB(A) | office, quiet lane, residential street with occasional traffic |
| `loud_roadside` | 70 dB(A) or more | footpath of an arterial road |

The spread of levels (about 35 dB) is what lets the analysis check whether one constant offset
works at all levels (linearity, §8). Phones often read too high in very quiet rooms because of
their own microphone/circuit noise; the per-environment offsets will show whether that happens.

## 5. Geometry

- SLM on its tripod with microphone at **1.2–1.5 m**, pointed as its manual says for the
  measurement type (note the direction and keep it the same throughout).
- Phone in its holder at the **same height**, its microphone (usually the bottom edge; check the
  model) **10–20 cm** from the SLM microphone, **facing the same way** as the SLM microphone.
- Both at least 1 m from walls and large objects where possible, and away from your body.
- Do not touch, speak near, or move either device during a reading.
- Record `separation_cm` and `orientation` (`same` / `different`) for every reading. Readings
  with separation > 30 cm or a different orientation are excluded automatically.

## 6. Procedure for one session

1. Write the session header on paper: session ID, start time, environment, place, SLM model,
   class, serial, calibrator model and level, temperature, wind (outdoor), rain, operator.
2. **Calibration check before:** fit the calibrator, read the SLM, adjust the SLM to the
   calibrator level if needed, then record the reading as `slm_check_before_db` (it should equal
   `calibrator_level_db` within 0.5 dB).
3. SLM settings: frequency weighting **A**; integrating **LAeq** mode; time weighting **Fast**
   (affects only LAFmax, not LAeq); a measurement range that covers the environment without
   over- or under-range indication; if the meter can run a timed measurement, set it to 30 s.
4. For each phone, do **6 readings** (`rep` 1–6):
   - two people count "3-2-1-go" and press **Start** in the app and **Start/Reset** on the SLM at
     the same moment;
   - wait the 30 s; the app stops itself; stop the SLM at the same moment (or let a 30 s timed
     measurement end);
   - write: rep, start time, app LAeq, app Lmax, clip warning yes/no, SLM LAeq, SLM LAFmax,
     separation, orientation, valid yes/no, and a note if something odd happened (a horn right
     next to one device, someone walked between, a call came in → `valid = no`).
   - Do **not** submit the app recording to Deci-Breath during the study (or, if you do, it will be
     a normal contribution; that is fine but unnecessary).
5. Change phone, repeat step 4. Keep the phone order different in each session.
6. **Calibration check after:** record `slm_check_after_db`.
   If `|after − before| > 0.5 dB` the session is excluded automatically. **0.5 dB is this
   project's choice**, not a value quoted from a standard. Before you cite any standard for it,
   check the tolerance against that standard's text and your meter's manual (verify against
   source).

Time per session with 5 phones: about 5 min setup + 5 × 6 × ~1 min + 5 min checks ≈ **45 min**.
Whole study: 6 sessions ≈ **4.5 h of measuring**, plus travel.

### Conditions that invalidate a session (applied automatically)

- SLM drift > 0.5 dB, or SLM not adjusted to the calibrator at the start;
- outdoor (`moderate` outdoors, `loud_roadside`) with any rain, wind > 5 m/s, or no windscreen.

### Readings excluded automatically

- `valid = no`, phone clipped, separation > 30 cm, orientation different.

If you accidentally left a non-zero offset in the app, record it in `app_offset_db`; the
analysis subtracts it (the app adds it linearly), and prints a warning.

## 7. Safety and people nearby

- Roadside: stand on the footpath side away from traffic, wear a reflective vest, never set up
  on the carriageway or a median, work in pairs.
- Do not record conversations; the app does not store audio, but avoid pointing phones at
  people. If someone asks, explain what you are doing; if they object, move.
- No photos of identifiable faces or number plates.
- Indoor sessions in someone's home: get the occupant's agreement first; record only a generic
  place description, not the address.

## 8. Analysis (what the script computes)

`python -m decibreath.field.calibration --readings … --sessions … --devices … --out data/field/calibration_table.json`

For each phone model (make + model; several units of the same model are pooled):

| output | meaning |
|---|---|
| `offset_db` | mean of the **session means** of SLM − phone (sessions are the independent units); `offset_pooled_readings_db` is the plain mean over readings, for reference |
| `sd_db` | standard deviation of the differences over readings = scatter of one 30 s reading after correction |
| `se_db` | standard error of `offset_db` = SD of the k session means ÷ √k |
| `ci95_db`, `ci95_basis` | **Primary** 95% interval: Student t over the session means, `offset_db ± t(0.975, k − 1) × se_db`. Needs ≥ 2 usable sessions; with 1 session it is empty ("not estimable"). |
| `ci95_bootstrap_sessions_db` | **Secondary**, labelled as such: percentile cluster bootstrap over sessions (≥ 3 sessions). With 3–6 sessions it is too narrow — in the seeded simulation in `test_t_over_session_means_covers_and_bootstrap_undercovers` (4 sessions) it covers the true offset about 80% of the time against about 95% for the t-interval. Do not quote it as the CI. |
| `ci95_t_readings_db` | t over individual readings; treats correlated readings as independent, so it is optimistic. For reference only. |
| `single_reading_sd_db` | expected error of one corrected 30 s reading from a phone of this model: √(within-device SD² + unit-to-unit SD² + SE²) when ≥ 2 units were measured; √(sd² + SE²) when only 1 unit was, and then `single_reading_sd_basis` says the unit-to-unit spread is **unknown and not included**. The "±" the app shows is this number and means **1 SD (about 68% of readings within it if errors are roughly Gaussian), not a 95% interval**. |
| `unit_to_unit_sd_db`, `unit_to_unit` | SD of per-device mean offsets when ≥ 2 units of the model were measured; otherwise empty and `unit_to_unit = "unknown (1 unit)"` |
| `per_environment` | offset, SD, n, mean SLM level per environment |
| `linearity` | regression of **session-mean** SLM level on **session-mean** phone level (one point per session), 95% CI on the slope with t at df = n_sessions − 2; `single_offset_adequate` is true when the CI contains 1. Needs ≥ 4 sessions in ≥ 2 environments and ≥ 10 dB of range between session means. |
| `status` | `ok`, or `provisional` with reasons: fewer than 18 usable readings, fewer than 3 sessions, or an environment missing |
| `flags` | offset differs by > 2 dB between environments; slope CI excludes 1; \|offset\| > 20 dB (beyond what the app accepts) |

Also written: the SHA-256 of each input file, the parameters, every session's drift and
exclusion reason, counts of excluded readings by reason, and a `table_version`
(`cal-YYYYMMDD-<hash of inputs>`).

Why sessions are the unit: readings within one session share the same place, sound field,
phone position and meter check, so they are not independent. The offset's interval and the
linearity check therefore use one number per session. A t-interval with k − 1 degrees of freedom
over the k session means has close to nominal 95% coverage even with 3–6 sessions (about 0.96
in the seeded simulation in `backend/tests/test_field.py`); a t-interval over readings, and the
percentile bootstrap over so few sessions, are both too narrow. The same applies to the slope:
in the seeded simulation of a perfectly linear phone, ordinary least squares over the clustered
readings flagged non-linearity in about 35% of runs, the session-mean regression in about 5%.
These simulation figures describe the method on synthetic data, not any phone.

Caveat on the slope: the phone session mean also has noise, which pulls a least-squares slope
slightly towards 0 (regression dilution). With a ~35 dB level range and ~1–2 dB scatter the
effect is small, but a slope only just outside its CI should be read with that in mind.

## 9. Sample size reasoning

Model a reading's difference as `d = offset + u_session + e`, with between-session spread σ_b
and within-session spread σ_w. With *k* sessions and *m* readings per session per phone,

```
SE(offset) ≈ √( σ_b² / k + σ_w² / (k·m) )
```

The 95% half-width is t(0.975, k − 1) × SE: the t quantile is 4.30 for k = 3 sessions, 2.78
for k = 5 and 2.57 for k = 6, so few sessions cost twice — a larger SE *and* a larger multiplier.
The spreads are unknown until you measure; as an **illustration only** (not data): if
σ_b = σ_w = 1 dB, then k = 6, m = 6 gives SE ≈ √(1/6 + 1/36) ≈ 0.44 dB and a half-width of about
2.57 × 0.44 ≈ 1.1 dB; with k = 3 the same spreads give about 4.30 × 0.62 ≈ 2.7 dB. Note that adding readings within a session
(larger *m*) barely helps once σ_b dominates — **more sessions help more than more readings**.
That is why the design is 6 sessions × 6 readings, and why the script refuses to call a model
`ok` with fewer than 3 sessions or 18 readings. After the first two sessions, run the script:
if the session-to-session spread is larger than expected, add sessions rather than repeats.

## 10. Outputs and what happens next

- Commit the filled sheets under `data/field/` and the generated
  `data/field/calibration_table.json`.
- The app integration is designed in `docs/field/calibration-in-app.md` (M6).
- Report per model: offset with its t-interval (state k and df), single-reading SD (state that
  ± is 1 SD and whether unit-to-unit spread was measured), status, flags. Report exclusions
  honestly.
