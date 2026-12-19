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
    shutil.copyfile(tmp_path / "README.md", tmp_path / "docs" / "evaluation.md")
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


# --- M3 evaluation blocks -----------------------------------------------------------------------

EVAL_DOC = (
    "<!-- BEGIN:results:readme-model-comparison --><!-- END:results:readme-model-comparison -->\n"
    "Line: <!-- BEGIN:results:eval-verdict-line -->x<!-- END:results:eval-verdict-line -->\n"
    + "".join(
        f"<!-- BEGIN:results:{b} --><!-- END:results:{b} -->\n"
        for b in (
            "eval-data",
            "eval-reproduction",
            "eval-regression",
            "eval-night",
            "eval-schemes",
            "eval-classification",
            "eval-classification-0db",
            "eval-calibration",
            "eval-failures",
            "eval-sparse",
            "eval-verdict",
            "eval-provenance",
        )
    )
)


def _ci(v: float, lo: float, hi: float) -> dict:
    return {"value": v, "ci95": [lo, hi], "n_reps": 100}


def _evaluation() -> dict:
    reg = {
        m: {"rmse": _ci(9.0 + i / 10, 8.0, 10.0), "mae": _ci(7.0, 6, 8), "bias": _ci(0.1, -1, 1)}
        for i, m in enumerate(rt.REG_ORDER)
    }
    models = {
        "flag_all": {"f1": _ci(0.97, 0.95, 0.99), "mcc": _ci(0.0, 0, 0), "n_flagged": 10},
        "hdbscan": {"f1": _ci(0.25, 0.1, 0.4), "mcc": _ci(0.05, 0, 0.1), "n_flagged": 2},
        "thr_idw": {
            "f1": _ci(0.9, 0.8, 0.95),
            "mcc": _ci(0.3, 0.1, 0.5),
            "auprc": _ci(0.98, 0.9, 1),
            "precision": {"value": None, "ci95": [None, None]},
            "n_flagged": 8,
        },
    }
    cls = {
        "base_rate": _ci(0.941, 0.9, 0.97),
        "n_cells": 10,
        "n_negative": 4,
        "n_groups_with_negative": 3,
        "n_bootstrap_reps_single_class": 7,
        "models": models,
    }
    day = {
        "n_cells": 10,
        "n_folds_scored": 10,
        "fallback_folds": {"gp_current": 0, "gp_no_alpha": 2, "gp_no_white": 0},
        "variogram_fits": {
            "kriging": {
                "n_folds": 10,
                "not_fitted": 1,
                "any_parameter_at_bound": 3,
                "at_bound": {"nugget_lower": 3},
            }
        },
        "hdbscan_failed_folds": 0,
        "regression": reg,
        "classification": {"margin_3db": cls, "margin_0db": cls},
        "calibration": {
            "gp_current[deployed]": {
                "coverage": {k: _ci(0.7, 0.6, 0.8) for k in ("0.5", "0.8", "0.9", "0.95")},
                "mean_width_db": {"0.9": 12.3},
                "crps_db": _ci(4.2, 3.9, 4.6),
                "pit_counts": [5, 1, 1, 1, 1, 1, 1, 1, 1, 5],
            }
        },
    }
    city = {
        "data": {
            "n_cells_day": 10,
            "n_cells_night": 2,
            "n_tracks": 4,
            "osm_layers": {"pois": True},
        },
        "reproduction_check": {
            "computed": {"n_cells_measured": 12, "day": {}, "night": {}},
            "matches": True,
        },
        "schemes": {
            "spatial_block_1000m": {"day": day, "night": {"n_cells": 2, "regression": reg}},
            "track_group_kfold": {
                "day": {
                    "n_cells": 8,
                    "regression": reg,
                    "unseen_cells": {"n_cells": 3, "regression": reg},
                }
            },
        },
        "verdict": {
            "scheme": "spatial_block_1000m",
            "regression_day": {
                "simplest_not_worse": "idw",
                "simplest_not_worse_rmse": _ci(9.1, 8.0, 10.0),
                "lowest_rmse_model": "global_mean",
                "lowest_rmse": _ci(9.0, 8.0, 10.0),
                "better_than_global_mean": [],
            },
            "classification_day_3db": {
                "simplest_not_worse": "insufficient negatives",
                "insufficient_negatives": True,
                "n_negative": 4,
                "n_groups_with_negative": 3,
            },
            "other_schemes": {
                "track_group_kfold": {
                    "regression_day_simplest_not_worse": "global_mean",
                    "regression_day_lowest_rmse": "idw",
                }
            },
        },
        "failure_cases": {
            "model": "idw",
            "scheme": "spatial_block_1000m",
            "worst_cells": [
                {
                    "lat": 13.0,
                    "lon": 80.2,
                    "observed_db": 50.0,
                    "predicted_db": 70.0,
                    "error_db": 20.0,
                    "n_tracks": 1,
                    "zone": "residential",
                }
            ],
        },
        "sparse_data": {
            "models": {"regression": ["idw"]},
            "mean_over_repeats": {
                "0.5": {
                    "n_repeats": 3,
                    "rmse": {"idw": 10.5},
                    "f1": {"hdbscan": 0.2, "thr_idw": 0.9},
                    "mcc": {"hdbscan": 0.01, "thr_idw": None},  # undefined MCC → n/a
                }
            },
        },
    }
    return {
        "generated_at": "2026-12-20T00:00:00+00:00",
        "runtime_s": 1.0,
        "provenance": {
            "code_version": {"git_sha": "abcdef1234567890"},
            "packages": {},
            "config": {"n_boot": 1000},
        },
        "cities": {"chennai": city, "bengaluru": city},
        "verdict": {
            "per_city": {
                "chennai": {
                    "level_simplest_not_worse": "idw",
                    "level_lowest_rmse": "global_mean",
                    "exceedance_simplest_not_worse_3db": "insufficient negatives",
                    "exceedance_insufficient_negatives": True,
                    "hdbscan_vs_flag_all_f1": "worse",
                }
            },
            "recommendation": ["Chennai: a recommendation."],
            "actions": ["An action."],
        },
    }


