"""Small JSON cache over Redis with an in-process fallback (used in tests and when Redis is down)."""

import json
import time
from functools import lru_cache
from typing import Any

import redis

from maunam.config import get_settings

_local: dict[str, tuple[float, str]] = {}


@lru_cache
def get_redis() -> redis.Redis | None:
    url = get_settings().redis_url
    if not url:
        return None
    try:
        r = redis.Redis.from_url(url, socket_connect_timeout=1, socket_timeout=1)
        r.ping()
        return r
    except redis.RedisError:
        return None


def cache_get(key: str) -> Any:
    r = get_redis()
    if r is not None:
        try:
            raw = r.get(key)
            return json.loads(raw) if raw else None
        except redis.RedisError:
            pass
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
            pass
    _local[key] = (time.time() + ttl, payload)
