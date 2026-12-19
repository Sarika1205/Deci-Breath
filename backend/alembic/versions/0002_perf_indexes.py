"""performance indexes for map reads and the dashboard

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-20

Every map call filters model outputs by run, but 0001 indexed only city_id; address reports
search by distance in metres, which no 0001 index could serve. Surfaces need no new
index: UNIQUE (run_id, band) already gives one, as does UNIQUE (station_id, year, period) for
station readings. IF NOT EXISTS keeps this safe to re-run against a hand-patched database.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEXES = [
    ("ix_grid_cell_run_pub", "grid_cell", "(run_id, publishable)"),
    ("ix_hotspot_run_rank", "hotspot", "(run_id, rank)"),
    ("ix_complaint_city_created", "complaint", "(city_id, created_at)"),
    # Address reports search within N metres with `ST_DWithin(geom::geography, …)`. The geometry
    # GiST index cannot serve a geography expression, so every report scanned these tables in
    # full (the first load test showed reports at 10 s once the pool was exhausted).
    ("ix_measurement_geog", "measurement", "USING gist ((geom::geography))"),
    ("ix_poi_geog", "poi", "USING gist ((geom::geography))"),
    ("ix_road_geog", "road", "USING gist ((geom::geography))"),
]


def upgrade() -> None:
    for name, table, spec in INDEXES:
        op.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table} {spec}")


def downgrade() -> None:
    for name, _, _ in reversed(INDEXES):
        op.execute(f"DROP INDEX IF EXISTS {name}")
