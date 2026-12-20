from collections.abc import Iterator
from functools import lru_cache
from typing import Any

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from decibreath.config import Settings, get_settings


class Base(DeclarativeBase):
    pass


def engine_kwargs(settings: Settings) -> dict[str, Any]:
    """Explicit pool limits: one small pool per process, so a burst of requests waits up to
    `pool_timeout` seconds for a connection instead of exhausting a free-tier Postgres cap."""
    kwargs: dict[str, Any] = {
        "pool_pre_ping": True,
        "pool_size": settings.db_pool_size,
        "max_overflow": settings.db_max_overflow,
        "pool_timeout": settings.db_pool_timeout_s,
        "pool_recycle": settings.db_pool_recycle_s,
    }
    if settings.database_url.startswith("postgresql"):
        # libpq parameters, honoured by psycopg 3 for every pooled connection.
        connect_args: dict[str, Any] = {"connect_timeout": settings.db_connect_timeout_s}
        if settings.db_statement_timeout_ms > 0:
            connect_args["options"] = f"-c statement_timeout={settings.db_statement_timeout_ms}"
        kwargs["connect_args"] = connect_args
    return kwargs


@lru_cache
def get_engine() -> Engine:
    settings = get_settings()
    return create_engine(settings.database_url, **engine_kwargs(settings))


@lru_cache
def _session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


def new_session() -> Session:
    return _session_factory()()


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request, committed by the handler."""
    db = new_session()
    try:
        yield db
    finally:
        db.close()
