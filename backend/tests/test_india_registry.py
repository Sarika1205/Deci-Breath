"""India registry builder: cleaning reuse, aggregation, places, tiers, determinism, --check."""

import json
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from test_india_fixture import OVERRIDES, RULES, build_fixture, make_zip

from decibreath.india import build, registry
from decibreath.ml import aggregate as city_aggregate
from decibreath.ml.grid import MetricGrid


def _places(out: Path) -> dict[str, dict]:
    doc = json.loads((out / "places.json").read_text("utf-8"))
    return {p["id"]: p for p in doc["places"]}


def test_builds_places_tiers_and_cells(tmp_path: Path) -> None:
    out = build_fixture(tmp_path)
    places = _places(out)
    assert sorted(places) == ["alpha-otherland", "alpha-testland", "metro"]

    alpha = places["alpha-testland"]
    assert alpha["name"] == "Álpha Town"
    assert alpha["state"] == "Test State"
    assert alpha["aliases"][0] == "Alpha"  # export name is kept as an alias
    assert alpha["kind"] == "district"
    assert alpha["tier"] == "modelled"
    assert alpha["stats"]["tracks"] == 10
    assert alpha["stats"]["points"] == 120
    assert alpha["stats"]["date_range"] == ["2024-01-01", "2024-02-01"]
    assert alpha["utm_epsg"] == 32644
    w, s, e, n = alpha["bbox"]
    assert w < 80.20 < e and s < 13.00 < n

    metro = places["metro"]
    assert metro["kind"] == "metro"
    assert metro["sources"] == ["Testland_Beta", "Testland_Gamma"]  # missing district ignored
    assert metro["tier"] == "measured"
    assert metro["utm_epsg"] == 32643
    assert metro["cells_by_band"]["night"] >= 1

    assert places["alpha-otherland"]["tier"] == "sparse"
    assert places["alpha-otherland"]["stats"]["publishable_cells"] == 1

    source = json.loads((out / "SOURCE.json").read_text("utf-8"))
    assert source["licence"] == "ODbL-1.0"
    assert "Université Gustave Eiffel" in source["attribution"]
    assert source["summary"]["tiers"] == {"measured": 1, "modelled": 1, "sparse": 1}
    assert [e["id"] for e in source["summary"]["excluded_no_clean_data"]] == ["junk"]
    dropped = source["summary"]["dropped"]
    assert dropped["poor_gps"] >= 12 + 12  # track 300 and all of Junk
    assert dropped["in_vehicle_speed"] == 12
    assert dropped["short_track"] == 4
    assert dropped["duplicate"] == 1
    assert dropped["bad_time"] == 1
    assert dropped["no_geometry"] == 1

    cells = json.loads((out / "cells" / "alpha-testland.json").read_text("utf-8"))
    assert cells["columns"] == list(registry.CELL_COLUMNS)
    assert len(cells["rows"]) == alpha["stats"]["publishable_cells"]
    for lon, lat, day, night, nd, nn in cells["rows"]:
        assert round(lon, 5) == lon and round(lat, 5) == lat
        assert (day is None) == (nd == 0) and (night is None) == (nn == 0)
    # the first row of cells has both night tracks, 10 dB louder than the day tracks
    both = [r for r in cells["rows"] if r[3] is not None and r[2] is not None]
    assert both and all(r[3] > r[2] for r in both)


def test_output_is_byte_for_byte_deterministic(tmp_path: Path) -> None:
    a = build_fixture(tmp_path / "a")
    b = build_fixture(tmp_path / "b")
    files_a = sorted(p.relative_to(a).as_posix() for p in a.rglob("*") if p.is_file())
    files_b = sorted(p.relative_to(b).as_posix() for p in b.rglob("*") if p.is_file())
    assert files_a == files_b
    for rel in files_a:
        assert (a / rel).read_bytes() == (b / rel).read_bytes(), rel
    # artifacts carry no line breaks, so Git end-of-line conversion cannot alter them
    assert b"\n" not in (a / "places.json").read_bytes()


def test_rebuild_removes_stale_cells(tmp_path: Path) -> None:
    out = build_fixture(tmp_path)
    (out / "cells" / "gone.json").write_text("{}")
    build_fixture(tmp_path)
    assert not (out / "cells" / "gone.json").exists()


