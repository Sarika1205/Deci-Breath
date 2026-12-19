"""Fixed-window rate limiting in Redis (atomic INCR + EXPIRE), with an in-process fallback."""

import time
from dataclasses import dataclass
from threading import Lock

import redis

from maunam.services.cache import get_redis

_local: dict[str, tuple[int, float]] = {}
_lock = Lock()


@dataclass(frozen=True)
class Verdict:
    allowed: bool
    limit: int
    remaining: int
    reset_in: int


def hit(key: str, limit: int, window_s: int) -> Verdict:
    bucket = int(time.time() // window_s)
    full_key = f"rl:{key}:{bucket}"
    reset_in = window_s - int(time.time() % window_s)
    count: int
    r = get_redis()
    if r is not None:
        try:
            pipe = r.pipeline()
            pipe.incr(full_key)
            pipe.expire(full_key, window_s + 1)
            count = int(pipe.execute()[0])
            return Verdict(count <= limit, limit, max(0, limit - count), reset_in)
        except redis.RedisError:
            pass
    with _lock:
        n, exp = _local.get(full_key, (0, time.time() + window_s))
        n += 1
        _local[full_key] = (n, exp)
        if len(_local) > 50_000:
            now = time.time()
            for k in [k for k, (_, e) in _local.items() if e < now]:
                _local.pop(k, None)
    return Verdict(n <= limit, limit, max(0, limit - n), reset_in)


def reset_local() -> None:
    """Test helper: clear the in-process fallback store."""
    _local.clear()
