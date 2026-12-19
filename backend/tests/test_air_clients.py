"""Open-Meteo and CPCB clients against httpx.MockTransport. No network."""

import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import numpy as np
import pytest

from maunam.air import cpcb, openmeteo

FIXTURE = Path(__file__).resolve().parents[2] / "data" / "air" / "fixtures"
TIMES = [f"2026-12-19T{h:02d}:00" for h in range(24)] + [
    f"2026-12-20T{h:02d}:00" for h in range(24)
]


def _location(lat: float, value: float = 10.0) -> dict[str, Any]:
    hourly: dict[str, Any] = {"time": TIMES}
    for var in openmeteo.VARIABLES:
        hourly[var] = [value + lat] * len(TIMES)
    hourly["ozone"][0] = None
    return {"latitude": lat, "longitude": 77.0, "hourly": hourly}


def _ok_handler(calls: list[httpx.Request]) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        q = parse_qs(urlparse(str(request.url)).query)
        lats = [float(x) for x in q["latitude"][0].split(",")]
        body: Any = [_location(lat) for lat in lats]
        return httpx.Response(200, json=body[0] if len(body) == 1 else body)

    return handler


def _client(handler: Any, **kw: Any) -> openmeteo.OpenMeteoClient:
    sleeps: list[float] = []
    c = openmeteo.OpenMeteoClient(
        httpx.Client(transport=httpx.MockTransport(handler)),
        pause_s=kw.pop("pause_s", 0.5),
        sleep=sleeps.append,
        **kw,
    )
    c.sleeps = sleeps  # type: ignore[attr-defined]
    return c


def test_batches_parse_into_arrays() -> None:
    calls: list[httpx.Request] = []
    points = [(10.0 + i * 0.5, 77.0) for i in range(5)]
    c = _client(_ok_handler(calls), batch_size=2)
    data = c.fetch(points)
    assert len(calls) == 3  # 2 + 2 + 1 coordinates
    q = parse_qs(urlparse(str(calls[0].url)).query)
    assert q["latitude"] == ["10.00,10.50"]
    assert q["timezone"] == ["Asia/Kolkata"]
    assert q["past_days"] == ["1"]
    assert q["forecast_days"] == ["2"]
    assert set(q["hourly"][0].split(",")) == set(openmeteo.VARIABLES)
    assert data.ok.all()
    assert data.calls == 3
    assert data.times[0].isoformat() == "2026-12-19T00:00:00+05:30"
    assert data.values["pm25"].shape == (5, 48)
    assert data.values["pm25"][4, 3] == pytest.approx(22.0)
    assert np.isnan(data.values["o3"][0, 0])
    assert c.sleeps == [0.5, 0.5]  # type: ignore[attr-defined]  # paced between batches


def test_batch_size_is_capped_at_100() -> None:
    assert openmeteo.OpenMeteoClient(httpx.Client(), batch_size=500).batch_size == 100


def test_retries_with_backoff_then_succeeds() -> None:
    state = {"n": 0}
    calls: list[httpx.Request] = []
    ok = _ok_handler(calls)

    def handler(request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        if state["n"] == 1:
            return httpx.Response(429)
        if state["n"] == 2:
            raise httpx.ConnectTimeout("slow", request=request)
        return ok(request)

    c = _client(handler, backoff_s=1.0)
    data = c.fetch([(20.0, 77.0)])
    assert data.ok.all()
    assert data.calls == 3
    assert c.sleeps == [1.0, 2.0]  # type: ignore[attr-defined]


def test_failed_batch_is_recorded_and_others_continue() -> None:
    calls: list[httpx.Request] = []
    ok = _ok_handler(calls)

    def handler(request: httpx.Request) -> httpx.Response:
        if "10.00" in str(request.url):
            return httpx.Response(503)
        return ok(request)

    c = _client(handler, batch_size=1, retries=2, backoff_s=0)
    data = c.fetch([(10.0, 77.0), (11.0, 77.0)])
    assert list(data.ok) == [False, True]
    assert data.ok_fraction == 0.5
    assert len(data.errors) == 1
    assert data.calls == 4  # 3 attempts + 1


def test_client_errors_are_not_retried() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"reason": "bad"})

    c = _client(handler, backoff_s=0)
    data = c.fetch([(10.0, 77.0)])
    assert data.calls == 1
    assert "400" in data.errors[0]


def test_call_budget_stops_the_refresh() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    c = _client(handler, batch_size=1, retries=3, backoff_s=0, max_calls=5)
    data = c.fetch([(10.0, 77.0), (11.0, 77.0), (12.0, 77.0)])
    assert data.calls == 5
    assert not data.ok.any()
    assert any("budget" in e for e in data.errors)


def test_mismatched_result_count_is_an_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[_location(10.0)])

    c = _client(handler)
    data = c.fetch([(10.0, 77.0), (11.0, 77.0)])
    assert not data.ok.any()
    assert data.times == []
    assert "expected 2" in data.errors[0]


# ---------------------------------------------------------------- CPCB / data.gov.in


def _fixture() -> dict[str, Any]:
    return json.loads((FIXTURE / "cpcb_datagov_sample.json").read_text(encoding="utf-8"))


def test_cpcb_paginates_and_groups_by_station() -> None:
    pages = _fixture()["pages"]
    seen: list[dict[str, list[str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        q = parse_qs(urlparse(str(request.url)).query)
        seen.append(q)
        offset = int(q["offset"][0])
        page = next((p for p in pages if int(p["offset"]) == offset), None)
        if page is None:
            return httpx.Response(200, json={"total": 20, "records": []})
        return httpx.Response(200, json={**page, "total": 20})

    client = cpcb.CpcbClient(
        "test-key", httpx.Client(transport=httpx.MockTransport(handler)), page_size=10
    )
    stations = client.fetch()
    assert [q["offset"] for q in seen] == [["0"], ["10"]]
    assert seen[0]["api-key"] == ["test-key"]
    by_name = {s.station: s for s in stations}
    anantapur = by_name["Gulzarpet, Anantapur - APPCB"]
    assert anantapur.city == "Anantapur"
    assert anantapur.last_update == "2026-12-20T00:00:00+05:30"
    assert anantapur.pollutants["pm25"] == {"min": 31.0, "max": 105.0, "avg": 78.0}
    assert set(anantapur.pollutants) == {"pm25", "pm10", "so2", "nh3"}
    assert anantapur.max_subindex() == (81.0, "pm10")
    # "NA" values become None.
    kadapa = next(s for s in stations if s.city == "Kadapa")
    assert kadapa.pollutants["pm10"] == {"min": None, "max": None, "avg": None}
    d = anantapur.as_dict()
    assert d["provenance"] == "measured"
    assert "inferred" in d["values_are"]


def test_cpcb_http_error_does_not_leak_the_key() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="forbidden")

    client = cpcb.CpcbClient("secret-key", httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(httpx.HTTPStatusError) as exc:
        client.fetch()
    assert "secret-key" not in str(exc.value)


def test_cpcb_parsing_edge_cases() -> None:
    assert cpcb.parse_last_update("bad") is None
    assert cpcb.parse_last_update(None) is None
    rows = [
        {"station": "X", "latitude": "NA", "longitude": "1", "pollutant_id": "PM10"},
        {"station": "Y", "latitude": "20", "longitude": "77", "pollutant_id": "BENZENE"},
    ]
    assert cpcb.group_records(rows) == []
    assert cpcb.Station("s", "c", "st", 1, 2, None).max_subindex() == (None, None)
