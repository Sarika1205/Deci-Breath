"""NAQI: band edges for every pollutant, the minimum-pollutant rule and the rolling averages."""

import math

import numpy as np
import pytest

from decibreath.air import naqi

# (pollutant, concentration, expected sub-index) at every CPCB band edge.
EDGES = [
    ("pm25", 0, 0),
    ("pm25", 30, 50),
    ("pm25", 60, 100),
    ("pm25", 90, 200),
    ("pm25", 120, 300),
    ("pm25", 250, 400),
    ("pm10", 50, 50),
    ("pm10", 100, 100),
    ("pm10", 250, 200),
    ("pm10", 350, 300),
    ("pm10", 430, 400),
    ("no2", 40, 50),
    ("no2", 80, 100),
    ("no2", 180, 200),
    ("no2", 280, 300),
    ("no2", 400, 400),
    ("o3", 50, 50),
    ("o3", 100, 100),
    ("o3", 168, 200),
    ("o3", 208, 300),
    ("o3", 748, 400),
    ("co", 1.0, 50),
    ("co", 2.0, 100),
    ("co", 10, 200),
    ("co", 17, 300),
    ("co", 34, 400),
    ("so2", 40, 50),
    ("so2", 80, 100),
    ("so2", 380, 200),
    ("so2", 800, 300),
    ("so2", 1600, 400),
    ("nh3", 200, 50),
    ("nh3", 400, 100),
    ("nh3", 800, 200),
    ("nh3", 1200, 300),
    ("nh3", 1800, 400),
]


@pytest.mark.parametrize(("pollutant", "conc", "expected"), EDGES)
def test_band_edges(pollutant: str, conc: float, expected: float) -> None:
    assert naqi.sub_index(pollutant, conc) == pytest.approx(expected)


def test_interpolation_is_continuous_across_the_integer_gap() -> None:
    # CPCB writes 0-30 and 31-60; we join the bands at 30 (no holes, no jumps).
    assert naqi.sub_index("pm25", 30.5) == pytest.approx(50 + 0.5 * 50 / 30)
    assert naqi.sub_index("pm25", 31) == pytest.approx(50 + 50 / 30)
    assert naqi.sub_index("pm25", 45) == pytest.approx(75)
    assert naqi.sub_index("pm10", 300) == pytest.approx(250)


def test_severe_band_continues_the_very_poor_slope_and_caps_at_500() -> None:
    assert naqi.sub_index("pm25", 315) == pytest.approx(450)
    assert naqi.sub_index("pm25", 380) == pytest.approx(500)
    assert naqi.sub_index("pm25", 2000) == 500
    assert naqi.sub_index("pm10", 470) == pytest.approx(450)
    assert naqi.sub_index("co", 51) == pytest.approx(500)


def test_missing_and_negative_values() -> None:
    assert naqi.sub_index("pm25", None) is None
    assert naqi.sub_index("pm25", math.nan) is None
    assert naqi.sub_index("pm25", -3) == 0


@pytest.mark.parametrize(
    ("index", "key"),
    [
        (0, "good"),
        (50, "good"),
        (50.4, "good"),
        (50.5, "satisfactory"),
        (51, "satisfactory"),
        (100, "satisfactory"),
        (101, "moderate"),
        (200, "moderate"),
        (201, "poor"),
        (300, "poor"),
        (301, "very_poor"),
        (400, "very_poor"),
        (401, "severe"),
        (500, "severe"),
    ],
)
def test_categories(index: float, key: str) -> None:
    assert naqi.category(index).key == key


def test_category_colours_match_cpcb() -> None:
    assert [c.colour for c in naqi.CATEGORIES] == [
        "#00B050",
        "#92D050",
        "#FFFF00",
        "#FF9900",
        "#FF0000",
        "#C00000",
    ]
    assert all(c.label and c.health for c in naqi.CATEGORIES)


def test_overall_is_max_with_prominent_pollutant() -> None:
    r = naqi.overall({"pm25": 120.0, "pm10": 80.0, "no2": 130.0})
    assert r is not None
    assert r.value == 130
    assert r.prominent == "no2"
    assert r.category.key == "moderate"


