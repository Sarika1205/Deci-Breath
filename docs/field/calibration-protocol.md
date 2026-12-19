# Phone-microphone calibration study (M5a)

**Goal:** for each phone model people use with Maunam, measure how far the app's reading is
from a calibrated sound level meter (SLM), with an honest uncertainty, so the app can apply a
per-model offset and show "±x dB" instead of "uncalibrated".

**What you produce:** three filled sheets (`device_registry.csv`, `calibration_sessions.csv`,
`calibration_readings.csv`) → `python -m maunam.field.calibration` → `calibration_table.json`.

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
   - Do **not** submit the app recording to Maunam during the study (or, if you do, it will be
     a normal contribution; that is fine but unnecessary).
5. Change phone, repeat step 4. Keep the phone order different in each session.
6. **Calibration check after:** record `slm_check_after_db`.
   If `|after − before| > 0.5 dB` the session is excluded automatically. 0.5 dB is the usual
   acceptance tolerance in environmental-noise practice — verify against the standard or
   guidance you will cite (e.g. ISO 1996-2) and your meter's manual.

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

`python -m maunam.field.calibration --readings … --sessions … --devices … --out data/field/calibration_table.json`

For each phone model (make + model; several units of the same model are pooled):

| output | meaning |
|---|---|
| `offset_db` | mean of SLM − phone over all usable readings |
| `sd_db` | standard deviation of the differences = scatter of one 30 s reading after correction |
| `ci95_db`, `ci95_basis` | 95% confidence interval of the offset. Primary: **cluster bootstrap over sessions** (≥ 3 sessions); else t over session means (2 sessions); else t over readings (marked optimistic). All three are also given separately. |
| `single_reading_sd_db` | √(sd² + SE²): expected error of one corrected reading, including the uncertainty of the offset itself. This is what the app should show as "±". |
| `unit_to_unit_sd_db` | SD of per-device mean offsets when ≥ 2 units of the model were measured |
| `per_environment` | offset, SD, n, mean SLM level per environment |
| `linearity` | regression SLM = a + b·phone with 95% CI on the slope b; `single_offset_adequate` is true when the CI contains 1. Needs ≥ 2 environments and ≥ 10 dB of level range. |
| `status` | `ok`, or `provisional` with reasons: fewer than 18 usable readings, fewer than 3 sessions, or an environment missing |
| `flags` | offset differs by > 2 dB between environments; slope CI excludes 1; \|offset\| > 20 dB (beyond what the app accepts) |

Also written: the SHA-256 of each input file, the parameters, every session's drift and
exclusion reason, counts of excluded readings by reason, and a `table_version`
(`cal-YYYYMMDD-<hash of inputs>`).

Why sessions are the bootstrap unit: readings within one session share the same place, sound
field, phone position and meter check, so they are not independent. Resampling whole sessions
keeps that dependence and gives an honest interval; a t-interval over readings would be too
narrow.

Caveat on the slope: the phone reading also has noise, which pulls a least-squares slope
slightly towards 0 (regression dilution). With a ~35 dB level range and ~1–2 dB scatter the
effect is small, but a slope only just outside its CI should be read with that in mind.

## 9. Sample size reasoning

Model a reading's difference as `d = offset + u_session + e`, with between-session spread σ_b
and within-session spread σ_w. With *k* sessions and *m* readings per session per phone,

```
SE(offset) ≈ √( σ_b² / k + σ_w² / (k·m) )
```

We want the 95% CI half-width to be about 1 dB or better, i.e. SE ≲ 0.5 dB. The spreads are
unknown until you measure; as an **illustration only** (not data): if σ_b = σ_w = 1 dB, then
k = 6, m = 6 gives SE ≈ √(1/6 + 1/36) ≈ 0.44 dB. Note that adding readings within a session
(larger *m*) barely helps once σ_b dominates — **more sessions help more than more readings**.
That is why the design is 6 sessions × 6 readings, and why the script refuses to call a model
`ok` with fewer than 3 sessions or 18 readings. After the first two sessions, run the script:
if the session-to-session spread is larger than expected, add sessions rather than repeats.

## 10. Outputs and what happens next

- Commit the filled sheets under `data/field/` and the generated
  `data/field/calibration_table.json`.
- The app integration is designed in `docs/field/calibration-in-app.md` (M6).
- Report per model: offset ± CI, single-reading SD, status, flags. Report exclusions honestly.