def test_check_passes_and_detects_tampering(tmp_path: Path) -> None:
    out = build_fixture(tmp_path)
    zip_path = tmp_path / "India.zip"
    assert build.check(out, zip_path) == []
    assert build.main(["--check", "--out", str(out)]) == 0

    (out / "cells" / "extra.json").write_text("{}")
    assert "unlisted cells/extra.json" in build.check(out)
    (out / "cells" / "extra.json").unlink()

    p = out / "cells" / "metro.json"
    p.write_bytes(p.read_bytes().replace(b"metro", b"metr0"))
    assert build.check(out) == ["sha256 mismatch cells/metro.json"]
    assert build.main(["--check", "--out", str(out)]) == 1

    other = tmp_path / "other.zip"
    other.write_bytes(b"not the zip")
    out2 = build_fixture(tmp_path / "again")
    assert "zip sha256 differs from SOURCE.json" in build.check(out2, other)
    assert build.check(tmp_path / "nowhere")[0].startswith("SOURCE.json unreadable")


def test_check_detects_inconsistent_places(tmp_path: Path) -> None:
    out = build_fixture(tmp_path)
    source = json.loads((out / "SOURCE.json").read_text("utf-8"))
    doc = json.loads((out / "places.json").read_text("utf-8"))
    doc["places"][0]["stats"]["publishable_cells"] += 1
    doc["snapshot"]["sha256"] = "0" * 64
    data = build.dumps(doc)
    (out / "places.json").write_bytes(data)
    source["artifacts"]["places.json"] = build.hashlib.sha256(data).hexdigest()
    (out / "SOURCE.json").write_text(json.dumps(source), "utf-8")
    problems = build.check(out)
    assert "places.json snapshot sha256 differs from SOURCE.json" in problems
    assert any("row count differs" in p for p in problems)