def test_eval_blocks_pending_without_evaluation_json() -> None:
    out = rt.render_text(EVAL_DOC, _ctx(RESULTS_OLD))
    assert out.count("evaluation.json has not been generated") == 13
    assert f"Line: <!-- BEGIN:results:eval-verdict-line -->{rt.PENDING}<" in out


def test_eval_blocks_render_from_evaluation_json() -> None:
    ctx = rt.Context(root=REPO, results=RESULTS_OLD, manifest={}, evaluation=_evaluation())
    out = rt.render_text(EVAL_DOC, ctx)
    assert "not been generated" not in out
    assert "| Day level RMSE, deployed GP (dB) | 9.80 (8.00–10.00) | 9.80 (8.00–10.00) |" in out
    assert "`idw` 9.10 (8.00–10.00)" in out  # selected model with its CI
    assert "`global_mean` 9.00 (8.00–10.00)" in out  # lowest-RMSE model always next to it
    assert "best" not in out.lower().replace("best any model", "")
    assert "| Day level, models with lower RMSE than the global mean | none | none |" in out
    assert "insufficient negatives (4 negatives in 3 groups)" in out
    assert "negatives (below limit + 3 dB): 4 in 3 bootstrap groups" in out
    assert "dropped for one-class truth: 7" in out
    assert "`gp_no_alpha` 2" in out and "`kriging` 3 on a bound (nugget_lower 3)" in out
    assert "| `track_group_kfold`, unseen cells only |" in out
    assert "lowest `idw` 9.10 · selected `global_mean` 9.00 (n 3)" in out
    assert "deployed σ² + α for `gp_current`" in out and "latent σ² + α for `gp_no_white`" in out
    assert "HDBSCAN vs flag-all on F1 not claimed (insufficient negatives)" in out
    assert "0.250 (0.100–0.400)" in out  # HDBSCAN F1 with its CI
    assert "| Threshold on IDW (k = 8, power 2) | 0.90 (0.80–0.95) | 0.30 (0.10–0.50) |" in out
    assert "| n/a |" in out  # undefined precision is not shown as 0
    assert "0.941 (0.900–0.970)" in out
    assert "| 13.000, 80.200 | 50.0 | 70.0 | +20.0 | 1 | residential |" in out
    assert "| 50% | 3 | 10.50 | 0.200 / 0.010 | 0.900 / n/a |" in out
    assert "- An action." in out
    assert "code `abcdef123456`" in out
    assert "simplest model not shown worse than it `idw`" in out
    assert rt.render_text(out, ctx) == out