def test_overall_ties_go_to_the_earlier_pollutant() -> None:
    r = naqi.overall({"no2": 90.0, "pm10": 90.0, "pm25": 50.0})
    assert r is not None
    assert r.prominent == "pm10"


def test_overall_needs_three_pollutants_including_pm() -> None:
    assert naqi.overall({"pm25": 100.0, "no2": 50.0}) is None
    assert naqi.overall({"no2": 50.0, "o3": 60.0, "so2": 20.0}) is None
    assert naqi.overall({"pm10": 100.0, "no2": 50.0, "o3": None, "so2": math.nan}) is None
    assert naqi.overall({"pm10": 100.0, "no2": 50.0, "so2": 10.0}) is not None


def test_rolling_24h_mean_needs_16_hours() -> None:
    hours = 30
    series = {p: np.full(hours, 30.0) for p in ("pm25", "pm10", "no2")}
    r = naqi.rolling_naqi(series)
    # Hours 0-14 have fewer than 16 values; hour 15 is the first with an index.
    assert np.isnan(r.naqi[:15]).all()
    assert not np.isnan(r.naqi[15:]).any()
    # pm25 30 → 50; pm10 30 → 30; no2 30 → 37.5. Max is pm25.
    assert r.naqi[20] == 50
    assert r.pollutants[r.prominent[20]] == "pm25"


def test_rolling_mean_uses_the_last_24_hours_and_skips_gaps() -> None:
    pm = np.concatenate([np.full(24, 300.0), np.full(24, 30.0)])
    pm[30] = np.nan
    series = {"pm25": pm, "pm10": np.full(48, 10.0), "no2": np.full(48, 10.0)}
    r = naqi.rolling_naqi(series)
    assert r.naqi[47] == 50  # only the last 24 h (23 valid values of 30) count
    assert r.naqi[23] == 438  # 300 µg/m³: 400 + 50 * 100 / 130 = 438.46
    # Hour 35: 12 h at 300 and 11 valid hours at 30 → mean 3930 / 23.
    mean = (12 * 300 + 11 * 30) / 23
    assert r.naqi[35] == int(np.floor(300 + (mean - 120) * 100 / 130 + 0.5))


def test_o3_and_co_use_the_max_8h_running_mean() -> None:
    hours = 48
    o3 = np.full(hours, 40.0)
    o3[20:28] = 200.0  # one 8-hour block at 200
    co = np.full(hours, 0.5)  # mg/m³
    series = {"pm25": np.full(hours, 10.0), "o3": o3, "co": co}
    r = naqi.rolling_naqi(series)
    expected = int(np.floor(naqi.sub_index("o3", 200.0) + 0.5))  # type: ignore[operator]
    assert r.naqi[27] == expected
    assert r.pollutants[r.prominent[27]] == "o3"
    # Still within the 24 h look-back at hour 27+23 = 50 > 47, so it persists to the end.
    assert r.naqi[47] == expected
    # Before the block, ozone at 40 → 40; pm25 10 needs 16 h; o3 needs 6 of 8.
    assert np.isnan(r.naqi[4])
    assert r.naqi[19] == 40


def test_8h_mean_needs_6_values() -> None:
    o3 = np.full(24, np.nan)
    o3[:5] = 100.0
    r = naqi.rolling_naqi({"pm25": np.full(24, 10.0), "o3": o3, "no2": np.full(24, 10.0)})
    assert np.isnan(r.sub_indices["o3"]).all()


def test_rolling_works_on_point_by_hour_arrays() -> None:
    pm = np.array([np.full(24, 30.0), np.full(24, 90.0)])
    r = naqi.rolling_naqi({"pm25": pm, "pm10": pm, "so2": pm})
    assert r.naqi.shape == (2, 24)
    assert list(r.naqi[:, -1]) == [50, 200]


def test_rolling_requires_a_known_pollutant() -> None:
    with pytest.raises(ValueError, match="no known pollutants"):
        naqi.rolling_naqi({"benzene": np.zeros(3)})


def test_ug_to_mg() -> None:
    assert naqi.ug_to_mg(2200.0) == pytest.approx(2.2)
