"""Phone-microphone calibration study → versioned per-model calibration table.

Input: three sheets filled in during the study (see docs/field/calibration-protocol.md):
device_registry.csv, calibration_sessions.csv, calibration_readings.csv. Each reading is one
app recording (30 s in the current app) with the sound level meter (SLM) integrating LAeq over
the same window, microphones co-located.

The offset is what the app should *add*:  offset = SLM LAeq − phone LAeq (app offset 0).

    python -m maunam.field.calibration \
        --readings data/field/calibration_readings.csv \
        --sessions data/field/calibration_sessions.csv \
        --devices data/field/device_registry.csv \
        --out data/field/calibration_table.json

Nothing here invents numbers: the table contains only what the sheets support, and models with
thin evidence are marked "provisional" with the reasons.
"""

import argparse
import hashlib
import json
import math
import re
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy import stats

from maunam.field._schema import Col, SchemaError, load, sha256_of

SCHEMA_VERSION = 1
ENVIRONMENTS = ("quiet_indoor", "moderate", "loud_roadside")
OUTDOOR = ("moderate", "loud_roadside")
APP_OFFSET_CLAMP_DB = 20.0  # contributions API accepts calibration_offset_db in [-20, 20]

DEVICE_COLUMNS = (
    Col("device_id", "str", doc="Your label for one physical phone, e.g. P01"),
    Col("make", "str", doc="Manufacturer as printed in Settings → About, e.g. Samsung"),
    Col("model", "str", doc="Marketing model name, e.g. Galaxy A14"),
    Col(
        "model_code", "str", required=False, doc="Model number from Settings → About, e.g. SM-A145F"
    ),
    Col("os", "enum", allowed=("android", "ios", "other")),
    Col("os_version", "str", doc="e.g. 14"),
    Col("browser", "str", doc="Browser and version used to run the app, e.g. Chrome 131"),
    Col("app_version", "str", doc="App URL and date used, e.g. web app URL + 2027-01-09"),
    Col("case_on", "yesno", doc="Phone case fitted during the study"),
    Col("notes", "str", required=False, doc="No personal data (no owner names or numbers)"),
)

SESSION_COLUMNS = (
    Col("session_id", "str", doc="e.g. S01; one environment, one place, one SLM check pair"),
    Col("start_local", "datetime", doc="Session start, local time with offset"),
    Col("environment", "enum", allowed=ENVIRONMENTS),
    Col("place", "str", doc="Short description, e.g. 'closed bedroom, fan off'"),
    Col("lat", "float", required=False, lo=-90, hi=90, unit="deg"),
    Col("lon", "float", required=False, lo=-180, hi=180, unit="deg"),
    Col("slm_model", "str", doc="Sound level meter make/model"),
    Col("slm_class", "enum", allowed=("1", "2"), doc="IEC 61672-1 class stated by maker"),
    Col("slm_serial", "str", required=False),
    Col("calibrator_model", "str", doc="Acoustic calibrator make/model (IEC 60942)"),
    Col("calibrator_level_db", "float", lo=90, hi=125, unit="dB", doc="Nominal, e.g. 94.0"),
    Col(
        "slm_check_before_db",
        "float",
        lo=80,
        hi=130,
        unit="dB",
        doc="SLM reading on calibrator before",
    ),
    Col(
        "slm_check_after_db",
        "float",
        lo=80,
        hi=130,
        unit="dB",
        doc="SLM reading on calibrator after",
    ),
    Col("windscreen", "yesno", doc="Foam windscreen on the SLM"),
    Col("temperature_c", "float", required=False, lo=-10, hi=55, unit="°C"),
    Col("wind_ms", "float", required=False, lo=0, hi=40, unit="m/s", doc="Outdoor only"),
    Col("rain", "enum", allowed=("none", "drizzle", "rain"), doc="Outdoor sessions: must be none"),
    Col("operator", "str", doc="Initials"),
    Col("notes", "str", required=False),
)

READING_COLUMNS = (
    Col("session_id", "str"),
    Col("device_id", "str"),
    Col("rep", "int", lo=1, hi=99, doc="Repeat number within session for this phone"),
    Col("start_local", "datetime", doc="When you pressed Start in the app and on the SLM"),
    Col("duration_s", "float", lo=10, hi=600, unit="s", doc="Same window on phone and SLM"),
    Col("phone_laeq_db", "float", lo=10, hi=140, unit="dB(A)", doc="App result LAeq"),
    Col("phone_lmax_db", "float", required=False, lo=10, hi=150, unit="dB(A)", doc="App Lmax"),
    Col("phone_clipped", "yesno", doc="App showed the clipping warning"),
    Col(
        "app_offset_db",
        "float",
        lo=-20,
        hi=20,
        unit="dB",
        doc="Offset field in the app; should be 0",
    ),
    Col("slm_laeq_db", "float", lo=10, hi=140, unit="dB(A)", doc="SLM LAeq over the same window"),
    Col("slm_lafmax_db", "float", required=False, lo=10, hi=150, unit="dB(A)", doc="SLM LAFmax"),
    Col("separation_cm", "float", lo=0, hi=100, unit="cm", doc="Phone mic to SLM mic"),
    Col("orientation", "enum", allowed=("same", "different"), doc="Phone mic facing as SLM mic"),
    Col("valid", "yesno", doc="no = something went wrong (touched, moved, call came in)"),
    Col("notes", "str", required=False, doc="e.g. horn right next to phone"),
)


