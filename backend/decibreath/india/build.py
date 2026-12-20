"""Build or check the committed India noise artifacts.

    python -m decibreath.india.build --zip PATH --out ../data/india [--last-modified ...]
    python -m decibreath.india.build --check --out ../data/india [--zip PATH]

Output is byte-for-byte deterministic for the same input file and arguments.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from decibreath.india import registry
from decibreath.ingest import noisecapture
from decibreath.legal import DAY_START_HOUR, NIGHT_START_HOUR

SOURCE_URL = noisecapture.EXPORT_URL
LICENCE = "ODbL-1.0"
ATTRIBUTION = (
    "Contains NoiseCapture data © Université Gustave Eiffel / CNRS (noise-planet.org), ODbL 1.0"
)
CITATION = (
    'Picaut et al., "An open-science crowdsourcing approach for producing community noise '
    'maps using smartphones", Building and Environment 148 (2019) 20–33'
)


def dumps(obj: Any) -> bytes:
    """Canonical compact JSON: sorted keys, UTF-8, one line and no line break at all, so
    Git's end-of-line conversion can never change the bytes that SOURCE.json hashes."""
    return json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def params(rules: dict[str, Any]) -> dict[str, Any]:
    return {
        "rules": rules,
        "cleaning": {
            "max_gps_accuracy_m": noisecapture.MAX_GPS_ACCURACY_M,
            "max_speed_ms": noisecapture.MAX_SPEED_MS,
            "level_range_db": [noisecapture.MIN_DB, noisecapture.MAX_DB],
            "min_track_samples": noisecapture.MIN_TRACK_SAMPLES,
        },
        "time_zone": registry.TZ,
        "day_hours": [DAY_START_HOUR, NIGHT_START_HOUR],
        "cell_level": "energetic Leq of per-track Leqs, per legal period",
        "publishable_rule": (
            "publish unless the cell is built only from Deci-Breath contributors and has fewer than "
            f"{registry.MIN_PRIVATE_CONTRIBUTORS}"
        ),
        "utm_zone": "per place, from the median longitude of its cleaned points",
    }


