"""The calibration offset is applied exactly once.

The app adds the user's offset (meter − phone) to every frame, so the `laeq_db` it submits is
already corrected; `calibration_offset_db` is stored as metadata only. The pipeline and the
validation suite must read `laeq_db` as is. All levels here are synthetic test inputs.
"""

from datetime import UTC, datetime
from typing import Any

import pytest
from conftest import csrf

pytest.importorskip("sklearn.gaussian_process")


class _FakeResult:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    def all(self) -> list[tuple[Any, ...]]:
        return self._rows


class _FakeDb:
    """Records the SQL and returns one stored row: laeq_db 70.0 with a +6.0 dB offset."""

    def __init__(self) -> None:
        self.sql: list[str] = []

    def execute(self, stmt: Any, params: Any = None) -> _FakeResult:
        self.sql.append(str(stmt))
        return _FakeResult([(80.24, 13.05, datetime(2027, 1, 10, 5, 0, tzinfo=UTC), 70.0, "t1")])


def test_point_loading_sql_does_not_add_the_offset() -> None:
    from decibreath.ml import pipeline, validation

    for load in (pipeline.load_points, validation.load_snapshot_points):
        db = _FakeDb()
        pts = load(db, "chennai")  # type: ignore[arg-type]
        assert "calibration_offset_db" not in db.sql[0]
        assert pts["laeq"].tolist() == [70.0]


def test_contribution_with_offset_is_not_corrected_twice(login: Any, seeded_city: str) -> None:
    from sqlalchemy import text

    from decibreath.db import new_session
    from decibreath.ml.pipeline import load_points

    c = login("contributor")
    reading = {
        "lat": 13.05,
        "lon": 80.24,
        "laeq_db": 71.3,  # what the app showed: phone level + offset
        "lmax_db": 80.0,
        "duration_s": 30,
        "calibration_offset_db": 4.5,
        "recorded_at": datetime.now(UTC).isoformat(),
        "gps_accuracy_m": 10,
    }
    r = c.post("/api/v1/contributions", json=reading, headers=csrf(c))
    assert r.status_code == 201, r.text
    with new_session() as db:
        stored = db.execute(
            text("SELECT laeq_db, calibration_offset_db FROM measurement WHERE id = :i"),
            {"i": r.json()["id"]},
        ).one()
        assert (stored.laeq_db, stored.calibration_offset_db) == (71.3, 4.5)
        pts = load_points(db, seeded_city)
    mine = pts[pts["track"].str.startswith("c:")]
    assert mine["laeq"].tolist() == [71.3]
