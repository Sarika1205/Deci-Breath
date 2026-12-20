"""Small JSON cache over Redis with an in-process fallback (used in tests and when Redis is down).

When Redis errors, callers skip it for `REDIS_RETRY_S` seconds instead of paying a socket timeout
on every request, and the in-process store is bounded so it can never grow without limit.
"""

import json
import threading
import time
from functools import lru_cache
from typing import Any

import redis

from decibreath.config import get_settings

LOCAL_MAX_ENTRIES = 2048
REDIS_RETRY_S = 30.0

_local: dict[str, tuple[float, str]] = {}
_local_lock = threading.Lock()
_redis_down_until = 0.0


@lru_cache
def _client() -> redis.Redis | None:
    url = get_settings().redis_url
    if not url:
        return None
    return redis.Redis.from_url(url, socket_connect_timeout=1, socket_timeout=1)


def get_redis() -> redis.Redis | None:
    """The Redis client, or None if unset or recently failing (callers then fall back)."""
    client = _client()
    if client is None or time.monotonic() < _redis_down_until:
        return None
    return client


def mark_redis_down() -> None:
    """Call after a RedisError: back off so a dead Redis costs one timeout per window, not per request."""
    global _redis_down_until
    _redis_down_until = time.monotonic() + REDIS_RETRY_S


def redis_status() -> str:
    """For the deep health check: "unconfigured", "ok" or "unavailable"."""
    client = _client()
    if client is None:
        return "unconfigured"
    try:
        client.ping()
        return "ok"
    except redis.RedisError:
        mark_redis_down()
        return "unavailable"


def cache_get(key: str) -> Any:
    r = get_redis()
    if r is not None:
        try:
            raw = r.get(key)
            return json.loads(raw) if raw else None
        except redis.RedisError:
            mark_redis_down()
    hit = _local.get(key)
    if hit and hit[0] > time.time():
        return json.loads(hit[1])
    return None


def cache_set(key: str, value: Any, ttl: int) -> None:
    payload = json.dumps(value)
    r = get_redis()
    if r is not None:
        try:
            r.setex(key, ttl, payload)
            return
        except redis.RedisError:
            mark_redis_down()
    with _local_lock:
        _local.pop(key, None)  # re-insert at the end: dict order doubles as age order
        _local[key] = (time.time() + ttl, payload)
        if len(_local) > LOCAL_MAX_ENTRIES:
            now = time.time()
            for k in [k for k, (exp, _) in _local.items() if exp <= now]:
                del _local[k]
            while len(_local) > LOCAL_MAX_ENTRIES:
                del _local[next(iter(_local))]