def test_cli_build(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    zip_path = make_zip(tmp_path / "India.zip")
    out = tmp_path / "india"
    assert build.main(["--zip", str(zip_path), "--out", str(out), "--code-sha", "abc"]) == 0
    source = json.loads((out / "SOURCE.json").read_text("utf-8"))
    assert source["code_sha"] == "abc"
    assert source["bytes"] == zip_path.stat().st_size
    assert source["retrieved_at"].endswith("+00:00")
    assert '"places"' in capsys.readouterr().out
    with pytest.raises(SystemExit):
        build.main(["--out", str(out)])  # --zip missing
    assert build.main(["--zip", str(zip_path), "--out", str(out), "--only", "junk"]) == 0


def test_vectorised_aggregation_matches_city_pipeline() -> None:
    rng = np.random.default_rng(7)
    n = 3000
    t = pd.Timestamp("2024-01-01", tz=registry.TZ) + pd.to_timedelta(
        rng.integers(0, 3 * 86400, n), unit="s"
    )
    pts = pd.DataFrame(
        {
            "lon": 80.2 + rng.random(n) * 0.01,
            "lat": 13.0 + rng.random(n) * 0.01,
            "t": t,
            "laeq": 50 + rng.random(n) * 30,
            "track": rng.integers(0, 40, n).astype(str),
        }
    )
    grid = MetricGrid(32644)
    ours = registry.aggregate(pts, grid).set_index(["i", "j"]).sort_index()
    theirs = city_aggregate.aggregate_cells(city_aggregate.prepare_points(pts, grid), grid)
    theirs = theirs.set_index(["i", "j"]).sort_index()
    assert list(ours.index) == list(theirs.index)
    for band in ("day", "night"):
        np.testing.assert_allclose(
            ours[f"laeq_{band}"].to_numpy(), theirs[f"laeq_{band}"].to_numpy(), atol=1e-9
        )
        assert (ours[f"n_tracks_{band}"] == theirs[f"tracks_{band}"]).all()
    assert (ours["n_tracks"] == theirs["n_tracks"]).all()
    assert ours["publishable"].all()


def test_publishability_rule() -> None:
    assert registry.is_publishable(5, 0)  # public tracks only
    assert registry.is_publishable(3, 1)  # mixed
    assert not registry.is_publishable(2, 2)  # only two private contributors
    assert registry.is_publishable(3, 3)


def test_publishability_constant_matches_city_pipeline() -> None:
    pytest.importorskip("sklearn", exc_type=ImportError)
    from decibreath.ml import pipeline

    assert registry.MIN_PRIVATE_CONTRIBUTORS == pipeline.MIN_PRIVATE_CONTRIBUTORS


def test_tiers() -> None:
    rules = registry.load_rules()
    assert registry.tier_for(100, 300, rules) == "modelled"
    assert registry.tier_for(99, 5000, rules) == "measured"
    assert registry.tier_for(500, 299, rules) == "measured"
    assert registry.tier_for(5, 20, rules) == "measured"
    assert registry.tier_for(4, 20, rules) == "sparse"
    assert registry.tier_for(500, 19, rules) == "sparse"
    assert registry.tier_for(1, 1, rules) == "sparse"
    assert registry.tier_for(0, 0, rules) is None


def test_utm_zone_from_longitude() -> None:
    assert registry.utm_epsg_for(80.27, 13.08) == 32644  # Chennai, as in decibreath.cities
    assert registry.utm_epsg_for(77.59, 12.97) == 32643  # Bengaluru
    assert registry.utm_epsg_for(72.88, 19.07) == 32643  # Mumbai
    assert registry.utm_epsg_for(91.7, 26.1) == 32646  # Guwahati
    assert registry.utm_epsg_for(-70.0, -33.0) == 32719


def test_plan_places_ids_and_merges() -> None:
    keys = ["Testland_Alpha", "Otherland_Alpha", "Testland_Beta", "Testland_Ünïcode Town"]
    plan = {p.id: p for p in registry.plan_places(keys, OVERRIDES)}
    assert sorted(plan) == ["alpha-otherland", "alpha-testland", "metro", "unicode-town"]
    assert plan["metro"].sources == ["Testland_Beta"]
    assert plan["unicode-town"].state == "Test State"
    assert plan["alpha-otherland"].state == "Otherland"

    long = {"places": {"Testland_Alpha": {"id": "x" * 33}}}
    with pytest.raises(ValueError, match="unique slugs"):
        registry.plan_places(["Testland_Alpha"], long)
    clash = {"places": {"Testland_Alpha": {"id": "beta"}}}
    with pytest.raises(ValueError, match="dupes=\\['beta'\\]"):
        registry.plan_places(["Testland_Alpha", "Testland_Beta"], clash)


def test_committed_overrides_are_valid() -> None:
    """Every curated key resolves, and the real district list plans to unique short ids."""
    overrides = registry.load_overrides()
    repo = Path(__file__).resolve().parents[2]
    places = json.loads((repo / "data" / "india" / "places.json").read_text("utf-8"))["places"]
    districts = sorted({s for p in places for s in p["sources"]})
    plan = registry.plan_places(districts, overrides)
    assert len(plan) == len(places)
    assert all(len(p.id) <= registry.MAX_ID_LEN for p in plan)
    assert registry.load_rules()["cell_m"] == 150


def test_committed_artifacts_check_clean() -> None:
    repo = Path(__file__).resolve().parents[2]
    assert build.check(repo / "data" / "india") == []


def test_read_member_tolerates_malformed_values(tmp_path: Path) -> None:
    feats = [
        {"geometry": {"coordinates": [80.2, 13.0]}, "properties": {"pk_track": 1}},
        {"geometry": {"coordinates": "x"}, "properties": {}},
        {"geometry": {"coordinates": ["a", 13.0]}, "properties": {"noise_level": "loud"}},
    ]
    p = tmp_path / "z.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("India_A_B.points.geojson", json.dumps({"features": feats}))
    with zipfile.ZipFile(p) as z:
        df, no_geom = registry.read_member(z, "India_A_B.points.geojson")
    assert no_geom == 1
    assert len(df) == 2
    assert df["lon"].isna().sum() == 1 and df["laeq"].isna().all()
    cleaned = registry.clean_points([df], no_geom)
    assert cleaned.points.empty
    assert cleaned.dropped["bad_coordinates"] == 1
    assert registry.clean_points([], 0).points.empty


def test_fold_and_slugify() -> None:
    assert registry.fold("Bengalūru") == "bengaluru"
    assert registry.slugify("Y.S.R.") == "y-s-r"
    assert registry.district_key("India_Tamil Nadu_Chennai.points.geojson") == "Tamil Nadu_Chennai"
    assert RULES["cell_m"] == 150
