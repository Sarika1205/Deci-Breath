"""contributions anywhere in India

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-20

Phone readings were accepted only inside the two modelled cities, because every measurement
row needed a city. Readings from the rest of India now have no city (`city_id` NULL): every
city-scoped query filters `city_id = :c`, so they never leak into a city's model, dashboard or
report. `location_source` records how the position was given: NULL/'gps' for a device fix,
'typed' for an address the contributor typed (lower confidence, kept out of model training).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE measurement ALTER COLUMN city_id DROP NOT NULL")
    op.execute("ALTER TABLE measurement ADD COLUMN IF NOT EXISTS location_source varchar(8)")


def downgrade() -> None:
    # Rows without a city cannot satisfy NOT NULL again; they are contributor readings only.
    op.execute("DELETE FROM measurement WHERE city_id IS NULL")
    op.execute("ALTER TABLE measurement DROP COLUMN IF EXISTS location_source")
    op.execute("ALTER TABLE measurement ALTER COLUMN city_id SET NOT NULL")
