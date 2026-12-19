"""Tiny, dependency-free CSV schema checks for the field data sheets.

Every problem is collected (not just the first) so a volunteer can fix a sheet in one pass.
The same column specs drive the CSV templates and the data dictionary in docs/field/.
"""

import hashlib
import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd

EXAMPLE_MARKER = "EXAMPLE"


class SchemaError(ValueError):
    """Raised with every problem found in an input sheet."""

    def __init__(self, problems: Sequence[str]) -> None:
        self.problems = list(problems)
        super().__init__("\n".join(self.problems))


@dataclass(frozen=True)
class Col:
    name: str
    kind: str  # "str" | "float" | "int" | "datetime" | "enum" | "yesno"
    required: bool = True
    lo: float | None = None
    hi: float | None = None
    allowed: tuple[str, ...] = ()
    unit: str = ""
    doc: str = ""


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _blank(v: object) -> bool:
    return v is None or (isinstance(v, float) and math.isnan(v)) or str(v).strip() == ""


def parse_dt(v: str) -> datetime:
    """ISO-8601 with an explicit UTC offset, e.g. 2027-01-09T07:30:00+05:30."""
    dt = datetime.fromisoformat(str(v).strip())
    if dt.tzinfo is None:
        raise ValueError("needs a UTC offset such as +05:30")
    return dt


def load(path: Path, spec: Sequence[Col], key: str | None = None) -> pd.DataFrame:
    """Read a sheet as strings, check it against `spec`, return typed columns.

    Raises SchemaError listing every problem. Rows whose any cell contains "EXAMPLE" are
    rejected: template example rows must be deleted before analysis.
    """
    label = path.name
    raw = pd.read_csv(path, dtype=str, keep_default_na=False, skip_blank_lines=True)
    raw.columns = [c.strip() for c in raw.columns]
    problems: list[str] = []
    missing = [c.name for c in spec if c.required and c.name not in raw.columns]
    if missing:
        raise SchemaError([f"{label}: missing required column(s): {', '.join(missing)}"])
    if raw.empty:
        raise SchemaError([f"{label}: no data rows"])

    out = pd.DataFrame(index=raw.index)
    for i, row in raw.iterrows():
        if any(EXAMPLE_MARKER in str(v) for v in row.to_numpy()):
            problems.append(f"{label} row {int(i) + 2}: template EXAMPLE row — delete it")

    for c in spec:
        if c.name not in raw.columns:
            out[c.name] = None
            continue
        vals: list[object] = []
        for i, v in raw[c.name].items():
            where = f"{label} row {int(i) + 2} column {c.name!r}"
            if _blank(v):
                if c.required:
                    problems.append(f"{where}: required value is empty")
                vals.append(None)
                continue
            s = str(v).strip()
            try:
                if c.kind in ("float", "int"):
                    num = float(s)
                    if not math.isfinite(num):
                        raise ValueError("not a finite number")
                    if c.kind == "int" and num != int(num):
                        raise ValueError("not a whole number")
                    if (c.lo is not None and num < c.lo) or (c.hi is not None and num > c.hi):
                        raise ValueError(f"{num:g} outside allowed range [{c.lo}, {c.hi}] {c.unit}")
                    vals.append(int(num) if c.kind == "int" else num)
                elif c.kind == "datetime":
                    vals.append(parse_dt(s))
                elif c.kind in ("enum", "yesno"):
                    allowed = c.allowed if c.kind == "enum" else ("yes", "no")
                    if s.lower() not in allowed:
                        raise ValueError(f"{s!r} not one of {', '.join(allowed)}")
                    vals.append(s.lower())
                else:
                    vals.append(s)
            except ValueError as exc:
                problems.append(f"{where}: {exc}")
                vals.append(None)
        out[c.name] = pd.Series(vals, index=raw.index, dtype=object)

    if key is not None and key in raw.columns:
        dup = raw[key][raw[key].duplicated() & (raw[key].str.strip() != "")]
        problems += [f"{label}: duplicate {key} {d!r}" for d in sorted(set(dup))]
    if problems:
        raise SchemaError(problems)
    for c in spec:
        if c.kind in ("float", "int"):
            out[c.name] = pd.to_numeric(out[c.name])
    return out


def template_header(spec: Sequence[Col]) -> str:
    return ",".join(c.name for c in spec)


def dictionary_markdown(spec: Sequence[Col]) -> str:
    lines = [
        "| column | required | type | unit | allowed / range | meaning |",
        "|---|---|---|---|---|---|",
    ]
    for c in spec:
        if c.kind == "enum":
            allowed = " / ".join(c.allowed)
        elif c.kind == "yesno":
            allowed = "yes / no"
        elif c.lo is not None or c.hi is not None:
            allowed = f"{c.lo if c.lo is not None else ''} – {c.hi if c.hi is not None else ''}"
        elif c.kind == "datetime":
            allowed = "ISO 8601 with offset, e.g. 2027-01-09T07:30:00+05:30"
        else:
            allowed = ""
        kind = {"yesno": "enum", "datetime": "datetime"}.get(c.kind, c.kind)
        req = "yes" if c.required else "no"
        lines.append(f"| `{c.name}` | {req} | {kind} | {c.unit} | {allowed} | {c.doc} |")
    return "\n".join(lines)
