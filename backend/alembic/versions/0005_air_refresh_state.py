"""air refresh state

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-20

One row with the air refresher's bookkeeping as JSON: the Open-Meteo calls sent in the last 24 h,
the points whose batch failed, and when the next retry is due. Render's free tier restarts the
app after every idle spell; without this row each restart forgot the daily call budget and the
retry schedule. It is a separate table (not a column of air_snapshot) because the state must be
kept even before the first snapshot exists. Like air_snapshot it is a cache: losing it only
resets the budget count.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE IF NOT EXISTS air_refresh_state ("
        " id smallint PRIMARY KEY,"
        " updated_at timestamptz NOT NULL,"
        " state text NOT NULL)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS air_refresh_state")
