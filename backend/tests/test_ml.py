from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd

from decibreath.legal import ZoneClass
from decibreath.ml import baseline, hotspots, interpolate
from decibreath.ml.metrics import internal_metrics, jaccard, precision_recall
from decibreath.ml.zoning import assign_zones
from decibreath.services.cases import CaseState, match_case


def _blobs(seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rows = []
    for cx, cy, day, night in ((0, 0, 75, 70), (5000, 5000, 52, 42)):
        for _ in range(40):
            rows.append(
                {
                    "x": cx + rng.normal(0, 200),
                    "y": cy + rng.normal(0, 200),
                    "level_day": day + rng.normal(0, 1),
                    "level_night": night + rng.normal(0, 1),
                    "variability": 8 + rng.normal(0, 1),
                    "zone": "residential",
                    "n_tracks": 3,
                    "n_days": 2,
                }
            )
    return pd.DataFrame(rows)


def test_hdbscan_finds_two_regimes_and_flags_only_the_loud_one() -> None:
    cells = _blobs()
    params = hotspots.HotspotParams()
    labels, prob = hotspots.cluster(hotspots.feature_matrix(cells, params), params)
    assert len(set(labels[labels >= 0])) == 2
    summary = hotspots.summarise(cells, labels, prob)
    flagged = summary[hotspots.is_hotspot(summary)]
    assert len(flagged) == 1  # the quiet regime (52/42 dB) is within residential limits
    assert flagged["laeq_night"].max() > 65


def test_internal_metrics_good_separation() -> None:
    cells = _blobs()
    params = hotspots.HotspotParams()
    feats = hotspots.feature_matrix(cells, params)
    labels, _ = hotspots.cluster(feats, params)
    m = internal_metrics(feats, labels)
    assert m["n_clusters"] == 2 and m["silhouette"] > 0.6


def test_threshold_baseline_regions_are_connected_components() -> None:
    cells = pd.DataFrame(
        {
            "i": [0, 1, 5, 9],
            "j": [0, 1, 5, 9],
            "zone": ["residential"] * 4,
            "laeq_day": [70, 70, 70, 40],
            "laeq_night": [np.nan] * 4,
        }
    )
    flags = baseline.flag_cells(cells)
    assert flags.tolist() == [True, True, True, False]
    labels = baseline.regions(cells, flags)
    assert labels[0] == labels[1] != labels[2] and labels[3] == -1


def test_gp_recovers_level_and_masks_far_away() -> None:
    rng = np.random.default_rng(1)
    x = rng.uniform(0, 2000, 60)
    y = rng.uniform(0, 2000, 60)
    level = 60 + x / 200 + rng.normal(0, 0.5, 60)
    surf = interpolate.fit(interpolate.Observations.crowd(x, y, level, np.full(60, 5.0)))
    mean, std = surf.predict(np.array([1000.0, 60000.0]), np.array([1000.0, 60000.0]))
    assert abs(mean[0] - 65) < 2.5
    assert std[0] < interpolate.MASK_STD_DB < std[1]


def test_zoning_silence_buffer_beats_landuse() -> None:
    from shapely.geometry import box

    z = assign_zones(
        np.array([50.0, 500.0, 5000.0]),
        np.array([0.0, 0.0, 0.0]),
        np.array([[0.0, 0.0]]),
        [(box(-1000, -1000, 1000, 1000), ZoneClass.commercial)],
    )
    assert z.zone == [ZoneClass.silence, ZoneClass.commercial, ZoneClass.residential]
    assert z.basis == ["silence-100m", "osm-landuse", "assumed"]


def test_metric_helpers() -> None:
    p = np.array([True, True, False])
    t = np.array([True, False, True])
    assert precision_recall(p, t)["precision"] == 0.5
    assert jaccard(p, t) == 1 / 3


def test_case_matching_rules() -> None:
    t = datetime(2025, 1, 1, tzinfo=UTC)
    case = CaseState(1, "traffic", 80.2, 13.0, t)
    assert match_case(80.2005, 13.0005, "traffic", t, [case]) is case  # ~75 m
    assert match_case(80.21, 13.0, "traffic", t, [case]) is None  # ~1 km
    assert match_case(80.2, 13.0, "construction", t, [case]) is None
    assert match_case(80.2, 13.0, "traffic", t + timedelta(days=8), [case]) is None
    assert case.absorb(80.2, 13.0, t, "u1") is False
    assert case.absorb(80.2, 13.0, t + timedelta(hours=2), "u1") is True
    assert case.count == 2
