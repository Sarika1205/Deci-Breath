"""scripts/render_tables.py: pure tests, no database (no db/client fixtures)."""

import hashlib
import importlib.util
import json
import shutil
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "render_tables.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("render_tables", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["render_tables"] = module  # dataclasses resolve annotations through sys.modules
    spec.loader.exec_module(module)
    return module


rt = _load()

RESULTS_OLD = {
    "generated_at": "2026-01-01T00:00:00+00:00",
    "cities": {
        "chennai": {
            "internal": {"n_clusters": 7, "silhouette": 0.55},
            "temporal_holdout": {
                "test_cells": 10,
                "base_rate_exceeding": 0.9,
                "clustering": {"precision": 1.0, "recall": 0.2, "f1": 0.333, "n": 10},
                "threshold": {"precision": 1.0, "recall": 0.1, "f1": 0.182, "n": 10},
                "clustering_on_unseen_cells": {"precision": 1.0, "recall": 0.1, "f1": 0.2, "n": 8},
                "threshold_on_unseen_cells": {"precision": 0.0, "recall": 0.0, "f1": 0.0, "n": 8},
            },
        }
    },
    "nyc311_case_replay": {"complaints": 10, "cases": 4, "naive_exact_address_cases": 6},
}

DOC = (
    "# Doc\n\n"
    "Intro.\n\n"
    "<!-- BEGIN:results:holdout --><!-- END:results:holdout -->\n\n"
    "Inline: <!-- BEGIN:results:nyc-summary -->stale<!-- END:results:nyc-summary -->.\n\n"
    "<!-- BEGIN:results:crowd-picture --><!-- END:results:crowd-picture -->\n\n"
    "<!-- BEGIN:results:provenance --><!-- END:results:provenance -->\n"
)


def _ctx(results: dict, manifest: dict | None = None) -> object:
    return rt.Context(root=REPO, results=results, manifest=manifest or {})


def test_pending_fields_render_as_pending_not_numbers() -> None:
    out = rt.render_text(DOC, _ctx(RESULTS_OLD))
    assert rt.PENDING in out  # headline, provenance, unseen flag-all are absent
    assert "Provenance (code version" in out
    # flag-all F1 is derived exactly from the base rate b: 2b / (1 + b)
    assert f"{2 * 0.9 / 1.9:.3f}†" in out
    assert "10 complaints → 4 cases" in out
    assert "stale" not in out


def test_new_fields_are_used_when_present() -> None:
    results = json.loads(json.dumps(RESULTS_OLD))
    th = results["cities"]["chennai"]["temporal_holdout"]
    th["flag_all"] = {"precision": 0.9, "recall": 1.0, "f1": 0.947, "n": 10}
    results["cities"]["chennai"]["headline"] = {
        "n_cells_measured": 12,
        "day": {"n_measured_cells": 10, "n_over_limit": 9, "n_imputed_cells": 2},
        "night": {"n_measured_cells": 3, "n_over_limit": 2, "n_imputed_cells": 9},
        "n_hotspots": 5,
    }
    out = rt.render_text(DOC, _ctx(results))
    assert "0.947 |" in out
    assert "0.947†" not in out
    assert "9 of 10 (90%)" in out
    assert "2 of 3 (67%)" in out


def test_render_is_idempotent_on_repo_docs() -> None:
    ctx = rt.Context.load(REPO)
    for rel in rt.TARGETS:
        text, _ = rt._read(REPO / rel)
        once = rt.render_text(text, ctx)
        assert rt.render_text(once, ctx) == once
        assert once == text, f"{rel} is out of date: run python scripts/render_tables.py"


def test_unknown_and_unbalanced_markers_fail() -> None:
    with pytest.raises(rt.RenderError):
        rt.render_text("<!-- BEGIN:results:nope --><!-- END:results:nope -->", _ctx(RESULTS_OLD))
    with pytest.raises(rt.RenderError):
        rt.render_text("<!-- BEGIN:results:holdout --> no end", _ctx(RESULTS_OLD))


