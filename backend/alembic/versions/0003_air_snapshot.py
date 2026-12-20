"""air snapshot cache

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-20

One row holding the last good modelled air-quality snapshot (a compressed .npz), so the app
serves it straight after a restart instead of "warming up" for minutes. It is a cache, not a
record: Open-Meteo/CAMS remains the source and the row is overwritten on every refresh.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE IF NOT EXISTS air_snapshot ("
        " id smallint PRIMARY KEY,"
        " generated_at timestamptz NOT NULL,"
        " data bytea NOT NULL)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS air_snapshot")
