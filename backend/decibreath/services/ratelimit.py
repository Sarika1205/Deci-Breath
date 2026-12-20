"""Fixed-window rate limiting in Redis (atomic INCR + EXPIRE), with an in-process fallback.

The fallback is per process and bounded: expired windows are swept at most once a second, and if
a flood of distinct callers still exceeds `LOCAL_MAX_KEYS`, the oldest windows are dropped first
(those callers simply start a fresh window; nobody is wrongly blocked).
"""

import time
from dataclasses import dataclass
from threading import Lock

import redis

from decibreath.services.cache import get_redis, mark_redis_down

LOCAL_MAX_KEYS = 50_000
SWEEP_EVERY_S = 1.0

_local: dict[str, tuple[int, float]] = {}  # key -> (count, window end); insertion = age order
_lock = Lock()
_last_sweep = 0.0


@dataclass(frozen=True)
class Verdict:
    allowed: bool
    limit: int
    remaining: int
    reset_in: int


def _sweep(now: float) -> None:
    global _last_sweep
    if now - _last_sweep >= SWEEP_EVERY_S or len(_local) > LOCAL_MAX_KEYS:
        _last_sweep = now
        for k in [k for k, (_, end) in _local.items() if end <= now]:
            del _local[k]
    while len(_local) > LOCAL_MAX_KEYS:
        del _local[next(iter(_local))]


def hit(key: str, limit: int, window_s: int) -> Verdict:
    now = time.time()
    bucket = int(now // window_s)
    full_key = f"rl:{key}:{bucket}"
    window_end = (bucket + 1) * window_s
    reset_in = max(1, int(window_end - now))
    r = get_redis()
    if r is not None:
        try:
            pipe = r.pipeline()
            pipe.incr(full_key)
            pipe.expire(full_key, window_s + 1)
            count = int(pipe.execute()[0])
            return Verdict(count <= limit, limit, max(0, limit - count), reset_in)
        except redis.RedisError:
            mark_redis_down()
    with _lock:
        n = _local.get(full_key, (0, window_end))[0] + 1
        _local[full_key] = (n, window_end)
        _sweep(now)
    return Verdict(n <= limit, limit, max(0, limit - n), reset_in)


def local_size() -> int:
    return len(_local)


def reset_local() -> None:
    """Test helper: clear the in-process fallback store."""
    global _last_sweep
    with _lock:
        _local.clear()
        _last_sweep = 0.0
