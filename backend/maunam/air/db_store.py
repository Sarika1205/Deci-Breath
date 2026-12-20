"""The last good air snapshot in Postgres (table ``air_snapshot``, one row).

Render's free tier stops the app after ~15 idle minutes and has no persistent disk, so without
this every wake-up would start empty and spend ~3 minutes (and ~1,200 Open-Meteo locations of the
daily budget) refetching. The row is a cache: losing it only costs one refetch.
"""

from datetime import datetime

from sqlalchemy import text

from maunam.db import get_engine

ROW_ID = 1


def save(generated_at: datetime, blob: bytes) -> None:
    with get_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO air_snapshot (id, generated_at, data) VALUES (:id, :g, :d) "
                "ON CONFLICT (id) DO UPDATE SET generated_at = EXCLUDED.generated_at, "
                "data = EXCLUDED.data WHERE air_snapshot.generated_at <= EXCLUDED.generated_at"
            ),
            {"id": ROW_ID, "g": generated_at, "d": blob},
        )


def load() -> bytes | None:
    with get_engine().connect() as conn:
        row = conn.execute(
            text("SELECT data FROM air_snapshot WHERE id = :id"), {"id": ROW_ID}
        ).first()
    return None if row is None else bytes(row[0])
