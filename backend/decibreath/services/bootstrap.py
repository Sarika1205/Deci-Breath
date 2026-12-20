"""`decibreath bootstrap` as an operations job: optional, single-flight across instances, timed.

The container starts this in the background (niced) next to the web server so a fresh free-tier
deployment fills its own database. Two instances can overlap during a deploy, so a Postgres
advisory lock makes the second one skip instead of loading the same data twice.
"""

import logging
import time
from collections.abc import Callable

from sqlalchemy import text

from decibreath.config import get_settings
from decibreath.db import get_engine

log = logging.getLogger("decibreath.bootstrap")

# Arbitrary constant shared by every instance ("DECIBREATH01" as a bigint-ish tag).
LOCK_KEY = 0x4D41554E414D01


def run(*, if_enabled: bool = False, job: Callable[[], None] | None = None) -> str:
    """Run the bootstrap once. Returns "disabled", "locked" or "done" (for logs and tests)."""
    if if_enabled and not get_settings().bootstrap_on_start:
        log.info("bootstrap skipped: BOOTSTRAP_ON_START is off")
        return "disabled"
    if job is None:
        from decibreath.ingest.load import bootstrap

        job = bootstrap

    started = time.monotonic()
    with get_engine().connect() as conn:
        got = conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY}).scalar()
        conn.commit()
        if not got:
            log.info("bootstrap skipped: another instance holds the lock")
            return "locked"
        outcome = "failed"
        try:
            job()
            outcome = "done"
        finally:
            log.info("bootstrap %s in %.1f s", outcome, time.monotonic() - started)
            try:
                conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_KEY})
                conn.commit()
            except Exception:  # a dropped connection releases the lock by itself
                log.warning("could not release the bootstrap lock explicitly", exc_info=True)
    return outcome
