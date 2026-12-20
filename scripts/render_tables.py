#!/usr/bin/env python3
"""Render the result tables in README.md and docs/case-study.md from the committed data.

Every generated region sits between a pair of markers:

    <!-- BEGIN:results:<name> -->...<!-- END:results:<name> -->

and is rebuilt from data/validation/results.json, data/snapshots/manifest.json and (for the
crowd-data years and the CPCB fallback) the snapshot files themselves. The `bias-*` blocks
(milestone M2) come from data/validation/selection_bias.json, written by
`python -m decibreath.analysis.selection_bias`; they read "pending" while that file is absent.
Nothing else in the documents is touched.

    python scripts/render_tables.py           # rewrite the generated regions
    python scripts/render_tables.py --check   # exit 1 with a diff if any region is stale,
                                              # or if a snapshot does not match its sha256

Fields that the current results.json does not contain yet (it predates the `headline`,
`provenance` and `flag_all` blocks) are rendered as "pending regeneration", never guessed.
Standard library only; Python 3.12+.
"""

from __future__ import annotations

import argparse
import csv
import difflib
import gzip
import hashlib
import json
import re
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TARGETS = ("README.md", "docs/case-study.md", "docs/selection-bias.md", "docs/evaluation.md")
RESULTS = Path("data/validation/results.json")
BIAS = Path("data/validation/selection_bias.json")
EVALUATION = Path("data/validation/evaluation.json")  # M3; optional until CI produces it
SNAPSHOTS = Path("data/snapshots")
CITIES = (("chennai", "Chennai"), ("bengaluru", "Bengaluru"))
PENDING = "*pending regeneration*"
LIMITS = {
    "industrial": (75.0, 70.0),
    "commercial": (65.0, 55.0),
    "residential": (55.0, 45.0),
    "silence": (50.0, 40.0),
}
MARKER = re.compile(
    r"(<!-- BEGIN:results:(?P<name>[a-z0-9-]+) -->)(?P<body>.*?)(<!-- END:results:(?P=name) -->)",
    re.DOTALL,
)
BEGIN = re.compile(r"<!-- BEGIN:results:([a-z0-9-]+) -->")


class RenderError(Exception):
    pass


# --- data access ------------------------------------------------------------------------------


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def manifest_hashes(manifest: dict[str, Any]) -> dict[str, str]:
    """File name → sha256, from every manifest section that records one (mirrors
    backend/decibreath/ml/validation.py:manifest_hashes)."""
    out: dict[str, str] = {}
    out.update(manifest.get("cpcb", {}).get("files", {}))
    out.update(manifest.get("osm", {}).get("files", {}))
    for key, val in manifest.get("noisecapture", {}).items():
        if isinstance(val, dict) and "sha256" in val:
            out[f"noisecapture_{key}.csv.gz"] = val["sha256"]
    nyc = manifest.get("nyc311", {})
    if "sha256" in nyc:
        out["nyc311_noise_sample.csv.gz"] = nyc["sha256"]
    return out


def verify_snapshots(root: Path, manifest: dict[str, Any], results: dict[str, Any]) -> list[str]:
    """Problems found; empty when every snapshot matches the manifest (and the manifest matches
    the hashes results.json says it was generated from, when it says so)."""
    snap = root / SNAPSHOTS
    expected = manifest_hashes(manifest)
    problems = []
    for name, digest in sorted(expected.items()):
        path = snap / name
        if not path.exists():
            problems.append(f"{name}: listed in manifest.json but missing")
        elif (actual := sha256_file(path)) != digest:
            problems.append(f"{name}: sha256 {actual} != manifest {digest}")
    for path in sorted(snap.iterdir()):
        if path.is_file() and path.name not in expected | {
            "manifest.json": "",
            "LICENSES.md": "",
        }:
            problems.append(f"{path.name}: not hashed in manifest.json")
    used = results.get("provenance", {}).get("snapshots")
    if isinstance(used, dict):
        for name, digest in sorted(used.items()):
            if expected.get(name) != digest:
                problems.append(
                    f"{name}: results.json was generated from sha256 {digest}, "
                    f"manifest has {expected.get(name)}"
                )
    return problems


def dig(d: Any, *path: str) -> Any:
    """d[path[0]][path[1]]…, or None if any step is missing."""
    for key in path:
        if not isinstance(d, dict) or key not in d:
            return None
        d = d[key]
    return d


@dataclass
class Context:
    root: Path
    results: dict[str, Any]
    manifest: dict[str, Any]
    evaluation: dict[str, Any] = field(default_factory=dict)
    _cache: dict[str, Any] = field(default_factory=dict)
    bias: dict[str, Any] | None = None

    @classmethod
    def load(cls, root: Path) -> Context:
        bias_path = root / BIAS
        ev_path = root / EVALUATION
        return cls(
            root=root,
            results=json.loads((root / RESULTS).read_text(encoding="utf-8")),
            manifest=json.loads((root / SNAPSHOTS / "manifest.json").read_text(encoding="utf-8")),
            bias=(
                json.loads(bias_path.read_text(encoding="utf-8")) if bias_path.exists() else None
            ),
            evaluation=(
                json.loads(ev_path.read_text(encoding="utf-8")) if ev_path.exists() else {}
            ),
        )

    def city(self, city_id: str, *path: str) -> Any:
        return dig(self.results, "cities", city_id, *path)

    def cpcb(self) -> tuple[dict[str, Any], str]:
        """CPCB counts from results.json, else computed from the snapshot CSVs (same rule)."""
        if "cpcb" not in self._cache:
            block = dig(self.results, "cpcb_stations", "cities")
            if isinstance(block, dict):
                self._cache["cpcb"] = (block, "results.json")
            else:
                self._cache["cpcb"] = (
                    cpcb_counts(self.root / SNAPSHOTS),
                    "snapshot CSVs",
                )
        return self._cache["cpcb"]

    def crowd_years(self, city_id: str) -> Counter[int]:
        key = f"years:{city_id}"
        if key not in self._cache:
            years: Counter[int] = Counter()
            path = self.root / SNAPSHOTS / f"noisecapture_{city_id}.csv.gz"
            with gzip.open(path, "rt", encoding="utf-8", newline="") as fh:
                for row in csv.DictReader(fh):
                    years[int(row["time"][:4])] += 1
            self._cache[key] = years
        return self._cache[key]


