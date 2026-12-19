"""performance indexes for map reads and the dashboard

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-20

Every map call filters model outputs by run, but 0001 indexed only city_id. Surfaces need no new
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
    ("ix_grid_cell_run_pub", "grid_cell", "run_id, publishable"),
    ("ix_hotspot_run_rank", "hotspot", "run_id, rank"),
    ("ix_complaint_city_created", "complaint", "city_id, created_at"),
]


def upgrade() -> None:
    for name, table, cols in INDEXES:
        op.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table} ({cols})")


def downgrade() -> None:
    for name, _, _ in reversed(INDEXES):
        op.execute(f"DROP INDEX IF EXISTS {name}")