def _tmp_repo(tmp_path: Path) -> Path:
    (tmp_path / "docs").mkdir()
    (tmp_path / "data" / "validation").mkdir(parents=True)
    snap = tmp_path / "data" / "snapshots"
    snap.mkdir()
    (tmp_path / "data" / "validation" / "results.json").write_text(
        json.dumps(RESULTS_OLD), encoding="utf-8"
    )
    data = b"time,track\r\n"
    (snap / "nyc311_noise_sample.csv.gz").write_bytes(data)
    manifest = {"nyc311": {"sha256": hashlib.sha256(data).hexdigest()}}
    (snap / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (tmp_path / "README.md").write_text(DOC, encoding="utf-8")
    shutil.copyfile(tmp_path / "README.md", tmp_path / "docs" / "case-study.md")
    shutil.copyfile(tmp_path / "README.md", tmp_path / "docs" / "selection-bias.md")
    return tmp_path


def test_check_detects_drift_and_write_fixes_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _tmp_repo(tmp_path)
    assert rt.main(["--check", "--root", str(root)]) == 1
    assert "+++ b/README.md" in capsys.readouterr().out
    assert rt.main(["--root", str(root)]) == 0
    assert rt.main(["--check", "--root", str(root)]) == 0
    # hand-editing a generated number is drift
    readme = root / "README.md"
    readme.write_text(readme.read_text(encoding="utf-8").replace("0.333", "0.999"), "utf-8")
    assert rt.main(["--check", "--root", str(root)]) == 1


def test_check_detects_snapshot_hash_mismatch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _tmp_repo(tmp_path)
    assert rt.main(["--root", str(root)]) == 0
    (root / "data" / "snapshots" / "nyc311_noise_sample.csv.gz").write_bytes(b"time,track\n")
    assert rt.main(["--check", "--root", str(root)]) == 1
    assert "sha256" in capsys.readouterr().err


def test_check_flags_unhashed_snapshot(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _tmp_repo(tmp_path)
    assert rt.main(["--root", str(root)]) == 0
    (root / "data" / "snapshots" / "extra.csv").write_text("x\n", encoding="utf-8")
    assert rt.main(["--check", "--root", str(root)]) == 1
    assert "not hashed" in capsys.readouterr().err


def test_preserves_crlf_line_endings(tmp_path: Path) -> None:
    root = _tmp_repo(tmp_path)
    readme = root / "README.md"
    readme.write_bytes(DOC.replace("\n", "\r\n").encode("utf-8"))
    assert rt.main(["--root", str(root)]) == 0
    raw = readme.read_bytes()
    assert b"\r\n" in raw
    assert b"\n" not in raw.replace(b"\r\n", b"")


# --- selection bias blocks ------------------------------------------------------------------------


def test_bias_blocks_render_pending_without_selection_bias_json() -> None:
    ctx = _ctx(RESULTS_OLD)
    for name in ("bias-headline", "bias-estimates", "bias-support", "bias-calibration"):
        assert rt.BLOCKS[name](ctx) == rt.BIAS_PENDING


def test_bias_null_estimates_read_not_estimable() -> None:
    assert rt.est({"estimate": None, "ci95": [None, None]}) == rt.NOT_ESTIMABLE
    assert rt.span([None, None]) == rt.NOT_ESTIMABLE
    assert rt.span([0.8, 0.9]) == "80.0% – 90.0%"
    assert rt.pct(None, rt.NOT_ESTIMABLE) == rt.NOT_ESTIMABLE


def test_bias_headline_carries_the_framing_and_caveats() -> None:
    ctx = rt.Context.load(REPO)
    if ctx.bias is None:
        pytest.skip("selection_bias.json not generated")
    out = rt.BLOCKS["bias-headline"](ctx)
    assert "Reweighted to the city" not in out
    assert rt.REWEIGHTED in out
    assert rt.BOUNDS_LABEL in out
    assert "likely upper bounds" in out
    assert "cannot exclude every cell being over" in out
    assert "single short phone pass" in out
    d = ctx.bias["cities"]["chennai"]["estimates"]["day"]
    assert f"{d['naive']['n_not_over']} of {d['n_sampled_cells']}" in out
    k = ctx.bias["method"]["min_sampled_cells_per_stratum"]
    assert f"< {k} sampled cells (unestimable)" in out
