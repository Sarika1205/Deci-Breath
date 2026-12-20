"""Rate limits without Redis: correct counting, Retry-After on 429, bounded memory, Redis backoff."""

from typing import Any

import pytest
import redis
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from decibreath.services import cache, ratelimit


@pytest.fixture(autouse=True)
def _fresh() -> Any:
    ratelimit.reset_local()
    yield
    ratelimit.reset_local()


def test_counts_within_a_window() -> None:
    verdicts = [ratelimit.hit("t:a", 3, 60) for _ in range(4)]
    assert [v.allowed for v in verdicts] == [True, True, True, False]
    assert [v.remaining for v in verdicts] == [2, 1, 0, 0]
    assert all(1 <= v.reset_in <= 60 for v in verdicts)
    assert ratelimit.hit("t:b", 3, 60).allowed  # other callers are unaffected


def test_window_rolls_over(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1_000_020.0]
    monkeypatch.setattr(ratelimit.time, "time", lambda: now[0])
    assert ratelimit.hit("t:c", 1, 60).allowed
    assert not ratelimit.hit("t:c", 1, 60).allowed
    now[0] += 60
    assert ratelimit.hit("t:c", 1, 60).allowed


def test_expired_windows_are_swept(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [2_000_000.0]
    monkeypatch.setattr(ratelimit.time, "time", lambda: now[0])
    for i in range(500):
        ratelimit.hit(f"t:ip{i}", 10, 60)
    assert ratelimit.local_size() == 500
    now[0] += 120  # every window above has ended
    ratelimit.hit("t:late", 10, 60)
    assert ratelimit.local_size() == 1


def test_memory_is_bounded_under_a_flood(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ratelimit, "LOCAL_MAX_KEYS", 1000)
    for i in range(5000):  # 5000 distinct callers inside one window
        ratelimit.hit(f"t:flood{i}", 10, 60)
    assert ratelimit.local_size() <= 1000
    # The newest callers are still counted correctly.
    assert ratelimit.hit("t:flood4999", 2, 60).remaining == 0


def test_429_carries_retry_after(monkeypatch: pytest.MonkeyPatch) -> None:
    from decibreath.auth.deps import rate_limit
    from decibreath.config import get_settings

    monkeypatch.setattr(get_settings(), "rate_auth", (2, 60))
    app = FastAPI()

    @app.get("/limited", dependencies=[Depends(rate_limit("ops-test", "rate_auth"))])
    def limited() -> dict[str, bool]:
        return {"ok": True}

    c = TestClient(app)
    assert [c.get("/limited").status_code for _ in range(2)] == [200, 200]
    r = c.get("/limited")
    assert r.status_code == 429
    assert 1 <= int(r.headers["retry-after"]) <= 60


class _DeadRedis:
    calls = 0

    def pipeline(self) -> Any:
        _DeadRedis.calls += 1
        raise redis.ConnectionError("down")


def test_dead_redis_falls_back_and_backs_off(monkeypatch: pytest.MonkeyPatch) -> None:
    _DeadRedis.calls = 0
    monkeypatch.setattr(cache, "_redis_down_until", 0.0)
    monkeypatch.setattr(cache, "_client", lambda: _DeadRedis())
    first = ratelimit.hit("t:r", 5, 60)
    assert first.allowed and first.remaining == 4  # counted in process instead
    for _ in range(10):
        ratelimit.hit("t:r", 5, 60)
    assert _DeadRedis.calls == 1  # backed off: no timeout paid on every request


def test_local_cache_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cache, "_client", lambda: None)
    monkeypatch.setattr(cache, "LOCAL_MAX_ENTRIES", 50)
    monkeypatch.setattr(cache, "_local", {})
    for i in range(200):
        cache.cache_set(f"k{i}", i, ttl=600)
    assert len(cache._local) <= 50
    assert cache.cache_get("k199") == 199 and cache.cache_get("k0") is None
