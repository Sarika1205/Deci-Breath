"""Request ids, logs, metrics, HTTP caching and pagination helpers. No database needed."""

import json
import logging
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.testclient import TestClient
from pydantic import SecretStr


@pytest.fixture
def main_client() -> TestClient:
    from decibreath.main import app

    return TestClient(app, base_url="http://testserver")


# ------------------------------------------------------------------ request id


def test_request_id_generated_and_echoed(main_client: TestClient) -> None:
    r = main_client.get("/api/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    rid = r.headers["x-request-id"]
    assert len(rid) == 36  # uuid4


def test_valid_client_request_id_is_kept(main_client: TestClient) -> None:
    r = main_client.get("/api/health", headers={"X-Request-ID": "abc-12345-XYZ"})
    assert r.headers["x-request-id"] == "abc-12345-XYZ"


@pytest.mark.parametrize(
    "bad", ["short", "has space here", "x" * 65, "semi;colon-123", "ünïcode-123"]
)
def test_unsafe_client_request_id_is_replaced(main_client: TestClient, bad: str) -> None:
    r = main_client.get("/api/health", headers={"X-Request-ID": bad.encode()})  # type: ignore[dict-item]
    assert r.headers["x-request-id"] != bad
    assert len(r.headers["x-request-id"]) == 36


def test_request_id_reaches_log_records(main_client: TestClient, caplog: Any) -> None:
    caplog.set_level(logging.INFO, logger="decibreath.request")
    main_client.get("/api/v1/nonexistent", headers={"X-Request-ID": "trace-0001"})
    rec = next(r for r in caplog.records if r.name == "decibreath.request")
    assert rec.status == 404 and rec.method == "GET"
    assert rec.route in ("/{path}", "unmatched")
    assert isinstance(rec.duration_ms, float)


def test_json_formatter_shape() -> None:
    from decibreath.observability.logs import JsonFormatter, RequestIdFilter, request_id_var

    token = request_id_var.set("req-12345678")
    try:
        record = logging.LogRecord(
            "decibreath.request", logging.INFO, __file__, 1, "GET %s", ("/x",), None
        )
        record.route, record.status, record.duration_ms = "/x", 200, 1.5
        RequestIdFilter().filter(record)
        out = json.loads(JsonFormatter().format(record))
    finally:
        request_id_var.reset(token)
    assert out["msg"] == "GET /x" and out["request_id"] == "req-12345678"
    assert out["route"] == "/x" and out["status"] == 200 and out["duration_ms"] == 1.5
    assert out["level"] == "INFO" and "ts" in out


# ------------------------------------------------------------------ metrics


def test_metrics_hidden_without_token(main_client: TestClient, monkeypatch: Any) -> None:
    from decibreath.config import get_settings

    monkeypatch.setattr(get_settings(), "metrics_token", None)
    assert main_client.get("/metrics").status_code == 404


def test_metrics_requires_bearer_token(main_client: TestClient, monkeypatch: Any) -> None:
    from decibreath.config import get_settings
    from decibreath.observability import metrics

    monkeypatch.setattr(get_settings(), "metrics_token", SecretStr("s3cret-token"))
    metrics.reset()
    main_client.get("/api/health")
    main_client.get("/api/v1/cities/does-not-exist/summary")  # 404 from the route itself
    assert main_client.get("/metrics").status_code == 401
    assert main_client.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 401
    r = main_client.get("/metrics", headers={"Authorization": "Bearer s3cret-token"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain; version=0.0.4")
    assert r.headers["cache-control"] == "no-store"
    body = r.text
    assert 'http_requests_total{route="/api/health",method="GET",status="200"} 1' in body
    # Route template, never the raw path: label values stay bounded.
    assert 'route="/api/v1/cities/{city_id}/summary"' in body
    assert "does-not-exist" not in body
    assert (
        'http_request_duration_seconds_bucket{route="/api/health",method="GET",le="+Inf"} 1' in body
    )
    assert "db_pool_connections_in_use " in body


def test_histogram_is_cumulative() -> None:
    from decibreath.observability import metrics

    metrics.reset()
    for s in (0.001, 0.02, 0.02, 30.0):
        metrics.observe("/r", "GET", 200, s)
    text = metrics.render()
    assert 'http_request_duration_seconds_bucket{route="/r",method="GET",le="0.005"} 1' in text
    assert 'http_request_duration_seconds_bucket{route="/r",method="GET",le="0.025"} 3' in text
    assert 'http_request_duration_seconds_bucket{route="/r",method="GET",le="10.0"} 3' in text
    assert 'http_request_duration_seconds_bucket{route="/r",method="GET",le="+Inf"} 4' in text
    assert 'http_request_duration_seconds_count{route="/r",method="GET"} 4' in text
    metrics.reset()


def test_health_stays_shallow(main_client: TestClient) -> None:
    r = main_client.get("/api/health")
    assert r.json() == {"status": "ok"}


# ------------------------------------------------------------------ HTTP caching


def _cache_app() -> TestClient:
    from decibreath.api.http_cache import HttpCacheMiddleware, public_cache

    app = FastAPI()
    app.add_middleware(HttpCacheMiddleware)
    state = {"n": 1}

    @app.get("/api/v1/thing")
    def thing(response: Response) -> dict[str, int]:
        public_cache(response)
        return {"n": state["n"]}

    @app.get("/api/v1/plain")
    def plain() -> dict[str, int]:
        return {"n": 1}

    @app.get("/api/v1/me/secret")
    def leaky(response: Response) -> dict[str, int]:
        public_cache(response)  # a mistake the middleware must refuse
        return {"n": 1}

    @app.get("/api/v1/missing")
    def missing(response: Response) -> dict[str, int]:
        public_cache(response)
        raise HTTPException(404, "nope")

    @app.get("/api/v1/tagged")
    def tagged(response: Response) -> dict[str, int]:
        public_cache(response)
        response.headers["ETag"] = 'W/"run7-day"'
        return {"n": 1}

    client = TestClient(app)
    client.state = state  # type: ignore[attr-defined]
    return client


def test_public_responses_get_etag_and_304() -> None:
    c = _cache_app()
    r = c.get("/api/v1/thing")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "public, max-age=300, stale-while-revalidate=3600"
    etag = r.headers["etag"]
    assert etag.startswith('W/"')
    again = c.get("/api/v1/thing", headers={"If-None-Match": etag})
    assert again.status_code == 304 and again.content == b""
    assert again.headers["etag"] == etag
    assert "content-length" not in again.headers or again.headers["content-length"] == "0"
    # The body changed: the old tag no longer matches.
    c.state["n"] = 2  # type: ignore[attr-defined]
    changed = c.get("/api/v1/thing", headers={"If-None-Match": etag})
    assert changed.status_code == 200 and changed.json() == {"n": 2}
    assert changed.headers["etag"] != etag


def test_route_supplied_etag_is_used() -> None:
    c = _cache_app()
    assert c.get("/api/v1/tagged").headers["etag"] == 'W/"run7-day"'
    assert c.get("/api/v1/tagged", headers={"If-None-Match": '"run7-day"'}).status_code == 304
    assert (
        c.get("/api/v1/tagged", headers={"If-None-Match": 'W/"x", W/"run7-day"'}).status_code == 304
    )


def test_unmarked_api_responses_are_not_stored() -> None:
    r = _cache_app().get("/api/v1/plain")
    assert r.headers["cache-control"] == "private, no-store"
    assert "etag" not in r.headers


def test_private_paths_can_never_be_public() -> None:
    r = _cache_app().get("/api/v1/me/secret")
    assert r.headers["cache-control"] == "private, no-store"
    assert "etag" not in r.headers


def test_errors_get_no_etag() -> None:
    r = _cache_app().get("/api/v1/missing")
    assert r.status_code == 404 and "etag" not in r.headers


def test_gzip_on_large_responses(main_client: TestClient) -> None:
    r = main_client.get("/api/openapi.json", headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200
    assert r.headers.get("content-encoding") == "gzip"


def test_account_routes_are_no_store(main_client: TestClient) -> None:
    r = main_client.get("/api/v1/admin/users")  # 401 without a session, but still never cached
    assert "no-store" in r.headers["cache-control"]


# ------------------------------------------------------------------ pagination and config


def test_cursor_round_trip_and_rejection() -> None:
    from decibreath.api.pagination import decode_cursor, encode_cursor

    c = encode_cursor([5, "2026-01-01 00:00:00+00:00", 9])
    assert decode_cursor(c, 3) == [5, "2026-01-01 00:00:00+00:00", 9]
    for bad in ("%%%", encode_cursor([1]), "bm90IGpzb24"):
        with pytest.raises(HTTPException) as exc:
            decode_cursor(bad, 3)
        assert exc.value.status_code == 400


def test_page_sets_next_cursor_only_when_more() -> None:
    from decibreath.api.pagination import NEXT_CURSOR_HEADER, decode_cursor, page

    resp = Response()
    assert page([1, 2, 3], 3, resp, lambda r: [r]) == [1, 2, 3]
    assert NEXT_CURSOR_HEADER not in resp.headers
    assert page([1, 2, 3, 4], 3, resp, lambda r: [r]) == [1, 2, 3]
    assert decode_cursor(resp.headers[NEXT_CURSOR_HEADER], 1) == [3]


def test_engine_pool_settings_are_explicit() -> None:
    from decibreath.config import Settings
    from decibreath.db import engine_kwargs

    kw = engine_kwargs(Settings(database_url="postgresql+psycopg://u:p@h/db"))
    assert kw["pool_size"] == 5 and kw["max_overflow"] == 5
    assert kw["pool_timeout"] == 10 and kw["pool_recycle"] == 300 and kw["pool_pre_ping"]
    assert kw["connect_args"]["options"] == "-c statement_timeout=15000"
    off = engine_kwargs(
        Settings(database_url="postgresql+psycopg://u:p@h/db", db_statement_timeout_ms=0)
    )
    assert "options" not in off["connect_args"]


def test_ops_settings_defaults_keep_live_behaviour() -> None:
    from decibreath.config import Settings

    s = Settings()
    assert s.bootstrap_on_start is True  # the free Render deploy fills its DB this way
    assert s.log_format == "text" and s.metrics_token is None and s.sentry_dsn is None


def test_bootstrap_can_be_switched_off(monkeypatch: Any) -> None:
    from decibreath.config import get_settings
    from decibreath.services import bootstrap

    monkeypatch.setattr(get_settings(), "bootstrap_on_start", False)
    ran: list[int] = []
    assert bootstrap.run(if_enabled=True, job=lambda: ran.append(1)) == "disabled"
    assert ran == []


# ------------------------------------------------------------------ privacy of logs, client IP


def test_request_log_never_contains_query_strings(caplog: Any) -> None:
    """Coordinates and address searches stay out of logs (docs/privacy.md): route template only."""
    from decibreath.main import app
    from decibreath.observability.logs import JsonFormatter, RequestIdFilter

    # The report may fail without a database here; its log line is what is under test.
    main_client = TestClient(app, base_url="http://testserver", raise_server_exceptions=False)

    caplog.set_level(logging.INFO, logger="decibreath.request")
    main_client.get("/api/v1/report?lat=13.04181&lon=80.23372")
    main_client.get("/api/v1/geocode?q=12%20Secret%20Street&city=chennai")
    main_client.get("/api/v1/cities/zz-unknown-place/summary?lat=13.04181")
    records = [r for r in caplog.records if r.name == "decibreath.request"]
    assert len(records) == 3
    for rec in records:
        RequestIdFilter().filter(rec)
        line = JsonFormatter().format(rec) + rec.getMessage()
        for secret in ("13.04181", "80.23372", "Secret", "zz-unknown-place", "?"):
            assert secret not in line, line
    assert {r.route for r in records} >= {"/api/v1/report", "/api/v1/geocode"}


def test_uvicorn_access_log_is_off_in_images() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    for dockerfile in (root / "Dockerfile", root / "backend" / "Dockerfile"):
        cmd = [ln for ln in dockerfile.read_text(encoding="utf-8").splitlines() if "uvicorn" in ln]
        prod = [ln for ln in cmd if ln.startswith("CMD") and "--reload" not in ln]
        assert prod and all("--no-access-log" in ln for ln in prod), dockerfile


def test_client_ip_from_the_right_of_forwarded_for() -> None:
    from decibreath.observability.client_ip import ClientIpMiddleware, client_from_forwarded

    # The client forged "6.6.6.6"; Render appended the real address last.
    assert client_from_forwarded(["6.6.6.6, 203.0.113.9"], 1) == "203.0.113.9"
    # Through Vercel and Render: the client entry is second from the right.
    assert client_from_forwarded(["6.6.6.6, 203.0.113.9, 76.76.21.1"], 2) == "203.0.113.9"
    assert client_from_forwarded(["203.0.113.9"], 2) == "203.0.113.9"
    assert client_from_forwarded([], 1) is None
    assert client_from_forwarded(["1.2.3.4"], 0) is None

    app = FastAPI()

    @app.get("/ip")
    def ip(request: Request) -> dict[str, str | None]:
        return {"ip": request.client.host if request.client else None}

    wrapped = TestClient(ClientIpMiddleware(app, hops=1))
    r = wrapped.get("/ip", headers={"X-Forwarded-For": "6.6.6.6, 198.51.100.7"})
    assert r.json() == {"ip": "198.51.100.7"}
    off = TestClient(ClientIpMiddleware(app, hops=0))
    assert off.get("/ip", headers={"X-Forwarded-For": "6.6.6.6"}).json() == {"ip": "testclient"}


def test_rendered_cache_builds_once_and_stays_bounded() -> None:
    from decibreath.api.http_cache import RenderedCache, cached_json

    cache = RenderedCache(max_bytes=200)
    calls: list[int] = []

    def build() -> dict[str, Any]:
        calls.append(1)
        return {"n": len(calls), "pad": "x" * 50}

    first = cache.get_or_build(("a", 1), build)
    assert cache.get_or_build(("a", 1), build) == first and len(calls) == 1
    assert cache.get_or_build(("a", 2), build) != first  # a new run is a new key
    for i in range(10):
        cache.get_or_build(("b", i), build)
    assert cache._size <= 200

    resp = Response()
    resp.headers["Cache-Control"] = "public, max-age=300"
    resp.headers["X-RateLimit-Remaining"] = "7"
    out = cached_json(resp, ("c", 1), lambda: {"ok": True})
    assert out.body == b'{"ok":true}'
    assert out.headers["x-ratelimit-remaining"] == "7"
    assert out.headers["cache-control"] == "public, max-age=300"
    assert out.headers["etag"].startswith('W/"')
