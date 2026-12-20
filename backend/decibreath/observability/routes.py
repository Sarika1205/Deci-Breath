"""`/api/health` (shallow, for the platform's liveness probe), `/api/health/deep` and `/metrics`."""

import hmac
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import text

from decibreath.cities import CITIES
from decibreath.config import get_settings
from decibreath.db import get_engine
from decibreath.observability import metrics
from decibreath.services.cache import redis_status

router = APIRouter(include_in_schema=False)

DB_TIMEOUT_S = 1.0
# One worker: a hung database check never stacks up more than one thread.
_checker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="health")
NO_STORE = {"Cache-Control": "no-store"}


@router.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


def _db_check() -> dict[str, Any]:
    started = time.perf_counter()
    with get_engine().connect() as conn:
        conn.execute(text("SET LOCAL statement_timeout = 1000"))
        conn.execute(text("SELECT 1"))
        rows = conn.execute(
            text("SELECT city_id, started_at FROM pipeline_run WHERE is_current")
        ).all()
    latest = max((r[1] for r in rows), default=None)
    return {
        "latency_ms": round((time.perf_counter() - started) * 1000, 1),
        "latest_run": latest,
        "built": sorted({str(r[0]) for r in rows}),
    }


@router.get("/api/health/deep")
def deep_health() -> JSONResponse:
    """Database (SELECT 1 within 1 s), Redis if configured, and the age of the current model.

    503 when the database is unreachable or no model has been built yet (the map cannot work);
    Redis being down is reported but not fatal, because every Redis use has an in-process fallback.
    """
    components: dict[str, Any] = {}
    healthy = True
    try:
        db = _checker.submit(_db_check).result(timeout=DB_TIMEOUT_S)
        components["database"] = {"status": "ok", "latency_ms": db["latency_ms"]}
        latest: datetime | None = db["latest_run"]
        if latest is None:
            components["pipeline"] = {"status": "missing", "detail": "no model built yet"}
            healthy = False
        else:
            age_h = (datetime.now(UTC) - latest).total_seconds() / 3600
            # One city built and another not is "partial": the map works, but that city's
            # surface, hotspots and report answer 503 until its model is built.
            missing = [c for c in CITIES if c not in db["built"]]
            components["pipeline"] = {
                "status": "partial" if missing else "ok",
                "latest_run_at": latest.isoformat(),
                "age_hours": round(age_h, 1),
                "cities_missing": missing,
            }
    except FutureTimeout:
        components["database"] = {"status": "timeout", "timeout_s": DB_TIMEOUT_S}
        healthy = False
    except Exception as exc:
        components["database"] = {"status": "error", "error": type(exc).__name__}
        healthy = False
    redis = redis_status()
    components["redis"] = {"status": redis}
    body = {"status": "ok" if healthy else "fail", "components": components}
    return JSONResponse(body, status_code=200 if healthy else 503, headers=NO_STORE)


def _pool_in_use() -> float:
    return float(get_engine().pool.checkedout())  # type: ignore[attr-defined]


GAUGES = {
    "db_pool_connections_in_use": ("Database connections checked out of the pool.", _pool_in_use),
}


@router.get("/metrics")
def metrics_endpoint(request: Request) -> PlainTextResponse:
    token = get_settings().metrics_token
    if token is None or not token.get_secret_value():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    sent = request.headers.get("authorization", "")
    expected = f"Bearer {token.get_secret_value()}"
    if not hmac.compare_digest(sent.encode(), expected.encode()):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Bad metrics token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return PlainTextResponse(
        metrics.render(GAUGES),
        media_type="text/plain; version=0.0.4; charset=utf-8",
        headers=NO_STORE,
    )
