"""The web process must not load the model-fitting stack (scikit-learn, pandas, hdbscan).

Each of those adds tens of MB per worker on a 512 MB instance; they belong to the pipeline CLI.
Checked in a fresh interpreter so other tests' imports cannot hide a regression.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HEAVY = ("sklearn", "pandas", "hdbscan")


def _loaded_after(statement: str) -> list[str]:
    code = (
        f"import json, sys\n{statement}\n"
        f"print(json.dumps(sorted(m for m in sys.modules if m.split('.')[0] in {HEAVY!r})))"
    )
    out = subprocess.run(  # noqa: S603 - fixed interpreter and code
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        cwd=Path(__file__).resolve().parent.parent,
        env={**os.environ, "ENV": "test"},
        timeout=120,
    )
    return list(json.loads(out.stdout.strip().splitlines()[-1]))


def test_web_app_import_does_not_load_ml_stack() -> None:
    assert _loaded_after("import decibreath.main") == []


def test_raster_helpers_are_still_importable_from_interpolate() -> None:
    from decibreath.ml import raster

    # Old import path keeps working (without importing interpolate here: sklearn may be absent).
    source = (Path(raster.__file__).parent / "interpolate.py").read_text(encoding="utf-8")
    assert "from decibreath.ml.raster import MASK_STD_DB, Raster, sample_raster" in source


def test_sample_raster_nearest_node_and_mask() -> None:
    from decibreath.ml.raster import Raster, sample_raster

    r: Raster = {
        "bbox": [80.0, 13.0, 80.01, 13.01],
        "nx": 2,
        "ny": 2,
        "step_deg": 0.01,
        "values": [600, None, 650, 700],
        "std": [20, 50, 30, 40],
        "mask_std_db": 4.5,
        "prior_mean_db": 60.0,
        "kernel": "k",
        "n_train": 4,
    }
    assert sample_raster(r, 80.0, 13.0) == (60.0, 2.0)
    assert sample_raster(r, 80.01, 13.0) == (None, 5.0)  # masked: level unknown, std kept
    assert sample_raster(r, 80.0, 13.01) == (65.0, 3.0)
    assert sample_raster(r, 81.0, 13.0) == (None, None)  # outside the raster


def test_places_fold_matches_registry_fold() -> None:
    pytest.importorskip("pandas")
    from decibreath.api.routes.places import fold as web_fold
    from decibreath.india.registry import fold as registry_fold

    for s in (
        "Bengaluru",
        "Thiruvananthapuram",
        "Tiruchirāppalli",
        "ÉCOLE Ñandú",
        "Ahilyanagar",
        "",
    ):
        assert web_fold(s) == registry_fold(s)