def write_artifacts(
    zip_path: Path,
    out: Path,
    *,
    last_modified: str,
    retrieved_at: str,
    code_sha: str,
    only: set[str] | None = None,
    rules: dict[str, Any] | None = None,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    rules = rules or registry.load_rules()
    reg = registry.build_registry(zip_path, rules=rules, overrides=overrides, only=only)
    cells_dir = out / "cells"
    cells_dir.mkdir(parents=True, exist_ok=True)
    keep = {f"{pid}.json" for pid in reg.cells}
    for stale in cells_dir.glob("*.json"):
        if stale.name not in keep:
            stale.unlink()
    artifacts: dict[str, str] = {}
    for pid in sorted(reg.cells):
        data = dumps(reg.cells[pid])
        (cells_dir / f"{pid}.json").write_bytes(data)
        artifacts[f"cells/{pid}.json"] = hashlib.sha256(data).hexdigest()
    zip_sha = sha256_file(zip_path)
    snapshot = {"sha256": zip_sha, "last_modified": last_modified, "retrieved_at": retrieved_at}
    places_doc = {"snapshot": snapshot, "places": reg.places}
    data = dumps(places_doc)
    (out / "places.json").write_bytes(data)
    artifacts["places.json"] = hashlib.sha256(data).hexdigest()
    tiers = Counter(str(p["tier"]) for p in reg.places)
    source = {
        "url": SOURCE_URL,
        "bytes": zip_path.stat().st_size,
        "sha256": zip_sha,
        "last_modified": last_modified,
        "retrieved_at": retrieved_at,
        "licence": LICENCE,
        "attribution": ATTRIBUTION,
        "citation": CITATION,
        "code_sha": code_sha,
        "params": params(rules),
        "summary": {
            "raw_points": reg.raw_points,
            "kept_points": sum(p["stats"]["points"] for p in reg.places),
            "dropped": reg.dropped,
            "places": len(reg.places),
            "tiers": dict(sorted(tiers.items())),
            "excluded_no_clean_data": reg.excluded,
        },
        "artifacts": dict(sorted(artifacts.items())),
    }
    (out / "SOURCE.json").write_bytes(
        (json.dumps(source, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    )
    return source


def check(out: Path, zip_path: Path | None = None) -> list[str]:
    """Problems found, or an empty list. Verifies hashes, parsing and cross-references."""
    problems: list[str] = []
    try:
        source = json.loads((out / "SOURCE.json").read_text("utf-8"))
    except (OSError, ValueError) as e:
        return [f"SOURCE.json unreadable: {e}"]
    listed: dict[str, str] = source.get("artifacts", {})
    for rel, digest in listed.items():
        path = out / rel
        if not path.is_file():
            problems.append(f"missing {rel}")
            continue
        if sha256_file(path) != digest:
            problems.append(f"sha256 mismatch {rel}")
        try:
            json.loads(path.read_text("utf-8"))
        except ValueError as e:
            problems.append(f"{rel} does not parse: {e}")
    on_disk = {f"cells/{p.name}" for p in (out / "cells").glob("*.json")}
    problems += [f"unlisted {rel}" for rel in sorted(on_disk - listed.keys())]
    if problems:
        return problems
    places = json.loads((out / "places.json").read_text("utf-8"))
    if places.get("snapshot", {}).get("sha256") != source.get("sha256"):
        problems.append("places.json snapshot sha256 differs from SOURCE.json")
    for p in places["places"]:
        rel = f"cells/{p['id']}.json"
        if rel not in listed:
            problems.append(f"place {p['id']} has no cells file")
            continue
        doc = json.loads((out / rel).read_text("utf-8"))
        if doc.get("place_id") != p["id"] or doc.get("columns") != list(registry.CELL_COLUMNS):
            problems.append(f"{rel} header does not match")
        if len(doc.get("rows", [])) != p["stats"]["publishable_cells"]:
            problems.append(f"{rel} row count differs from places.json")
    if len(on_disk) != len(places["places"]):
        problems.append("cells files and places differ in number")
    if zip_path is not None:
        if sha256_file(zip_path) != source.get("sha256"):
            problems.append("zip sha256 differs from SOURCE.json")
        if zip_path.stat().st_size != source.get("bytes"):
            problems.append("zip size differs from SOURCE.json")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m decibreath.india.build", description=__doc__)
    ap.add_argument("--zip", type=Path, help="NoiseCapture India.zip")
    ap.add_argument("--out", type=Path, required=True, help="artifact directory (data/india)")
    ap.add_argument("--check", action="store_true", help="verify artifacts instead of building")
    ap.add_argument("--last-modified", default="unknown", help="HTTP Last-Modified of the zip")
    ap.add_argument(
        "--retrieved-at", help="ISO time the zip was downloaded (default: file mtime, UTC)"
    )
    ap.add_argument(
        "--code-sha",
        default=os.environ.get("DECIBREATH_GIT_SHA") or os.environ.get("GITHUB_SHA") or "unknown",
    )
    ap.add_argument("--only", nargs="*", help="build only these place ids (for debugging)")
    args = ap.parse_args(argv)

    if args.check:
        problems = check(args.out, args.zip)
        for p in problems:
            print(f"FAIL {p}", file=sys.stderr)
        if not problems:
            print(f"ok: {args.out} matches SOURCE.json")
        return 1 if problems else 0
    if args.zip is None:
        ap.error("--zip is required to build")
    retrieved = args.retrieved_at or datetime.fromtimestamp(
        args.zip.stat().st_mtime, tz=UTC
    ).isoformat(timespec="seconds")
    source = write_artifacts(
        args.zip,
        args.out,
        last_modified=args.last_modified,
        retrieved_at=retrieved,
        code_sha=args.code_sha,
        only=set(args.only) if args.only else None,
    )
    print(json.dumps(source["summary"], indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
