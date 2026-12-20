import pandas as pd

from decibreath.ingest import cpcb, noisecapture
from decibreath.legal import ZoneClass


def _rec(city: str, loc: str, **vals: float) -> dict[str, object]:
    return {
        "stations_name_with_zone___city": city,
        "stations_name_with_zone___location": loc,
        "limit_in_db_a__leq___day": 55,
        "limit_in_db_a__leq___night": 45,
        **vals,
    }


def test_parse_handles_lowercase_zone_and_city_prefix() -> None:
    rows = cpcb.parse_records(
        [_rec("Chennai", "Chennai, Chennai Perambur(c)", _2014___day_leq=70, _2014___night_leq=65)]
    )
    assert rows[0].name == "Perambur"
    assert rows[0].zone == ZoneClass.commercial
    assert rows[0].values[(2014, "night")] == 65


def test_parse_single_year_and_city_alias() -> None:
    rec = _rec("Banglore", "Banglore, BTM (R)")
    rec |= {"day___leq__db_a_": 64, "night___leq__db_a_": 60}
    rows = cpcb.parse_records([rec], single_year=2015)
    assert rows[0].city == "Bengaluru"
    assert rows[0].values == {(2015, "day"): 64.0, (2015, "night"): 60.0}


def test_merge_years_matches_fuzzy_names_and_reports_unmatched() -> None:
    base = cpcb.parse_records([_rec("Bengaluru", "ParisarBhawan (R)", _2020___night=58)])
    old = cpcb.parse_records(
        [
            _rec("Bengaluru", "Parisar Bhawan(R)", _2012___night=57),
            _rec("Bengaluru", "Somewhere Else (R)", _2012___night=50),
        ]
    )
    unmatched = cpcb.merge_years(base, old)
    assert base[0].values[(2012, "night")] == 57
    assert unmatched == ["Bengaluru/Somewhere Else"]


def test_noisecapture_cleaning_rules() -> None:
    good = [
        {
            "track": "a",
            "time": f"2023-01-01T10:00:{i:02d}+05:30",
            "lat": 13.0,
            "lon": 80.2,
            "laeq": 60.0,
            "accuracy": 5.0,
            "speed": 1.0,
        }
        for i in range(12)
    ]
    bad = [
        {**good[0], "track": "b", "laeq": 140.0},
        {**good[0], "track": "b", "time": "x1", "accuracy": 80.0},
        {**good[0], "track": "b", "time": "x2", "speed": 15.0},
        {**good[0], "track": "c", "time": "x3"},
    ]
    df, rep = noisecapture.clean(pd.DataFrame(good + [good[0]] + bad))
    assert rep.kept == 12 and rep.tracks == 1
    assert rep.dropped["duplicate"] == 1
    assert rep.dropped["implausible_level"] == 1
    assert rep.dropped["poor_gps"] == 1
    assert rep.dropped["in_vehicle_speed"] == 1
    assert rep.dropped["short_track"] == 1
