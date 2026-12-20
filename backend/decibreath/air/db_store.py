"""The last good air snapshot and the refresher's state in Postgres.

* ``air_snapshot`` (migration 0003): one row, the snapshot as a compressed .npz.
* ``air_refresh_state`` (migration 0005): one row, JSON bookkeeping (Open-Meteo calls sent in the
  last 24 h, failed points, retry schedule).

Render's free tier stops the app after ~15 idle minutes and has no persistent disk, so without
these every wake-up would start empty, refetch ~1,200 locations and forget how much of the daily
Open-Meteo budget was already spent. Both rows are caches: losing them only costs one refetch.
"""

from datetime import datetime

from sqlalchemy import text

from decibreath.db import get_engine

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


def save_state(updated_at: datetime, state: str) -> None:
    with get_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO air_refresh_state (id, updated_at, state) VALUES (:id, :u, :s) "
                "ON CONFLICT (id) DO UPDATE SET updated_at = EXCLUDED.updated_at, "
                "state = EXCLUDED.state WHERE air_refresh_state.updated_at <= EXCLUDED.updated_at"
            ),
            {"id": ROW_ID, "u": updated_at, "s": state},
        )


def load_state() -> str | None:
    with get_engine().connect() as conn:
        row = conn.execute(
            text("SELECT state FROM air_refresh_state WHERE id = :id"), {"id": ROW_ID}
        ).first()
    return None if row is None else str(row[0])
