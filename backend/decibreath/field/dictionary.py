"""Render docs/field/data-dictionary.md and data/field/templates/*.csv from the column specs.

    python -m decibreath.field.dictionary --check   # exit 1 if the committed files are stale
    python -m decibreath.field.dictionary --write   # regenerate them

Run from backend/ (paths are relative to the repository root, found from this file).
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from decibreath.field import calibration, campaign
from decibreath.field._schema import Col, dictionary_markdown, template_header

REPO = Path(__file__).resolve().parents[3]
DOC = REPO / "docs" / "field" / "data-dictionary.md"
TEMPLATES = REPO / "data" / "field" / "templates"

# (file name, intro, spec, has a blank template)
SHEETS: tuple[tuple[str, str, Sequence[Col], bool], ...] = (
    (
        "device_registry.csv",
        "One row per physical phone in the calibration study.",
        calibration.DEVICE_COLUMNS,
        True,
    ),
    (
        "calibration_sessions.csv",
        "One row per calibration session (one environment, one place, one before/after SLM check).",
        calibration.SESSION_COLUMNS,
        True,
    ),
    (
        "calibration_readings.csv",
        "One row per 30 s app recording with the SLM LAeq over the same window. Key: "
        "session_id + device_id + rep.",
        calibration.READING_COLUMNS,
        True,
    ),
    (
        "field_sites.csv",
        "One row per campaign site as actually established (where the SLM stood). Rows for "
        "sites near CPCB monitors are filled in on a scouting visit *before* predictions are "
        "frozen, so the predictions use the monitor's true position.",
        campaign.FIELD_SITE_COLUMNS,
        True,
    ),
    (
        "field_visits.csv",
        "One row per SLM measurement visit (≥ 15 min, entirely in one legal period).",
        campaign.VISIT_COLUMNS,
        True,
    ),
    (
        "predictions.csv / predictions_offline.csv",
        "Written by `campaign predict` (the app's masked values) and `campaign predict-offline` "
        "(unmasked GP posterior) — do not type by hand. Extra columns (limit_db, confidence, "
        "coord_source, source, and for the offline export kernel, n_train, prior_mean_db, "
        "mask_sd_db, snapshot_file, snapshot_sha256, git_sha, sklearn_version) are kept for the "
        "record.",
        campaign.PREDICTION_COLUMNS,
        False,
    ),
)

HEADER = """# Field data dictionary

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
"""


def render_doc() -> str:
    parts = [HEADER]
    for name, intro, spec, _ in SHEETS:
        title = " / ".join(f"`{n.strip()}`" for n in name.split("/"))
        parts.append(f"## {title}\n\n{intro}\n\n{dictionary_markdown(spec)}\n")
    return "\n".join(parts)


def render_templates() -> dict[str, str]:
    return {name: template_header(spec) + "\n" for name, _, spec, tpl in SHEETS if tpl}


def _norm(text: str) -> str:
    return text.replace("\r\n", "\n")


def stale() -> list[str]:
    out = []
    if not DOC.exists() or _norm(DOC.read_text(encoding="utf-8")) != render_doc():
        out.append(str(DOC.relative_to(REPO)))
    for name, text in render_templates().items():
        path = TEMPLATES / name
        if not path.exists() or _norm(path.read_text(encoding="utf-8")) != text:
            out.append(str(path.relative_to(REPO)))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m decibreath.field.dictionary", description=__doc__)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true")
    g.add_argument("--write", action="store_true")
    a = ap.parse_args(argv)
    if a.check:
        bad = stale()
        for p in bad:
            print(f"stale: {p}", file=sys.stderr)
        return 1 if bad else 0
    DOC.write_text(render_doc(), encoding="utf-8", newline="\n")
    TEMPLATES.mkdir(parents=True, exist_ok=True)
    for name, text in render_templates().items():
        (TEMPLATES / name).write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {DOC.relative_to(REPO)} and {len(render_templates())} templates")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