@dataclass(frozen=True)
class Params:
    drift_tol_db: float = 0.5
    adjust_tol_db: float = 0.5
    max_wind_ms: float = 5.0
    max_separation_cm: float = 30.0
    min_readings: int = 18
    min_sessions: int = 3
    min_linearity_range_db: float = 10.0
    env_spread_flag_db: float = 2.0
    n_boot: int = 2000
    seed: int = 20270101


def model_key(make: str, model: str) -> str:
    return re.sub(r"\s+", " ", f"{make} {model}".strip()).casefold()


def _ci_t(x: np.ndarray) -> list[float] | None:
    if len(x) < 2:
        return None
    half = float(stats.t.ppf(0.975, len(x) - 1) * np.std(x, ddof=1) / math.sqrt(len(x)))
    m = float(np.mean(x))
    return [round(m - half, 2), round(m + half, 2)]


def _ci_boot_sessions(d: pd.DataFrame, rng: np.random.Generator, n_boot: int) -> list[float] | None:
    """Cluster bootstrap: resample whole sessions, pool their readings, take the mean."""
    groups = [g["diff"].to_numpy() for _, g in d.groupby("session_id")]
    k = len(groups)
    if k < 3:
        return None
    sums = np.array([g.sum() for g in groups])
    counts = np.array([len(g) for g in groups])
    idx = rng.integers(0, k, size=(n_boot, k))
    means = sums[idx].sum(axis=1) / counts[idx].sum(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return [round(float(lo), 2), round(float(hi), 2)]


def _linearity(d: pd.DataFrame, p: Params) -> dict[str, Any]:
    x, y = d["phone_raw_db"].to_numpy(), d["slm_laeq_db"].to_numpy()
    rng_db = float(x.max() - x.min()) if len(x) else 0.0
    out: dict[str, Any] = {"phone_range_db": round(rng_db, 1), "n": len(x)}
    if len(x) < 4 or d["environment"].nunique() < 2 or rng_db < p.min_linearity_range_db:
        out["assessed"] = False
        out["reason"] = (
            f"needs ≥ 2 environments and ≥ {p.min_linearity_range_db:g} dB of level range"
        )
        return out
    fit = stats.linregress(x, y)
    half = float(stats.t.ppf(0.975, len(x) - 2) * fit.stderr)
    out.update(
        assessed=True,
        slope=round(float(fit.slope), 3),
        slope_ci95=[round(float(fit.slope) - half, 3), round(float(fit.slope) + half, 3)],
        intercept_db=round(float(fit.intercept), 2),
        r2=round(float(fit.rvalue**2), 3),
        single_offset_adequate=bool(fit.slope - half <= 1.0 <= fit.slope + half),
    )
    return out


def load_inputs(
    readings: Path, sessions: Path, devices: Path
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    problems: list[str] = []
    frames: list[pd.DataFrame] = []
    for path, spec, key in (
        (devices, DEVICE_COLUMNS, "device_id"),
        (sessions, SESSION_COLUMNS, "session_id"),
        (readings, READING_COLUMNS, None),
    ):
        try:
            frames.append(load(path, spec, key))
        except SchemaError as exc:
            problems += exc.problems
    if problems:
        raise SchemaError(problems)
    dev, ses, rd = frames
    for col, ref, name in (("session_id", ses, "sessions"), ("device_id", dev, "devices")):
        unknown = sorted(set(rd[col]) - set(ref[col]))
        problems += [f"{readings.name}: {col} {u!r} not in {name} sheet" for u in unknown]
    dup = rd[rd.duplicated(["session_id", "device_id", "rep"], keep=False)]
    for (s, dv, r), _ in dup.groupby(["session_id", "device_id", "rep"]):
        problems.append(f"{readings.name}: duplicate reading session={s} device={dv} rep={r}")
    if problems:
        raise SchemaError(problems)
    return dev, ses, rd


def screen_sessions(ses: pd.DataFrame, p: Params) -> pd.DataFrame:
    """Add `excluded_reason` (None = usable) per session."""
    reasons: list[str | None] = []
    for r in ses.itertuples(index=False):
        drift = abs(r.slm_check_after_db - r.slm_check_before_db)
        why: list[str] = []
        if drift > p.drift_tol_db:
            why.append(f"SLM calibration drift {drift:.2f} dB > {p.drift_tol_db} dB")
        if abs(r.slm_check_before_db - r.calibrator_level_db) > p.adjust_tol_db:
            why.append("SLM not adjusted to the calibrator level before the session")
        if r.environment in OUTDOOR and r.rain != "none":
            why.append("rain during an outdoor session")
        windy = r.wind_ms is not None and not pd.isna(r.wind_ms) and r.wind_ms > p.max_wind_ms
        if r.environment in OUTDOOR and windy:
            why.append(f"wind {r.wind_ms:g} m/s > {p.max_wind_ms:g} m/s")
        if r.environment in OUTDOOR and r.windscreen != "yes":
            why.append("no windscreen outdoors")
        reasons.append("; ".join(why) or None)
    out = ses.copy()
    out["drift_db"] = (out["slm_check_after_db"] - out["slm_check_before_db"]).round(2)
    out["excluded_reason"] = reasons
    return out


def compute(
    readings: pd.DataFrame, sessions: pd.DataFrame, devices: pd.DataFrame, p: Params
) -> dict[str, Any]:
    rng = np.random.default_rng(p.seed)
    ses = screen_sessions(sessions, p)
    d = readings.merge(ses[["session_id", "environment", "excluded_reason"]], on="session_id")
    d = d.merge(devices[["device_id", "make", "model"]], on="device_id")
    d["model_key"] = [model_key(a, b) for a, b in zip(d["make"], d["model"], strict=True)]
    # The app adds its offset field to every frame, so subtracting it recovers the raw reading.
    d["phone_raw_db"] = d["phone_laeq_db"] - d["app_offset_db"]
    d["diff"] = d["slm_laeq_db"] - d["phone_raw_db"]

    warnings: list[str] = []
    n_nonzero = int((d["app_offset_db"] != 0).sum())
    if n_nonzero:
        warnings.append(
            f"{n_nonzero} reading(s) had a non-zero app offset; it was subtracted to recover "
            "the raw phone level. Keep the offset at 0 during the study."
        )

    why = pd.Series([None] * len(d), index=d.index, dtype=object)
    why = why.mask(d["excluded_reason"].notna(), "session excluded")
    why = why.mask(why.isna() & (d["valid"] == "no"), "marked invalid by operator")
    why = why.mask(why.isna() & (d["phone_clipped"] == "yes"), "phone clipped")
    why = why.mask(
        why.isna() & (d["separation_cm"] > p.max_separation_cm),
        f"phone > {p.max_separation_cm:g} cm from SLM",
    )
    why = why.mask(why.isna() & (d["orientation"] != "same"), "orientation differs from SLM")
    d["excluded"] = why
    excluded_counts = {str(k): int(v) for k, v in why.value_counts().items()}
    use = d[why.isna()]

    models: list[dict[str, Any]] = []
    for key, g in use.groupby("model_key"):
        diff = g["diff"].to_numpy()
        n, k = len(diff), g["session_id"].nunique()
        mean = float(diff.mean())
        sd = float(diff.std(ddof=1)) if n >= 2 else None
        sess_means = g.groupby("session_id")["diff"].mean().to_numpy()
        ci_boot = _ci_boot_sessions(g, rng, p.n_boot)
        ci_ts = _ci_t(sess_means)
        ci_tr = _ci_t(diff)
        ci: list[float] | None
        if ci_boot is not None:
            ci, basis = ci_boot, "bootstrap over sessions"
        elif ci_ts is not None:
            ci, basis = ci_ts, "t over session means"
        else:
            ci, basis = ci_tr, "t over readings (assumes independence; optimistic)"
        se = (ci[1] - ci[0]) / (2 * 1.96) if ci else None
        per_env = {
            env: {
                "n": len(e),
                "offset_db": round(float(e["diff"].mean()), 2),
                "sd_db": round(float(e["diff"].std(ddof=1)), 2) if len(e) >= 2 else None,
                "mean_slm_db": round(float(e["slm_laeq_db"].mean()), 1),
            }
            for env, e in g.groupby("environment")
        }
        env_means = [float(e["diff"].mean()) for _, e in g.groupby("environment")]
        dev_means = g.groupby("device_id")["diff"].mean()
        lin = _linearity(g, p)

        reasons: list[str] = []
        if n < p.min_readings:
            reasons.append(f"{n} readings < {p.min_readings}")
        if k < p.min_sessions:
            reasons.append(f"{k} sessions < {p.min_sessions}")
        missing_env = [e for e in ENVIRONMENTS if e not in per_env]
        if missing_env:
            reasons.append(f"no usable readings in: {', '.join(missing_env)}")
        flags: list[str] = []
        if len(env_means) >= 2 and max(env_means) - min(env_means) > p.env_spread_flag_db:
            flags.append(f"offset varies by > {p.env_spread_flag_db:g} dB between environments")
        if lin.get("assessed") and not lin["single_offset_adequate"]:
            flags.append("slope CI excludes 1: one constant offset does not fit all levels")
        if abs(mean) > APP_OFFSET_CLAMP_DB:
            flags.append(f"|offset| > {APP_OFFSET_CLAMP_DB:g} dB: beyond what the app accepts")

        models.append(
            {
                "model_key": key,
                "make": str(g["make"].iloc[0]),
                "model": str(g["model"].iloc[0]),
                "status": "provisional" if reasons else "ok",
                "provisional_reasons": reasons,
                "flags": flags,
                "n_readings": n,
                "n_sessions": k,
                "n_devices": int(g["device_id"].nunique()),
                "offset_db": round(mean, 2),
                "sd_db": None if sd is None else round(sd, 2),
                "ci95_db": ci,
                "ci95_basis": basis,
                "ci95_t_readings_db": ci_tr,
                "ci95_t_sessions_db": ci_ts,
                "ci95_bootstrap_sessions_db": ci_boot,
                # Error of one corrected 30-s reading: reading scatter plus offset uncertainty.
                "single_reading_sd_db": (
                    None if sd is None or se is None else round(math.hypot(sd, se), 2)
                ),
                "unit_to_unit_sd_db": (
                    round(float(dev_means.std(ddof=1)), 2) if len(dev_means) >= 2 else None
                ),
                "per_environment": per_env,
                "linearity": lin,
            }
        )
    models.sort(key=lambda m: m["model_key"])
    return {
        "sessions": [
            {
                "session_id": r.session_id,
                "environment": r.environment,
                "drift_db": float(r.drift_db),
                "excluded_reason": r.excluded_reason,
            }
            for r in ses.itertuples(index=False)
        ],
        "n_readings_total": len(d),
        "n_readings_used": len(use),
        "excluded_readings": excluded_counts,
        "warnings": warnings,
        "models": models,
    }


def build_table(
    readings: Path, sessions: Path, devices: Path, p: Params | None = None
) -> dict[str, Any]:
    p = p or Params()
    dev, ses, rd = load_inputs(readings, sessions, devices)
    result = compute(rd, ses, dev, p)
    inputs = {path.name: sha256_of(path) for path in (readings, sessions, devices)}
    digest = sha256_of_strings(sorted(inputs.values()))
    now = datetime.now(UTC)
    return {
        "schema_version": SCHEMA_VERSION,
        "table_version": f"cal-{now:%Y%m%d}-{digest[:8]}",
        "generated_at": now.isoformat(timespec="seconds"),
        "definition": "offset_db = SLM LAeq − phone LAeq (app offset 0); add it in the app",
        "inputs": inputs,
        "parameters": p.__dict__,
        **result,
    }


def sha256_of_strings(parts: list[str]) -> str:
    return hashlib.sha256("".join(parts).encode()).hexdigest()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m maunam.field.calibration", description=__doc__)
    ap.add_argument("--readings", type=Path, default=Path("data/field/calibration_readings.csv"))
    ap.add_argument("--sessions", type=Path, default=Path("data/field/calibration_sessions.csv"))
    ap.add_argument("--devices", type=Path, default=Path("data/field/device_registry.csv"))
    ap.add_argument("--out", type=Path, default=Path("data/field/calibration_table.json"))
    ap.add_argument("--min-readings", type=int, default=Params.min_readings)
    ap.add_argument("--drift-tol", type=float, default=Params.drift_tol_db)
    ap.add_argument("--seed", type=int, default=Params.seed)
    a = ap.parse_args(argv)
    p = Params(drift_tol_db=a.drift_tol, min_readings=a.min_readings, seed=a.seed)
    try:
        table = build_table(a.readings, a.sessions, a.devices, p)
    except SchemaError as exc:
        print("Input problems — nothing written:", file=sys.stderr)
        for line in exc.problems:
            print(f"  - {line}", file=sys.stderr)
        return 2
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(table, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {a.out} ({table['table_version']})")
    for w in table["warnings"]:
        print(f"warning: {w}")
    for s in table["sessions"]:
        if s["excluded_reason"]:
            print(f"session {s['session_id']} excluded: {s['excluded_reason']}")
    for m in table["models"]:
        print(
            f"{m['make']} {m['model']}: offset {m['offset_db']:+.2f} dB "
            f"CI95 {m['ci95_db']} sd {m['sd_db']} n={m['n_readings']} "
            f"sessions={m['n_sessions']} [{m['status']}] {'; '.join(m['flags'])}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