def cpcb_counts(snap: Path) -> dict[str, Any]:
    """Mirror of validation.cpcb_station_counts: n stations, n over (>), n at or over (>=)."""
    with (snap / "cpcb_stations.csv").open(encoding="utf-8", newline="") as fh:
        zone = {(r["city"], r["station"]): r["zone"] for r in csv.DictReader(fh)}
    counts: dict[str, Any] = {}
    with (snap / "cpcb_readings.csv").open(encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            if int(r["year"]) not in (2019, 2020):
                continue
            day, night = LIMITS[zone[(r["city"], r["station"])]]
            limit = day if r["period"] == "day" else night
            value = float(r["leq_db"])
            c = (
                counts.setdefault(r["city"], {})
                .setdefault(r["year"], {})
                .setdefault(r["period"], {"n_stations": 0, "n_over": 0, "n_at_or_over": 0})
            )
            c["n_stations"] += 1
            c["n_over"] += int(value > limit)
            c["n_at_or_over"] += int(value >= limit)
    return counts


# --- formatting -------------------------------------------------------------------------------


def f3(x: Any) -> str:
    return PENDING if x is None else f"{float(x):.3f}"


def n(x: Any) -> str:
    return PENDING if x is None else f"{int(x):,}"


def ratio(over: Any, total: Any, pct: bool = True) -> str:
    if over is None or total is None:
        return PENDING
    text = f"{int(over):,} of {int(total):,}"
    if pct and total:
        text += f" ({round(100 * int(over) / int(total))}%)"
    return text


def pct1(part: int, whole: int) -> str:
    return f"{100 * part / whole:.1f}%"


def table(header: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(lines)


def per_city(fn: Callable[[str], str]) -> list[str]:
    return [fn(cid) for cid, _ in CITIES]


def flag_all_f1(ctx: Context, cid: str, unseen: bool = False) -> tuple[str, bool]:
    """F1 of 'flag every cell'. Reported directly by newer results.json; for older ones it
    follows exactly from the base rate b (precision b, recall 1, F1 = 2b / (1 + b))."""
    key = "flag_all_on_unseen_cells" if unseen else "flag_all"
    direct = ctx.city(cid, "temporal_holdout", key, "f1")
    if direct is not None:
        return f3(direct), False
    if unseen:
        return PENDING, False
    b = ctx.city(cid, "temporal_holdout", "base_rate_exceeding")
    if b is None:
        return PENDING, False
    return f3(2 * b / (1 + b)), True


DERIVED_NOTE = (
    "† Derived from the base rate b (flagging every cell gives precision b, recall 1, "
    "F1 = 2b / (1 + b)); `decibreath validate` now reports it directly."
)


# --- blocks -----------------------------------------------------------------------------------

BLOCKS: dict[str, Callable[[Context], str]] = {}
INLINE: set[str] = set()


def block(name: str, inline: bool = False) -> Callable[[Callable[[Context], str]], Any]:
    def register(fn: Callable[[Context], str]) -> Callable[[Context], str]:
        BLOCKS[name] = fn
        if inline:
            INLINE.add(name)
        return fn

    return register


@block("cpcb-chennai-night-2020", inline=True)
def _cpcb_chennai(ctx: Context) -> str:
    c = dig(ctx.cpcb()[0], "Chennai", "2020", "night")
    if c is None:
        return PENDING
    return f"{c['n_over']} of Chennai's {c['n_stations']}"


@block("cpcb-night-2020")
def _cpcb_table(ctx: Context) -> str:
    counts, source = ctx.cpcb()
    rows = []
    order = sorted(counts, key=lambda c: (-int(dig(counts, c, "2020", "night", "n_over") or 0), c))
    for city in order:
        night = dig(counts, city, "2020", "night") or {}
        day = dig(counts, city, "2020", "day") or {}
        night19 = dig(counts, city, "2019", "night") or {}
        name = f"**{city}**" if city == "Chennai" else city
        rows.append(
            [
                name,
                ratio(night.get("n_over"), night.get("n_stations"), pct=False),
                ratio(night.get("n_at_or_over"), night.get("n_stations"), pct=False),
                ratio(day.get("n_over"), day.get("n_stations"), pct=False),
                ratio(night19.get("n_over"), night19.get("n_stations"), pct=False),
            ]
        )
    out = table(
        [
            "City",
            "Night 2020, over (>)",
            "Night 2020, at or over (≥)",
            "Day 2020, over (>)",
            "Night 2019, over (>)",
        ],
        rows,
    )
    return (
        f"{out}\n\nCounted from {source}. A station is over when its annual Leq is strictly "
        "greater than the limit for its published zone; the ≥ column shows readings that sit "
        "exactly on the limit."
    )


def _headline_rows(ctx: Context) -> list[list[str]]:
    def hl(cid: str, *path: str) -> Any:
        return ctx.city(cid, "headline", *path)

    def period(p: str) -> Callable[[str], str]:
        return lambda c: ratio(hl(c, p, "n_over_limit"), hl(c, p, "n_measured_cells"))

    return [
        [
            "150 m cells with measurements",
            *per_city(lambda c: n(hl(c, "n_cells_measured"))),
        ],
        ["Measured cells over the **day** limit", *per_city(period("day"))],
        ["Measured cells over the **night** limit", *per_city(period("night"))],
        [
            "Cells whose night level is imputed, not measured",
            *per_city(lambda c: n(hl(c, "night", "n_imputed_cells"))),
        ],
        [
            "HDBSCAN clusters (all) · silhouette",
            *per_city(
                lambda c: (
                    f"{n(ctx.city(c, 'internal', 'n_clusters'))} · "
                    f"{f3(ctx.city(c, 'internal', 'silhouette'))}"
                )
            ),
        ],
        [
            "Hotspots (clusters ≥ 3 dB over the limit)",
            *per_city(lambda c: n(hl(c, "n_hotspots"))),
        ],
    ]


@block("readme-headline")
def _readme_headline(ctx: Context) -> str:
    counts, _ = ctx.cpcb()
    names = dict(CITIES)

    def cpcb(cid: str) -> str:
        c = dig(counts, names[cid], "2020", "night") or {}
        return ratio(c.get("n_over"), c.get("n_stations"), pct=False)

    rows = _headline_rows(ctx)
    rows.insert(4, ["CPCB stations over the night limit (2020, Leq > limit)", *per_city(cpcb)])
    return table(["Along measured routes", "Chennai", "Bengaluru"], rows)


@block("readme-holdout")
def _readme_holdout(ctx: Context) -> str:
    def th(cid: str, *path: str) -> Any:
        return ctx.city(cid, "temporal_holdout", *path)

    derived = False

    def flag_all(cid: str) -> str:
        nonlocal derived
        value, was_derived = flag_all_f1(ctx, cid)
        derived |= was_derived
        return value + ("†" if was_derived else "")

    def unseen(cid: str) -> str:
        return " · ".join(
            [
                flag_all_f1(ctx, cid, unseen=True)[0],
                f3(th(cid, "clustering_on_unseen_cells", "f1")),
                f3(th(cid, "threshold_on_unseen_cells", "f1")),
            ]
        )

    rows = [
        [
            "Base rate: share of test cells ≥ 3 dB over",
            *per_city(lambda c: f3(th(c, "base_rate_exceeding"))),
        ],
        ["Flag every cell (trivial reference)", *per_city(flag_all)],
        ["HDBSCAN hotspots", *per_city(lambda c: f3(th(c, "clustering", "f1")))],
        ["Threshold baseline", *per_city(lambda c: f3(th(c, "threshold", "f1")))],
        [
            "Cells not measured in training: flag-all · hotspots · threshold",
            *per_city(unseen),
        ],
        [
            "Bootstrap ARI of cluster labels",
            *per_city(lambda c: f3(ctx.city(c, "stability", "ari_cluster_labels", "mean"))),
        ],
    ]
    out = table(["Temporal holdout F1", "Chennai", "Bengaluru"], rows)
    return out + (f"\n\n{DERIVED_NOTE}" if derived else "")


@block("nyc-summary", inline=True)
def _nyc_summary(ctx: Context) -> str:
    r = ctx.results.get("nyc311_case_replay") or {}
    if not r:
        return PENDING
    conf = per_city(lambda c: n(ctx.city(c, "crowd_vs_official", "n_confident")))
    return (
        f"NYC 311 replay: {n(r.get('complaints'))} complaints → {n(r.get('cases'))} cases "
        f"(exact-address grouping gives {n(r.get('naive_exact_address_cases'))}). "
        f"Crowd-vs-official calibration could not be estimated ({conf[0]} confident pairs in "
        f"Chennai, {conf[1]} in Bengaluru); see Limitations."
    )


@block("crowd-years", inline=True)
def _crowd_years(ctx: Context) -> str:
    parts = []
    span: list[int] = []
    for cid, name in CITIES:
        years = ctx.crowd_years(cid)
        total = sum(years.values())
        span += list(years)
        recent = sum(v for y, v in years.items() if 2021 <= y <= 2023)
        top_year, top = max(years.items(), key=lambda kv: (kv[1], -kv[0]))
        text = f"{name} {pct1(recent, total)} from 2021–23"
        if top_year not in (2021, 2022, 2023):
            text += f" but {pct1(top, total)} from {top_year} alone"
        parts.append(text)
    return f"crowd data spans {min(span)}–{max(span)} ({'; '.join(parts)}, by sample count)"


@block("crowd-picture")
def _crowd_picture(ctx: Context) -> str:
    nc = ctx.manifest.get("noisecapture", {})
    rows = [
        [
            "Samples kept after cleaning",
            *per_city(lambda c: f"{n(dig(nc, c, 'kept'))} (of {n(dig(nc, c, 'raw'))})"),
        ],
        ["Independent phone tracks", *per_city(lambda c: n(dig(nc, c, "tracks")))],
        *_headline_rows(ctx),
    ]
    return table(["Along measured routes", "Chennai", "Bengaluru"], rows)


@block("night-note", inline=True)
def _night_note(ctx: Context) -> str:
    night = ctx.city("chennai", "headline", "night")
    if not isinstance(night, dict):
        return f"only {PENDING} Chennai cells have a measured night level"
    return (
        f"only {n(night.get('n_measured_cells'))} Chennai cells have a measured night level "
        f"and {n(night.get('n_imputed_cells'))} have an imputed one"
    )


@block("top-hotspot")
def _top_hotspot(ctx: Context) -> str:
    lines = []
    for cid, name in CITIES:
        top = ctx.city(cid, "headline", "top_hotspot")
        if not isinstance(top, dict):
            lines.append(f"- {name}: {PENDING}")
            continue
        lines.append(
            f"- {name}: cluster near {top['centroid_lat']:.3f}°N, {top['centroid_lon']:.3f}°E "
            f"({top['zone']} zone, {top['n_cells']} cells, {top['n_tracks']} track-cell passes, i.e. a phone track crossing several cells counts once per cell). Night "
            f"{top['laeq_night']:.1f} dB, {top['exceed_night']:+.1f} dB against the limit; day "
            f"{top['laeq_day']:.1f} dB, {top['exceed_day']:+.1f} dB. Night level "
            f"{top['night_level_basis']} ({top['n_cells_measured_night']} of {top['n_cells']} "
            f"cells measured at night). {top['sensitive_sites']} sensitive sites in its footprint."
        )
    return "\n".join(lines)


@block("holdout")
def _holdout(ctx: Context) -> str:
    def th(cid: str, *path: str) -> Any:
        return ctx.city(cid, "temporal_holdout", *path)

    derived = False

    def flag_all(cid: str, unseen: bool = False) -> str:
        nonlocal derived
        value, was_derived = flag_all_f1(ctx, cid, unseen)
        derived |= was_derived
        return value + ("†" if was_derived else "")

    rows = [
        ["Flag every cell (trivial reference)", *per_city(flag_all)],
        ["Threshold baseline", *per_city(lambda c: f3(th(c, "threshold", "f1")))],
        ["**HDBSCAN hotspots**", *per_city(lambda c: f3(th(c, "clustering", "f1")))],
        [
            "Flag every cell, on cells not measured in training",
            *per_city(lambda c: flag_all(c, unseen=True)),
        ],
        [
            "Threshold, on cells not measured in training",
            *per_city(lambda c: f3(th(c, "threshold_on_unseen_cells", "f1"))),
        ],
        [
            "**Hotspots, on cells not measured in training**",
            *per_city(lambda c: f3(th(c, "clustering_on_unseen_cells", "f1"))),
        ],
        [
            "Test cells (of which not measured in training)",
            *per_city(
                lambda c: (
                    f"{n(th(c, 'test_cells'))} ({n(th(c, 'clustering_on_unseen_cells', 'n'))})"
                )
            ),
        ],
        [
            "Base rate: test cells ≥ 3 dB over (all · unseen)",
            *per_city(
                lambda c: (
                    f"{f3(th(c, 'base_rate_exceeding'))} · "
                    f"{f3(th(c, 'base_rate_exceeding_on_unseen_cells'))}"
                )
            ),
        ],
    ]
    out = table(["", "Chennai F1", "Bengaluru F1"], rows)
    return out + (f"\n\n{DERIVED_NOTE}" if derived else "")


@block("holdout-precision", inline=True)
def _holdout_precision(ctx: Context) -> str:
    def p(cid: str, key: str) -> str:
        return f3(ctx.city(cid, "temporal_holdout", key, "precision"))

    def base(cid: str) -> str:
        b = ctx.city(cid, "temporal_holdout", "base_rate_exceeding")
        return PENDING if b is None else f"{round(100 * b)}%"

    return (
        f"Base rates are {base('chennai')} (Chennai) and {base('bengaluru')} (Bengaluru). On all "
        f"test cells, precision is {p('chennai', 'clustering')} for the hotspots and "
        f"{p('chennai', 'threshold')} for the threshold in Chennai ({p('bengaluru', 'clustering')} "
        f"and {p('bengaluru', 'threshold')} in Bengaluru), which says little when almost every "
        "cell is loud. On cells not measured in training the threshold cannot flag anything, so "
        f"its precision there is undefined and reported as {p('chennai', 'threshold_on_unseen_cells')}; "
        f"hotspot precision on those cells is {p('chennai', 'clustering_on_unseen_cells')} "
        f"(Chennai) and {p('bengaluru', 'clustering_on_unseen_cells')} (Bengaluru)"
    )


@block("stability")
def _stability(ctx: Context) -> str:
    def st(key: str) -> Callable[[str], str]:
        return lambda c: f3(ctx.city(c, "stability", key, "mean"))

    rows = [
        [
            "Jaccard of flagged cells, threshold",
            *per_city(st("jaccard_flagged_threshold")),
        ],
        [
            "Jaccard of flagged cells, clustering",
            *per_city(st("jaccard_flagged_clustering")),
        ],
        ["ARI of cluster labels", *per_city(st("ari_cluster_labels"))],
        [
            "Silhouette (full data)",
            *per_city(lambda c: f3(ctx.city(c, "internal", "silhouette"))),
        ],
    ]
    boots = per_city(lambda c: n(ctx.city(c, "stability", "bootstraps")))
    header = f"Bootstraps used: {boots[0]} (Chennai), {boots[1]} (Bengaluru)"
    return table(["", "Chennai", "Bengaluru"], rows) + f"\n\n{header}."


@block("ari-range", inline=True)
def _ari_range(ctx: Context) -> str:
    vals = [ctx.city(c, "stability", "ari_cluster_labels", "mean") for c, _ in CITIES]
    if any(v is None for v in vals):
        return f"ARI {PENDING}"
    return f"ARI {min(vals):.2f}–{max(vals):.2f}"


@block("nyc-paragraph")
def _nyc_paragraph(ctx: Context) -> str:
    r = ctx.results.get("nyc311_case_replay") or {}
    if not r:
        return PENDING
    share = r.get("share_multi_cases_single_address")
    spread = r.get("median_case_spread_m")
    per_case = r.get("complaints_per_case")
    return (
        f"Over 1–14 June 2025, Manhattan received {n(r.get('complaints'))} noise complaints. "
        "Deci-Breath's case rule (same category, within 150 m, within 7 days) groups them into "
        f"**{n(r.get('cases'))} cases**, "
        f"{PENDING if per_case is None else f'{per_case:.1f}'} complaints per case. Grouping "
        f"by exact address gives {n(r.get('naive_exact_address_cases'))}. Multi-complaint cases "
        f"have a median spread of {PENDING if spread is None else round(spread)} m. Only "
        f"{PENDING if share is None else f'{100 * share:.1f}'}% of them sit at a single address, "
        "which is the point: neighbours on the same block report the same source from different "
        "doors."
    )


@block("crowd-official-note", inline=True)
def _crowd_official(ctx: Context) -> str:
    conf = per_city(lambda c: n(ctx.city(c, "crowd_vs_official", "n_confident")))
    pairs = ctx.city("bengaluru", "crowd_vs_official", "pairs") or []
    ex = next(
        (p for p in pairs if p.get("station") == "ParisarBhawan" and p.get("period") == "night"),
        None,
    )
    text = f"there are {conf[0]} (Chennai) and {conf[1]} (Bengaluru) confident pairs"
    estimated = []
    for cid, name in CITIES:
        cvo = ctx.city(cid, "crowd_vs_official") or {}
        if "bias_db" in cvo:
            estimated.append(
                f"{name}: bias {cvo['bias_db']:+.1f} dB, MAE {cvo['mae_db']:.1f} dB, "
                f"Spearman ρ {cvo['spearman']:.2f}"
            )
    if estimated:
        text += " (" + "; ".join(estimated) + "; cities with fewer than 3 have no estimate)"
    else:
        text += "; at least 3 are needed, so no bias, MAE or rank correlation is reported"
    if ex and not ex.get("confident"):
        text += (
            f". Unconfident pairs differ widely; for example, at Bengaluru Parisara Bhavan the "
            f"night reading was {ex['official']:.1f} dB official vs {ex['crowd_gp']:.1f} dB crowd "
            f"(GP σ {ex['gp_std']:.1f} dB)"
        )
    return text


@block("provenance")
def _provenance(ctx: Context) -> str:
    prov = ctx.results.get("provenance")
    if not isinstance(prov, dict):
        return (
            f"Provenance (code version, package versions, seeds, snapshot hashes): {PENDING}. "
            "The committed results.json predates provenance tracking."
        )
    sha = dig(prov, "code_version", "git_sha") or "unknown"
    pkgs = ", ".join(f"{k} {v}" for k, v in sorted((prov.get("packages") or {}).items()))
    seeds = ", ".join(f"{k}={v}" for k, v in sorted((prov.get("seeds") or {}).items()))
    snaps = prov.get("snapshots") or {}
    return (
        f"Provenance: code `{sha[:12]}`, Python {prov.get('python')}, {pkgs}. Seeds: {seeds}. "
        f"{len(snaps)} snapshot files, sha256-verified against `data/snapshots/manifest.json`; "
        f"crowd data restricted to `{prov.get('crowd_source')}`."
    )


# --- selection bias (M2): data/validation/selection_bias.json ---------------------------------

BIAS_PENDING = (
    "*pending: run `python -m decibreath.analysis.selection_bias --data-dir ../data` from backend/*"
)
NOT_ESTIMABLE = "not estimable"
REWEIGHTED = "Reweighted (assumes unsampled cells resemble sampled ones)"
BOUNDS_LABEL = "Bounds over unestimable strata (MAR assumed elsewhere; excludes sampling error)"


def verify_bias_snapshots(ctx: Context) -> list[str]:
    """selection_bias.json must have been generated from the snapshots the manifest lists."""
    used = dig(ctx.bias, "provenance", "snapshots")
    if not isinstance(used, dict):
        return []
    expected = manifest_hashes(ctx.manifest)
    return [
        f"{name}: selection_bias.json was generated from sha256 {digest}, "
        f"manifest has {expected.get(name)}"
        for name, digest in sorted(used.items())
        if expected.get(name) != digest
    ]


def bcity(ctx: Context, cid: str, *path: str) -> Any:
    return dig(ctx.bias, "cities", cid, *path)


def pct(x: Any, missing: str = PENDING) -> str:
    return missing if x is None else f"{100 * float(x):.1f}%"


def ci95(c: Any) -> str:
    if not isinstance(c, list) or len(c) != 2 or None in c:
        return "CI n/a"
    return f"95% CI {100 * float(c[0]):.1f}–{100 * float(c[1]):.1f}%"


def est(e: Any) -> str:
    """Estimate with its bootstrap CI; 'not estimable' when the JSON holds null."""
    if not isinstance(e, dict):
        return PENDING
    if e.get("estimate") is None:
        return NOT_ESTIMABLE
    return f"{pct(e.get('estimate'))} ({ci95(e.get('ci95'))})"


def span(b: Any) -> str:
    if not isinstance(b, list) or len(b) != 2:
        return PENDING
    if None in b:
        return NOT_ESTIMABLE
    return f"{pct(b[0])} – {pct(b[1])}"


def num(x: Any, fmt: str = "g") -> str:
    return PENDING if x is None else format(float(x), fmt)


def bias_strata_name(ctx: Context, cid: str) -> str:
    return str(bcity(ctx, cid, "estimates", "day", "post_stratified", "strata") or PENDING)


def bias_min_n(ctx: Context) -> str:
    return str(dig(ctx.bias, "method", "min_sampled_cells_per_stratum") or PENDING)


def _bias_caveat(ctx: Context) -> str:
    """The note under the headline table: why the reweighted rows are likely upper bounds."""

    def d(cid: str, *path: str) -> Any:
        return bcity(ctx, cid, "estimates", "day", *path)

    def both(fn: Callable[[str], str]) -> str:
        return " / ".join(per_city(fn))

    bands = bcity(ctx, "chennai", "sampled_day_level_by_road_band") or {}
    far = [dig(bands, k, "median_laeq_db") for k in ("300-600", ">600")]
    shifts = dig(ctx.bias, "method", "calibration_shifts_db") or []
    worst = min(shifts) if shifts else None
    cal_key = f"{worst:+g} dB" if worst is not None else ""

    def cal(est_key: str) -> str:
        return both(
            lambda c: pct(
                bcity(ctx, c, "calibration_sensitivity", cal_key, "day", est_key), NOT_ESTIMABLE
            )
        )

    support = {c: bcity(ctx, c, "outcome_support", "day") or {} for c, _ in CITIES}
    return (
        "**Read the reweighted rows as likely upper bounds for the cells in the bbox, not city "
        "rates** (values below are Chennai / Bengaluru). Sampled cells are streets: the roads "
        "snapshot has only major roads, and in Chennai sampled cells 300–600 m and more than "
        f"600 m from a major road still read a median {num(far[0])} and {num(far[1])} dB by "
        "day, i.e. they are minor streets, not quiet interiors. Reweighting on these covariates "
        "can only show that it does not move the route figure much; it cannot reach courtyards, "
        "parks or back lanes no phone visited. Phones may also be switched on where it is "
        "noticeably loud, which would push every estimate up; this missing-at-random assumption "
        "cannot be tested. Only "
        + both(lambda c: f"{d(c, 'naive', 'n_not_over')} of {d(c, 'n_sampled_cells')}")
        + " sampled day cells are not over the limit, and the median sampled day cell is "
        + both(lambda c: num(d(c, "naive", "median_margin_over_limit_db")))
        + " dB over it. Each cell's level is mostly a single short phone pass ("
        + both(lambda c: pct(support[c].get("single_track_share")))
        + " of sampled day cells rest on one track; median "
        + both(lambda c: num(support[c].get("median_recording_seconds")))
        + " s of recording), not a 06–22 h LAeq. Phones are uncalibrated: shifting every level "
        f"by {num(worst)} dB gives naive {cal('naive')}, post-stratified "
        f"{cal('post_stratified')} and IPW {cal('ipw')}. The "
        f"{n(dig(ctx.bias, 'provenance', 'bootstraps'))}-replicate track-cluster bootstrap CIs "
        "exclude measurement error and how representative a short pass is; they rest on "
        + both(lambda c: num(d(c, "tracks", "kish_ess_tracks_by_samples")))
        + " effective tracks (Kish, by sample share) and are likely too narrow, and an upper "
        "end of 100% means the bootstrap cannot exclude every cell being over. Bengaluru has no "
        "OSM roads or land-use snapshot, so it is reweighted on POI density and the silence-zone "
        "flag only. The bbox is a lon/lat rectangle, not a municipal boundary (it includes "
        "peri-urban land and lakes). Method and caveats: [docs/selection-bias.md]"
        "(docs/selection-bias.md)."
    )


@block("bias-headline")
def _bias_headline(ctx: Context) -> str:
    if ctx.bias is None:
        return BIAS_PENDING

    def e(cid: str, period: str, *path: str) -> Any:
        return bcity(ctx, cid, "estimates", period, *path)

    def naive(cid: str) -> str:
        return (
            f"{pct(e(cid, 'day', 'naive', 'estimate'))} "
            f"({e(cid, 'day', 'n_over_limit')} of {e(cid, 'day', 'n_sampled_cells')} cells)"
        )

    def ipw(cid: str) -> str:
        return (
            f"{est(e(cid, 'day', 'ipw'))}; untrimmed "
            f"{pct(e(cid, 'day', 'ipw', 'estimate_untrimmed'))}"
        )

    def night(cid: str) -> str:
        return (
            f"{pct(e(cid, 'night', 'naive', 'estimate'))} · "
            f"{pct(e(cid, 'night', 'post_stratified', 'estimate'), NOT_ESTIMABLE)} · "
            f"{pct(e(cid, 'night', 'ipw', 'estimate'))} "
            f"(n = {e(cid, 'night', 'n_sampled_cells')}; IPW "
            f"{ci95(e(cid, 'night', 'ipw', 'ci95'))})"
        )

    k = bias_min_n(ctx)
    rows = [
        ["**Along measured routes** (naive: sampled cells only)", *per_city(naive)],
        [
            f"{REWEIGHTED}: post-stratified, strata with ≥ {k} sampled cells",
            *per_city(lambda c: est(e(c, "day", "post_stratified"))),
        ],
        [
            f"Cells in the bbox in strata with < {k} sampled cells (unestimable)",
            *per_city(
                lambda c: pct(e(c, "day", "post_stratified", "unestimable_population_share"))
            ),
        ],
        [
            BOUNDS_LABEL,
            *per_city(
                lambda c: span(e(c, "day", "post_stratified", "bounds_over_unestimable_strata"))
            ),
        ],
        [
            f"{REWEIGHTED}: post-stratified, thin strata collapsed into adjacent bands",
            *per_city(lambda c: est(e(c, "day", "post_stratified", "collapsed"))),
        ],
        [
            f"{REWEIGHTED}: inverse-propensity weighted (weights trimmed at p99)",
            *per_city(ipw),
        ],
        ["Post-strata", *per_city(lambda c: bias_strata_name(ctx, c))],
        [
            "Night, measured cells only: naive · post-stratified · IPW (*extremely uncertain*)",
            *per_city(night),
        ],
    ]
    return (
        table(
            ["Share of 150 m cells over the **day** limit", "Chennai", "Bengaluru"],
            rows,
        )
        + "\n\n"
        + _bias_caveat(ctx)
    )


@block("bias-headline-doc")
def _bias_headline_doc(ctx: Context) -> str:
    """Same table as bias-headline, with links relative to docs/."""
    return str(_bias_headline(ctx)).replace(
        "[docs/selection-bias.md](docs/selection-bias.md)", "[selection-bias.md](selection-bias.md)"
    )


@block("bias-reproduction", inline=True)
def _bias_reproduction(ctx: Context) -> str:
    if ctx.bias is None:
        return BIAS_PENDING
    parts = []
    for cid, name in CITIES:
        r = bcity(ctx, cid, "reproduction") or {}
        prod = r.get("production_path") or {}
        ok = r.get("matches_results_json")
        verdict = (
            "matches results.json" if ok else ("does NOT match results.json" if ok is False else "")
        )
        parts.append(
            f"{name}: {n(prod.get('n_cells_measured'))} measured cells, day "
            f"{dig(prod, 'day', 'n_over_limit')} of {dig(prod, 'day', 'n_measured_cells')} over, "
            f"night {dig(prod, 'night', 'n_over_limit')} of "
            f"{dig(prod, 'night', 'n_measured_cells')} over ({verdict}; "
            f"{r.get('cell_levels_differing_at_0.1_dB')} cell levels differ at 0.1 dB between "
            "the production aggregation and the bootstrap rebuild)"
        )
    return "; ".join(parts)


@block("bias-population")
def _bias_population(ctx: Context) -> str:
    if ctx.bias is None:
        return BIAS_PENDING

    def pop(cid: str, key: str) -> str:
        return n(bcity(ctx, cid, "population", key))

    rows = [
        ["Cells with centre in the bbox", *per_city(lambda c: pop(c, "n_cells_bbox"))],
        ["Excluded as sea", *per_city(lambda c: pop(c, "n_excluded_as_sea"))],
        [
            "Measured cells outside the bbox, added",
            *per_city(lambda c: pop(c, "n_measured_cells_outside_bbox_added")),
        ],
        [
            "**Cells in the bbox (reference population)**",
            *per_city(lambda c: pop(c, "n_cells")),
        ],
        [
            "Area of those cells (km²; a rectangle, not a municipal area)",
            *per_city(lambda c: str(bcity(ctx, c, "population", "area_km2") or PENDING)),
        ],
        [
            "Sampled cells (any period · day · night)",
            *per_city(
                lambda c: (
                    f"{n(bcity(ctx, c, 'reproduction', 'production_path', 'n_cells_measured'))} · "
                    f"{n(bcity(ctx, c, 'estimates', 'day', 'n_sampled_cells'))} · "
                    f"{n(bcity(ctx, c, 'estimates', 'night', 'n_sampled_cells'))}"
                )
            ),
        ],
        [
            "OSM layers available",
            *per_city(
                lambda c: (
                    ", ".join(k for k in ("roads", "landuse", "pois") if bcity(ctx, c, "layers", k))
                    or "none"
                )
            ),
        ],
    ]
    return table(["", "Chennai", "Bengaluru"], rows)


@block("bias-covariates")
def _bias_covariates(ctx: Context) -> str:
    if ctx.bias is None:
        return BIAS_PENDING
    labels = {
        "road_band": "Distance to nearest major road (m)",
        "road_class": "Class of nearest major road",
        "landuse": "OSM land use at cell centre",
        "zone": "Legal zone (zoning rules)",
        "poi_band": "OSM POIs within 500 m",
    }
    out = []
    for cid, name in CITIES:
        cov = bcity(ctx, cid, "covariates") or {}
        rows = []
        for key, label in labels.items():
            c = cov.get(key)
            if not isinstance(c, dict):
                continue
            for k, (cat, share) in enumerate(c["population"].items()):
                rows.append(
                    [
                        label if k == 0 else "",
                        cat,
                        pct(share),
                        pct(c["sampled"][cat]),
                        f"{c['tvd']:.3f}" if k == 0 else "",
                    ]
                )
        for key, val in sorted((cov.get("numeric") or {}).items()):
            rows.append(
                [
                    f"Median {key}",
                    "",
                    str(val["population_median"]),
                    str(val["sampled_median"]),
                    "",
                ]
            )
        out.append(
            f"**{name}**\n\n"
            + table(["Covariate", "Category", "Bbox cells", "Sampled cells", "TVD"], rows)
        )
    return "\n\n".join(out)


@block("bias-support")
def _bias_support(ctx: Context) -> str:
    """What a sampled cell's level rests on, and Chennai's sampled day levels by road band."""
    if ctx.bias is None:
        return BIAS_PENDING
    rows = []
    for cid, name in CITIES:
        for period in ("day", "night"):
            s = bcity(ctx, cid, "outcome_support", period) or {}
            t = bcity(ctx, cid, "estimates", period, "tracks") or {}
            rows.append(
                [
                    f"{name}, {period}",
                    n(s.get("n_cells")),
                    pct(s.get("single_track_share")),
                    num(s.get("median_samples")),
                    f"{num(s.get('median_recording_seconds'))} s "
                    f"(p90 {num(s.get('p90_recording_seconds'))} s)",
                    f"{n(t.get('n_tracks'))} · {num(t.get('kish_ess_tracks_by_samples'))} · "
                    f"{num(t.get('kish_ess_tracks_by_cells'))}",
                ]
            )
    out = table(
        [
            "",
            "Sampled cells",
            "Resting on one track",
            "Median samples",
            "Median recording time",
            "Tracks · Kish effective tracks by samples · by cells",
        ],
        rows,
    )
    bands = bcity(ctx, "chennai", "sampled_day_level_by_road_band")
    if isinstance(bands, dict):
        out += "\n\n**Chennai, sampled day cells by distance to the nearest major road**\n\n"
        out += table(
            ["Distance band (m)", "Sampled day cells", "Median day Leq (dB)"],
            [
                [k, n(v.get("n_sampled_cells")), num(v.get("median_laeq_db"))]
                for k, v in bands.items()
            ],
        )
    return out


@block("bias-estimates")
def _bias_estimates(ctx: Context) -> str:
    if ctx.bias is None:
        return BIAS_PENDING
    k = bias_min_n(ctx)
    out = []
    for cid, name in CITIES:

        def e(period: str, *path: str, cid: str = cid) -> Any:
            return bcity(ctx, cid, "estimates", period, *path)

        def both(fn: Callable[[str], str]) -> list[str]:
            return [fn("day"), fn("night")]

        def wil(p: str) -> str:
            nv = e(p, "naive") or {}
            w = nv.get("wilson95_design_effect_adjusted")
            if not isinstance(w, list) or None in w:
                return "n/a"
            return (
                f"{pct(w[0])} – {pct(w[1])} (design effect {num(nv.get('design_effect_bootstrap'))}"
                f", effective n {num(nv.get('effective_n_cells'))})"
            )

        def fails(p: str) -> str:
            b = e(p, "bootstrap") or {}
            return (
                f"{n(b.get('post_stratified_failed'))} / "
                f"{n(b.get('post_stratified_collapsed_failed'))} / "
                f"{n(b.get('ipw_fit_failed'))} / {n(b.get('ipw_not_converged'))} "
                f"of {n(b.get('replicates'))}"
            )

        rows = [
            [
                "Sampled cells over the limit",
                *both(lambda p: ratio(e(p, "n_over_limit"), e(p, "n_sampled_cells"), pct=False)),
            ],
            [
                "Median margin over the limit, sampled cells (dB)",
                *both(lambda p: num(e(p, "naive", "median_margin_over_limit_db"))),
            ],
            ["Naive (along measured routes)", *both(lambda p: est(e(p, "naive")))],
            ["Naive, design-effect-adjusted Wilson 95% interval", *both(wil)],
            [
                f"Post-stratified (strata with ≥ {k} sampled cells)",
                *both(lambda p: est(e(p, "post_stratified"))),
            ],
            [
                f"Cells in the bbox in unestimable strata (< {k} sampled) · with no sampled cell",
                *both(
                    lambda p: (
                        f"{pct(e(p, 'post_stratified', 'unestimable_population_share'))} · "
                        f"{pct(e(p, 'post_stratified', 'unsampled_population_share'))}"
                    )
                ),
            ],
            [
                BOUNDS_LABEL,
                *both(lambda p: span(e(p, "post_stratified", "bounds_over_unestimable_strata"))),
            ],
            [
                "Post-stratified, thin strata collapsed into adjacent bands",
                *both(lambda p: est(e(p, "post_stratified", "collapsed"))),
            ],
            [
                "Collapsed: cells in the bbox unestimable · bounds",
                *both(
                    lambda p: (
                        f"{pct(e(p, 'post_stratified', 'collapsed', 'unestimable_population_share'))}"
                        " · "
                        f"{span(e(p, 'post_stratified', 'collapsed', 'bounds_over_unestimable_strata'))}"
                    )
                ),
            ],
            ["Inverse-propensity weighted (trimmed at p99)", *both(lambda p: est(e(p, "ipw")))],
            [
                "Inverse-propensity weighted (untrimmed)",
                *both(
                    lambda p: (
                        f"{pct(e(p, 'ipw', 'estimate_untrimmed'))} "
                        f"({ci95(e(p, 'ipw', 'ci95_untrimmed'))})"
                    )
                ),
            ],
            [
                "IPW effective sample size: trimmed · untrimmed · weights trimmed",
                *both(
                    lambda p: (
                        f"{e(p, 'ipw', 'effective_sample_size')} · "
                        f"{e(p, 'ipw', 'effective_sample_size_untrimmed')} · "
                        f"{e(p, 'ipw', 'n_weights_trimmed')}"
                    )
                ),
            ],
            [
                "Failed bootstrap replicates: post-strat / collapsed / IPW fit / IPW not converged",
                *both(fails),
            ],
        ]
        out.append(
            f"**{name}** (post-strata: {bias_strata_name(ctx, cid)})\n\n"
            + table(["", "Day", "Night (measured cells only; extremely uncertain)"], rows)
        )
    return "\n\n".join(out)


@block("bias-calibration")
def _bias_calibration(ctx: Context) -> str:
    if ctx.bias is None:
        return BIAS_PENDING
    rows = []
    for cid, name in CITIES:
        day = bcity(ctx, cid, "estimates", "day") or {}
        rows.append(
            [
                name,
                "0 dB (as measured)",
                n(day.get("n_over_limit")),
                pct(dig(day, "naive", "estimate")),
                pct(dig(day, "post_stratified", "estimate"), NOT_ESTIMABLE),
                pct(dig(day, "post_stratified", "collapsed", "estimate"), NOT_ESTIMABLE),
                pct(dig(day, "ipw", "estimate")),
                pct(dig(day, "ipw", "estimate_untrimmed")),
            ]
        )
        for key, s in (bcity(ctx, cid, "calibration_sensitivity") or {}).items():
            rows.append(
                [
                    "",
                    key,
                    n(dig(s, "day", "n_over_limit")),
                    pct(dig(s, "day", "naive")),
                    pct(dig(s, "day", "post_stratified"), NOT_ESTIMABLE),
                    pct(dig(s, "day", "post_stratified_collapsed"), NOT_ESTIMABLE),
                    pct(dig(s, "day", "ipw")),
                    pct(dig(s, "day", "ipw_untrimmed")),
                ]
            )
    return table(
        [
            "City",
            "Every level shifted by",
            "Day cells over",
            "Naive",
            "Post-strat",
            "Post-strat, collapsed",
            "IPW",
            "IPW untrimmed",
        ],
        rows,
    )


@block("bias-strata")
def _bias_strata(ctx: Context) -> str:
    if ctx.bias is None:
        return BIAS_PENDING
    out = []
    head = ["Stratum", "Bbox cells", "Share", "Sampled", "Over", "Share over", "Weight"]

    def rows_of(tab: list[dict[str, Any]]) -> list[list[str]]:
        return [
            [
                r["stratum"],
                n(r["population_cells"]),
                pct(r["population_share"]),
                n(r["sampled_cells"]),
                n(r["sampled_over"]),
                "—" if r["share_over"] is None else pct(r["share_over"]),
                "unestimable" if r["weight"] is None else f"{r['weight']:.2f}",
            ]
            for r in tab
        ]

    for cid, name in CITIES:
        ps = bcity(ctx, cid, "estimates", "day", "post_stratified") or {}
        out.append(
            f"**{name}, day** ({bias_strata_name(ctx, cid)})\n\n"
            + table(head, rows_of(ps.get("table") or []))
        )
        out.append(
            f"**{name}, day, thin strata collapsed into adjacent bands**\n\n"
            + table(["Group", *head[1:]], rows_of(dig(ps, "collapsed", "groups") or []))
        )
    return "\n\n".join(out)


@block("bias-sensitivity")
def _bias_sensitivity(ctx: Context) -> str:
    if ctx.bias is None:
        return BIAS_PENDING
    rows = []
    for cid, name in CITIES:
        sens = bcity(ctx, cid, "sensitivity") or {}
        day = bcity(ctx, cid, "estimates", "day") or {}
        rows.append(
            [
                name,
                "none (full data)",
                n(day.get("n_sampled_cells")),
                pct(dig(day, "naive", "estimate")),
                pct(dig(day, "post_stratified", "estimate"), NOT_ESTIMABLE),
                pct(dig(day, "ipw", "estimate")),
                pct(bcity(ctx, cid, "estimates", "night", "naive", "estimate")),
            ]
        )
        for key, s in sens.items():
            k = key.rsplit("_", 1)[-1]
            rows.append(
                [
                    "",
                    f"top {k} ({n(s['dropped_samples'])} samples)",
                    n(dig(s, "day", "n_sampled_cells")),
                    pct(dig(s, "day", "naive")),
                    pct(dig(s, "day", "post_stratified"), NOT_ESTIMABLE),
                    pct(dig(s, "day", "ipw")),
                    f"{pct(dig(s, 'night', 'naive'))} (n = {dig(s, 'night', 'n_sampled_cells')})",
                ]
            )
    return table(
        [
            "City",
            "Tracks dropped",
            "Day cells",
            "Day naive",
            "Day post-strat",
            "Day IPW",
            "Night naive",
        ],
        rows,
    )


@block("bias-overlap")
def _bias_overlap(ctx: Context) -> str:
    if ctx.bias is None:
        return BIAS_PENDING

    def q(d: Any) -> str:
        if not isinstance(d, dict):
            return PENDING
        return f"{d['p50']:.2g} [{d['p5']:.2g}–{d['p95']:.2g}]"

    rows = []
    for cid, name in CITIES:
        for period in ("day", "night"):
            o = bcity(ctx, cid, "overlap", period) or {}
            rows.append(
                [
                    f"{name}, {period}",
                    q(o.get("propensity_sampled")),
                    q(o.get("propensity_unsampled")),
                    pct(o.get("population_share_below_min_sampled_propensity")),
                    pct(o.get("population_share_in_unestimable_strata")),
                    pct(o.get("population_share_in_strata_without_sampled_cells")),
                ]
            )
    k = bias_min_n(ctx)
    return table(
        [
            "",
            "Propensity, sampled: median [p5–p95]",
            "Propensity, unsampled: median [p5–p95]",
            "Bbox cells below the lowest sampled propensity",
            f"Bbox cells in strata with < {k} sampled cells",
            "Bbox cells in strata with no sampled cell",
        ],
        rows,
    )


@block("bias-provenance")
def _bias_provenance(ctx: Context) -> str:
    prov = dig(ctx.bias, "provenance")
    if not isinstance(prov, dict):
        return BIAS_PENDING
    sha = dig(prov, "code_version", "git_sha") or "unknown"
    pkgs = ", ".join(f"{k} {v}" for k, v in sorted((prov.get("packages") or {}).items()))
    seeds = ", ".join(f"{k}={v}" for k, v in sorted((prov.get("seeds") or {}).items()))
    snaps = prov.get("snapshots") or {}
    return (
        f"Provenance (selection_bias.json): code `{sha[:12]}`, Python {prov.get('python')}, "
        f"{pkgs}. Seeds: {seeds}; {n(prov.get('bootstraps'))} bootstrap replicates. "
        f"{len(snaps)} snapshot files, sha256-verified against `data/snapshots/manifest.json`."
    )


# --- M3 evaluation blocks (data/validation/evaluation.json) -----------------------------------

EVAL_PENDING = (
    "*pending: data/validation/evaluation.json has not been generated yet (run the Evaluation "
    "workflow, commit its `evaluation-json` artifact, then re-render)*"
)
EVAL_NA = "n/a"
REG_ORDER = (
    "global_mean",
    "idw",
    "nw",
    "kriging",
    "lur",
    "lur_kriging",
    "gp_no_white",
    "gp_no_alpha",
    "gp_current",
)
REG_LABEL = {
    "global_mean": "Global mean",
    "idw": "IDW (k = 8, power 2)",
    "nw": "Kernel smoother (Nadaraya–Watson)",
    "kriging": "Ordinary kriging",
    "lur": "Land-use regression (ridge)",
    "lur_kriging": "LUR + kriged residuals",
    "gp_no_white": "GP, per-cell α only (no WhiteKernel)",
    "gp_no_alpha": "GP, WhiteKernel only (no per-cell α)",
    "gp_current": "**GP as deployed** (α + WhiteKernel)",
}


def ev_city(ctx: Context, cid: str, *path: str) -> Any:
    return dig(ctx.evaluation, "cities", cid, *path)


def primary_scheme(ctx: Context) -> str:
    return dig(ctx.evaluation, "cities", CITIES[0][0], "verdict", "scheme") or (
        "spatial_block_1000m"
    )


def ci(d: Any, digits: int = 2) -> str:
    """'value (lo–hi)' from a {"value", "ci95"} block; n/a when undefined."""
    if not isinstance(d, dict):
        return EVAL_NA
    v, (lo, hi) = d.get("value"), (d.get("ci95") or [None, None])
    if v is None:
        return EVAL_NA
    text = f"{v:.{digits}f}"
    if lo is not None and hi is not None:
        text += f" ({lo:.{digits}f}–{hi:.{digits}f})"
    return text


def val(d: Any, digits: int = 2) -> str:
    if not isinstance(d, dict) or d.get("value") is None:
        return EVAL_NA
    return f"{d['value']:.{digits}f}"


def model_label(m: str) -> str:
    if m.startswith("thr_"):
        return f"Threshold on {REG_LABEL.get(m[4:], m[4:]).replace('**', '')}"
    return {
        "flag_all": "Flag every cell",
        "kde_exceed": "Kernel smoother of exceedances",
        "hdbscan": "**HDBSCAN hotspots** (deployed)",
        "threshold_own_cell": "Own-cell threshold (day only)",
    }.get(m, REG_LABEL.get(m, m))


def selected(ctx: Context, cid: str) -> str | None:
    """The regression rule's selection: simplest model not shown worse than the lowest-RMSE one."""
    s = ev_city(ctx, cid, "verdict", "regression_day", "simplest_not_worse")
    return s if isinstance(s, str) else None


def fmt_num(x: Any, digits: int) -> str:
    return EVAL_NA if not isinstance(x, int | float) else f"{x:.{digits}f}"


def fold_notes(ctx: Context, scheme: str) -> str:
    """GP fallbacks, failed HDBSCAN fits and variogram fits on a bound, per city."""
    parts = []
    for cid, name in CITIES:
        day = ev_city(ctx, cid, "schemes", scheme, "day") or {}
        nf = day.get("n_folds_scored")
        fb = day.get("fallback_folds") or {}
        fb_txt = ", ".join(f"`{m}` {k}" for m, k in sorted(fb.items())) or "none"
        vg = day.get("variogram_fits") or {}
        vg_txt = (
            ", ".join(
                f"`{m}` {v.get('any_parameter_at_bound')} on a bound "
                f"({', '.join(f'{b} {c}' for b, c in (v.get('at_bound') or {}).items()) or '—'})"
                f", {v.get('not_fitted')} pure-nugget fallback"
                for m, v in sorted(vg.items())
            )
            or EVAL_NA
        )
        hd = day.get("hdbscan_failed_folds")
        parts.append(
            f"{name}: of {n(nf)} folds, GP fits scored as the global mean: {fb_txt}; variogram "
            f"fits: {vg_txt}"
            + (f"; HDBSCAN fits that failed: {hd}" if hd is not None else "")
            + "."
        )
    return " ".join(parts)


def eval_block(name: str, inline: bool = False) -> Callable[[Callable[[Context], str]], Any]:
    """Like @block, but renders the pending notice while evaluation.json is absent."""

    def register(fn: Callable[[Context], str]) -> Callable[[Context], str]:
        def wrapped(ctx: Context) -> str:
            if not ctx.evaluation:
                return PENDING if inline else EVAL_PENDING
            return fn(ctx)

        BLOCKS[name] = wrapped
        if inline:
            INLINE.add(name)
        return fn

    return register


@eval_block("eval-data")
def _eval_data(ctx: Context) -> str:
    def d(cid: str, *path: str) -> Any:
        return ev_city(ctx, cid, "data", *path)

    def vg(cid: str) -> str:
        v = ev_city(ctx, cid, "variogram_day_all_cells") or {}
        if v.get("practical_range_km") is None:
            return EVAL_NA
        return (
            f"{v['practical_range_km']:.2f} km (nugget {v['nugget_db2']:.1f}, partial sill "
            f"{v['partial_sill_db2']:.1f} dB²)"
        )

    rows = [
        [
            "Day-measured cells · night-measured cells",
            *per_city(lambda c: f"{n(d(c, 'n_cells_day'))} · {n(d(c, 'n_cells_night'))}"),
        ],
        ["Phone tracks", *per_city(lambda c: n(d(c, "n_tracks")))],
        [
            "Share of samples from the 5 largest tracks",
            *per_city(lambda c: f3(d(c, "top5_track_share_of_samples"))),
        ],
        [
            "Share of day cells seen by one track only",
            *per_city(lambda c: f3(d(c, "share_day_cells_single_track"))),
        ],
        ["Variogram (day, all cells): practical range", *per_city(vg)],
        [
            "OSM covariates available",
            *per_city(
                lambda c: (
                    ", ".join(k for k, v in (d(c, "osm_layers") or {}).items() if v) or EVAL_NA
                )
            ),
        ],
    ]
    return table(["", "Chennai", "Bengaluru"], rows)


@eval_block("eval-reproduction")
def _eval_repro(ctx: Context) -> str:
    lines = []
    for cid, name in CITIES:
        rc = ev_city(ctx, cid, "reproduction_check") or {}
        comp = rc.get("computed") or {}
        day = comp.get("day") or {}
        night = comp.get("night") or {}
        lt = ev_city(ctx, cid, "legacy_temporal_check") or {}
        ltc = lt.get("computed") or {}
        lines.append(
            f"- {name}: {n(comp.get('n_cells_measured'))} cells; day {n(day.get('n_over_limit'))} "
            f"of {n(day.get('n_measured_cells'))} over; night {n(night.get('n_over_limit'))} of "
            f"{n(night.get('n_measured_cells'))} over. Matches results.json headline: "
            f"**{rc.get('matches')}**. Legacy temporal hold-out re-run (clustering · threshold · "
            f"flag-all F1): {f3(ltc.get('clustering_f1'))} · {f3(ltc.get('threshold_f1'))} · "
            f"{f3(ltc.get('flag_all_f1'))}; matches results.json: **{lt.get('matches')}**."
        )
    return "\n".join(lines)


@eval_block("eval-regression")
def _eval_regression(ctx: Context) -> str:
    scheme = primary_scheme(ctx)

    def r(cid: str, m: str, metric: str) -> Any:
        return ev_city(ctx, cid, "schemes", scheme, "day", "regression", m, metric)

    rows = []
    for m in REG_ORDER:
        rows.append(
            [
                REG_LABEL[m],
                *[
                    cell
                    for cid, _ in CITIES
                    for cell in (
                        ci(r(cid, m, "rmse")),
                        val(r(cid, m, "mae")),
                        val(r(cid, m, "bias")),
                    )
                ],
            ]
        )
    ncells = per_city(lambda c: n(ev_city(ctx, c, "schemes", scheme, "day", "n_cells")))
    head = [
        "Model (day LAeq)",
        "Chennai RMSE (95% CI)",
        "MAE",
        "Bias",
        "Bengaluru RMSE (95% CI)",
        "MAE",
        "Bias",
    ]
    return (
        table(head, rows)
        + f"\n\nScheme `{scheme}`; dB; held-out cells: {ncells[0]} (Chennai), {ncells[1]} "
        "(Bengaluru). Bias = mean(predicted − measured).\n\n"
        + _selection_lines(ctx)
        + "\n\n"
        + fold_notes(ctx, scheme)
    )


def _selection_lines(ctx: Context) -> str:
    """Lowest-RMSE model, the rule's selection and the explicit comparison with the mean."""
    lines = []
    for cid, name in CITIES:
        v = ev_city(ctx, cid, "verdict", "regression_day") or {}
        if not v:
            lines.append(f"- {name}: {EVAL_NA}")
            continue
        better = v.get("better_than_global_mean")
        vs_mean = (
            EVAL_NA
            if better is None
            else (", ".join(f"`{m}`" for m in better) if better else "none")
        )
        lines.append(
            f"- {name}: lowest RMSE `{v.get('lowest_rmse_model')}` {ci(v.get('lowest_rmse'))}; "
            "simplest model not shown worse than it "
            f"`{v.get('simplest_not_worse')}` {ci(v.get('simplest_not_worse_rmse'))}; models "
            f"with lower RMSE than the global mean (paired CI excludes 0): {vs_mean}."
        )
    return (
        "Selection rule (not an equivalence test: with few blocks a simpler model is rarely "
        "shown worse):\n\n" + "\n".join(lines)
    )


@eval_block("eval-night")
def _eval_night(ctx: Context) -> str:
    scheme = primary_scheme(ctx)
    rows = []
    for m in REG_ORDER:
        rows.append(
            [
                REG_LABEL[m],
                *[
                    ci(ev_city(ctx, c, "schemes", scheme, "night", "regression", m, "rmse"))
                    for c, _ in CITIES
                ],
            ]
        )
    nn = per_city(lambda c: n(ev_city(ctx, c, "schemes", scheme, "night", "n_cells")))
    return (
        table(["Model (night LAeq, RMSE dB)", "Chennai", "Bengaluru"], rows)
        + f"\n\n**Tiny n:** {nn[0]} (Chennai) and {nn[1]} (Bengaluru) held-out night cells. "
        "Indicative only."
    )


@eval_block("eval-schemes")
def _eval_schemes(ctx: Context) -> str:
    names = sorted(
        {s for cid, _ in CITIES for s in (ev_city(ctx, cid, "schemes") or {})},
        key=lambda s: (not s.startswith("spatial"), s),
    )
    rows = []
    for s in names:

        def cell(cid: str, s: str = s, unseen: bool = False) -> str:
            day = ev_city(ctx, cid, "schemes", s, "day") or {}
            blk = (day.get("unseen_cells") or {}) if unseen else day
            reg = blk.get("regression") or {}
            other = ev_city(ctx, cid, "verdict", "other_schemes", s) or {}
            if s == primary_scheme(ctx):
                sel = selected(ctx, cid)
                low = ev_city(ctx, cid, "verdict", "regression_day", "lowest_rmse_model")
            else:
                sel = other.get("regression_day_simplest_not_worse")
                low = other.get("regression_day_lowest_rmse")
            if not reg:
                return EVAL_NA if not unseen or not blk else f"n {n(blk.get('n_cells'))}"
            parts = [
                f"mean {val((reg.get('global_mean') or {}).get('rmse'))}",
                f"GP {val((reg.get('gp_current') or {}).get('rmse'))}",
            ]
            if low and low in reg:
                parts.append(f"lowest `{low}` {val(reg[low].get('rmse'))}")
            if sel and sel in reg and sel != low:
                parts.append(f"selected `{sel}` {val(reg[sel].get('rmse'))}")
            return " · ".join(parts) + f" (n {n(blk.get('n_cells'))})"

        rows.append([f"`{s}`", *per_city(cell)])
        if any(ev_city(ctx, cid, "schemes", s, "day", "unseen_cells") for cid, _ in CITIES):
            rows.append(
                [
                    f"`{s}`, unseen cells only",
                    *per_city(lambda cid, s=s: cell(cid, s, unseen=True)),
                ]
            )
    return (
        table(["Scheme (day RMSE, dB)", "Chennai", "Bengaluru"], rows)
        + "\n\n*lowest* = lowest RMSE in that scheme; *selected* = simplest model not shown "
        "worse than it (shown only when different). *Unseen cells only*: held-out cells that no "
        "training track measured (track-based schemes); the other models of the unseen subset "
        "are in evaluation.json."
    )


def _cls_table(ctx: Context, cid: str, margin: str) -> str:
    scheme = primary_scheme(ctx)
    block = (
        ev_city(ctx, cid, "schemes", scheme, "day", "classification", f"margin_{margin}db") or {}
    )
    models = block.get("models") or {}
    order = sorted(
        models,
        key=lambda m: (
            {"flag_all": 0, "hdbscan": 1, "kde_exceed": 2}.get(m, 3),
            REG_ORDER.index(m[4:]) if m[4:] in REG_ORDER else 99,
            m,
        ),
    )
    rows = [
        [
            model_label(m),
            ci(models[m].get("f1")),
            ci(models[m].get("mcc")),
            val(models[m].get("balanced_accuracy")),
            val(models[m].get("precision")),
            val(models[m].get("recall")),
            val(models[m].get("auprc")) if "auprc" in models[m] else "—",
            n(models[m].get("n_flagged")),
        ]
        for m in order
    ]
    head = [
        "Model",
        "F1 (95% CI)",
        "MCC (95% CI)",
        "Bal. acc.",
        "Precision",
        "Recall",
        "AUPRC",
        "Flagged",
    ]
    return (
        table(head, rows) + f"\n\nBase rate (share of held-out cells ≥ {margin} dB over): "
        f"{ci(block.get('base_rate'), 3)}; {n(block.get('n_cells'))} cells; negatives (below "
        f"limit + {margin} dB): {n(block.get('n_negative'))} in "
        f"{n(block.get('n_groups_with_negative'))} bootstrap groups; bootstrap replicates "
        f"dropped for one-class truth: {n(block.get('n_bootstrap_reps_single_class'))}."
    )


@eval_block("eval-classification")
def _eval_classification(ctx: Context) -> str:
    out = []
    for cid, name in CITIES:
        out.append(f"**{name}, +3 dB**\n\n{_cls_table(ctx, cid, '3')}")
    return "\n\n".join(out)


@eval_block("eval-classification-0db")
def _eval_classification0(ctx: Context) -> str:
    out = []
    for cid, name in CITIES:
        out.append(f"**{name}, +0 dB**\n\n{_cls_table(ctx, cid, '0')}")
    return "\n\n".join(out)


@eval_block("eval-calibration")
def _eval_calibration(ctx: Context) -> str:
    scheme = primary_scheme(ctx)
    out = []
    for cid, name in CITIES:
        cal = ev_city(ctx, cid, "schemes", scheme, "day", "calibration") or {}
        rows = []
        for fam in sorted(
            cal,
            key=lambda f: (
                REG_ORDER.index(f.split("[")[0]) if f.split("[")[0] in REG_ORDER else 99,
                f,
            ),
        ):
            c = cal[fam]
            cov = c.get("coverage") or {}
            rows.append(
                [
                    f"`{fam}`",
                    val(cov.get("0.5")),
                    val(cov.get("0.8")),
                    ci(cov.get("0.9")),
                    val(cov.get("0.95")),
                    EVAL_NA
                    if (c.get("mean_width_db") or {}).get("0.9") is None
                    else f"{c['mean_width_db']['0.9']:.1f}",
                    ci(c.get("crps_db")),
                    " ".join(str(x) for x in c.get("pit_counts") or []),
                ]
            )
        head = [
            "Interval family",
            "50%",
            "80%",
            "90% (95% CI)",
            "95%",
            "90% width dB",
            "CRPS dB",
            "PIT counts (10 bins)",
        ]
        out.append(
            f"**{name}** (empirical coverage of nominal central intervals)\n\n{table(head, rows)}"
        )
    return "\n\n".join(out) + (
        "\n\n`[deployed]` = the σ the map masks on (latent + fitted white noise), here scored as "
        "a predictor of a new phone measurement; `[latent]` = latent field only (not a "
        "predictive for a measured cell); `[plus_alpha]` = σ² + the cell's α = 4 + 25/n_tracks, "
        "the noise the GP itself assumes for a measured cell: deployed σ² + α for `gp_current`, "
        "latent σ² + α for `gp_no_white` (which has no WhiteKernel); `[obs]` = predictive σ for "
        "a new measured cell (kriging: latent + nugget; LUR: residual variance plus intercept "
        "and ridge coefficient variance; LUR + kriging: residual-kriging σ only, ignoring LUR "
        "coefficient uncertainty). Lowest CRPS is compared over `[obs]`, `[plus_alpha]` and "
        "`gp_no_alpha[deployed]` only."
    )


@eval_block("eval-failures")
def _eval_failures(ctx: Context) -> str:
    out = []
    for cid, name in CITIES:
        fc = ev_city(ctx, cid, "failure_cases") or {}
        rows = [
            [
                f"{w['lat']:.3f}, {w['lon']:.3f}",
                f"{w['observed_db']:.1f}",
                f"{w['predicted_db']:.1f}",
                f"{w['error_db']:+.1f}",
                str(w["n_tracks"]),
                w["zone"],
            ]
            for w in fc.get("worst_cells") or []
        ]
        out.append(
            f"**{name}**, model `{fc.get('model')}`, scheme `{fc.get('scheme')}`\n\n"
            + table(
                ["Cell centre (lat, lon)", "Measured", "Predicted", "Error", "Tracks", "Zone"], rows
            )
        )
    return "\n\n".join(out)


@eval_block("eval-sparse")
def _eval_sparse(ctx: Context) -> str:
    out = []
    for cid, name in CITIES:
        sp = ev_city(ctx, cid, "sparse_data") or {}
        curve = sp.get("mean_over_repeats") or {}
        regs = (sp.get("models") or {}).get("regression") or []
        cls = sorted({m for v in curve.values() for m in (v.get("mcc") or {})})
        rows = []
        for frac in sorted(curve, key=float):
            v = curve[frac]
            rows.append(
                [
                    f"{100 * float(frac):.0f}%",
                    str(v.get("n_repeats")),
                    *[fmt_num((v.get("rmse") or {}).get(m), 2) for m in regs],
                    *[
                        f"{fmt_num((v.get('f1') or {}).get(m), 3)} / "
                        f"{fmt_num((v.get('mcc') or {}).get(m), 3)}"
                        for m in cls
                    ],
                ]
            )
        head = [
            "Tracks kept",
            "Repeats",
            *[f"RMSE `{m}`" for m in regs],
            *[f"F1 / MCC `{m}`" for m in cls],
        ]
        out.append(f"**{name}**\n\n{table(head, rows)}")
    return "\n\n".join(out) + (
        "\n\nMeans over repeats; tracks drawn without replacement (seeded). Exceedance "
        "columns are the pre-declared comparators: flag-all, HDBSCAN, the thresholded deployed GP "
        "and the thresholded regression-selected model."
    )


@eval_block("eval-verdict")
def _eval_verdict(ctx: Context) -> str:
    v = ctx.evaluation.get("verdict") or {}
    lines = [f"- {r}" for r in v.get("recommendation") or []]
    acts = v.get("actions") or []
    if acts:
        lines.append("")
        lines.append("**Actions (selected by fixed conditions on the verdict):**")
        lines.append("")
        lines += [f"- {a}" for a in acts]
    return "\n".join(lines) if lines else EVAL_NA


@eval_block("eval-verdict-line", inline=True)
def _eval_verdict_line(ctx: Context) -> str:
    per = dig(ctx.evaluation, "verdict", "per_city") or {}
    parts = []
    for cid, name in CITIES:
        p = per.get(cid) or {}
        hf = (
            "not claimed (insufficient negatives)"
            if p.get("exceedance_insufficient_negatives")
            else p.get("hdbscan_vs_flag_all_f1")
        )
        parts.append(
            f"{name}: lowest-RMSE level model `{p.get('level_lowest_rmse')}`, simplest model not "
            f"shown worse than it `{p.get('level_simplest_not_worse')}`; exceedance selection "
            f"`{p.get('exceedance_simplest_not_worse_3db')}`; HDBSCAN vs flag-all on F1 {hf}"
        )
    return "Verdict (spatial-block CV, pre-declared rules): " + "; ".join(parts)


@eval_block("readme-model-comparison")
def _readme_model_comparison(ctx: Context) -> str:
    scheme = primary_scheme(ctx)

    def reg(cid: str, m: str) -> str:
        return ci(ev_city(ctx, cid, "schemes", scheme, "day", "regression", m, "rmse"))

    def lowest(cid: str) -> str:
        v = ev_city(ctx, cid, "verdict", "regression_day") or {}
        b = v.get("lowest_rmse_model")
        return f"`{b}` {ci(v.get('lowest_rmse'))}" if b else EVAL_NA

    def sel(cid: str) -> str:
        v = ev_city(ctx, cid, "verdict", "regression_day") or {}
        b = v.get("simplest_not_worse")
        return f"`{b}` {ci(v.get('simplest_not_worse_rmse'))}" if b else EVAL_NA

    def vs_mean(cid: str) -> str:
        b = ev_city(ctx, cid, "verdict", "regression_day", "better_than_global_mean")
        if b is None:
            return EVAL_NA
        return ", ".join(f"`{m}`" for m in b) if b else "none"

    def cls(cid: str, m: str, metric: str) -> str:
        return ci(
            ev_city(
                ctx,
                cid,
                "schemes",
                scheme,
                "day",
                "classification",
                "margin_3db",
                "models",
                m,
                metric,
            ),
            3,
        )

    def sel_cls(cid: str) -> str:
        v = ev_city(ctx, cid, "verdict", "classification_day_3db") or {}
        b = v.get("simplest_not_worse")
        counts = (
            f" ({n(v.get('n_negative'))} negatives in {n(v.get('n_groups_with_negative'))} groups)"
        )
        if not b:
            return EVAL_NA
        if v.get("insufficient_negatives"):
            return f"{b}{counts}"
        return f"`{b}`{counts}"

    rows = [
        ["Day level RMSE, global mean (dB)", *per_city(lambda c: reg(c, "global_mean"))],
        ["Day level RMSE, deployed GP (dB)", *per_city(lambda c: reg(c, "gp_current"))],
        ["Day level, lowest-RMSE model (dB)", *per_city(lowest)],
        [
            "Day level, simplest model not shown worse than the lowest-RMSE model (dB)",
            *per_city(sel),
        ],
        ["Day level, models with lower RMSE than the global mean", *per_city(vs_mean)],
        ["Exceedance ≥ 3 dB, F1: flag every cell", *per_city(lambda c: cls(c, "flag_all", "f1"))],
        ["Exceedance ≥ 3 dB, F1: HDBSCAN hotspots", *per_city(lambda c: cls(c, "hdbscan", "f1"))],
        ["Exceedance ≥ 3 dB, MCC: HDBSCAN hotspots", *per_city(lambda c: cls(c, "hdbscan", "mcc"))],
        [
            "Exceedance, simplest model not shown worse than the highest-MCC model",
            *per_city(sel_cls),
        ],
    ]
    return table([f"Held-out cells, `{scheme}` (95% CI)", "Chennai", "Bengaluru"], rows)


@eval_block("eval-provenance")
def _eval_provenance(ctx: Context) -> str:
    prov = ctx.evaluation.get("provenance") or {}
    cfg = prov.get("config") or {}
    sha = dig(prov, "code_version", "git_sha") or "unknown"
    pkgs = ", ".join(f"{k} {v}" for k, v in sorted((prov.get("packages") or {}).items()))
    return (
        f"Provenance: code `{sha[:12]}`, Python {prov.get('python')}, {pkgs}. "
        f"{cfg.get('n_folds')} folds, {cfg.get('n_boot')} bootstrap replicates, seed "
        f"{cfg.get('seed')}, GP seed {cfg.get('gp_seed')}, sparse repeats "
        f"{cfg.get('sparse_repeats')}. {len(prov.get('snapshots') or {})} snapshot files, "
        f"sha256-verified against `data/snapshots/manifest.json`. Generated "
        f"{ctx.evaluation.get('generated_at')} in {ctx.evaluation.get('runtime_s')} s."
    )


# --- driver -----------------------------------------------------------------------------------


def render_text(text: str, ctx: Context) -> str:
    names = BEGIN.findall(text)
    matched = [m.group("name") for m in MARKER.finditer(text)]
    if names != matched:
        raise RenderError(f"unbalanced markers: BEGIN {names} vs matched {matched}")
    unknown = sorted(set(names) - BLOCKS.keys())
    if unknown:
        raise RenderError(f"unknown block(s): {', '.join(unknown)}")

    def sub(m: re.Match[str]) -> str:
        name = m.group("name")
        body = BLOCKS[name](ctx)
        body = body if name in INLINE else f"\n{body}\n"
        return f"{m.group(1)}{body}{m.group(4)}"

    return MARKER.sub(sub, text)


def _read(path: Path) -> tuple[str, str]:
    raw = path.read_bytes().decode("utf-8")
    eol = "\r\n" if "\r\n" in raw else "\n"
    return raw.replace("\r\n", "\n"), eol


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="fail on drift instead of writing")
    ap.add_argument("--root", type=Path, default=ROOT, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    root: Path = args.root
    ctx = Context.load(root)
    failed = False

    problems = verify_snapshots(root, ctx.manifest, ctx.results)
    problems += verify_bias_snapshots(ctx)
    for p in problems:
        print(f"snapshot: {p}", file=sys.stderr)
    if problems and args.check:
        failed = True
    elif not problems:
        print(f"snapshots: {len(manifest_hashes(ctx.manifest))} files match manifest.json")

    for rel in TARGETS:
        path = root / rel
        text, eol = _read(path)
        try:
            new = render_text(text, ctx)
        except RenderError as exc:
            print(f"{rel}: {exc}", file=sys.stderr)
            failed = True
            continue
        if new == text:
            print(f"{rel}: up to date")
        elif args.check:
            failed = True
            print(f"{rel}: generated blocks are stale; run python scripts/render_tables.py")
            sys.stdout.writelines(
                difflib.unified_diff(
                    text.splitlines(keepends=True),
                    new.splitlines(keepends=True),
                    f"a/{rel}",
                    f"b/{rel}",
                )
            )
        else:
            path.write_bytes(new.replace("\n", eol).encode("utf-8"))
            print(f"{rel}: updated")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
