from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from decibreath.legal import LIMITS, ZoneClass, exceedance, period_of
from decibreath.ml.acoustics import (
    a_weighting_db,
    exposure_leq,
    leq,
    leq_of_groups,
    percentile_level,
)

IST = ZoneInfo("Asia/Kolkata")


def test_leq_is_energetic_not_arithmetic() -> None:
    # 60 dB and 70 dB average to 67.4 dB, not 65.
    assert leq([60, 70]) == pytest.approx(67.4, abs=0.05)
    assert leq([55, 55, 55]) == pytest.approx(55.0)


def test_leq_of_groups_counts_each_track_once() -> None:
    long_quiet_walk = [50.0] * 1000
    short_loud_visit = [80.0] * 5
    pooled = leq(long_quiet_walk + short_loud_visit)
    per_track = leq_of_groups([long_quiet_walk, short_loud_visit])
    assert per_track > pooled + 10  # one long track no longer drowns out the other


def test_percentile_levels() -> None:
    levels = np.arange(40, 81)  # 40..80
    assert percentile_level(levels, 10) == pytest.approx(76.0)
    assert percentile_level(levels, 90) == pytest.approx(44.0)


def test_a_weighting_reference_points() -> None:
    # IEC 61672-1 table values
    assert float(a_weighting_db(1000.0)) == pytest.approx(0.0, abs=0.05)
    assert float(a_weighting_db(100.0)) == pytest.approx(-19.1, abs=0.1)
    assert float(a_weighting_db(10000.0)) == pytest.approx(-2.5, abs=0.1)


def test_exposure_is_time_weighted() -> None:
    assert exposure_leq([(70, 60), (50, 60)]) == pytest.approx(67.0, abs=0.1)
    with pytest.raises(ValueError, match="no exposure"):
        exposure_leq([])


@pytest.mark.parametrize(
    ("hour", "expected"), [(5, "night"), (6, "day"), (21, "day"), (22, "night"), (0, "night")]
)
def test_legal_day_night_boundaries(hour: int, expected: str) -> None:
    assert period_of(datetime(2024, 1, 1, hour, 30, tzinfo=IST)) == expected


def test_limits_match_the_schedule() -> None:
    assert (LIMITS[ZoneClass.silence].day, LIMITS[ZoneClass.silence].night) == (50, 40)
    assert (LIMITS[ZoneClass.residential].day, LIMITS[ZoneClass.residential].night) == (55, 45)
    assert (LIMITS[ZoneClass.commercial].day, LIMITS[ZoneClass.commercial].night) == (65, 55)
    assert (LIMITS[ZoneClass.industrial].day, LIMITS[ZoneClass.industrial].night) == (75, 70)
    assert exceedance(61, ZoneClass.residential, "night") == 16.0
