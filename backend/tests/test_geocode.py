"""Geocoding helpers without the network: short names, languages, request shape and caching."""

from types import TracebackType
from typing import Any, ClassVar

import pytest

from maunam.services import geocode


class _Resp:
    def __init__(self, body: Any) -> None:
        self._body = body

    def raise_for_status(self) -> None:
        return None

    def json(self) -> Any:
        return self._body


class _FakeClient:
    """Stands in for the polite httpx client; records every call."""

    calls: ClassVar[list[tuple[str, dict[str, Any]]]] = []
    body: Any = None

    def __init__(self, timeout: float = 0.0) -> None:
        self.timeout = timeout

    def __enter__(self) -> "_FakeClient":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None

    def get(self, url: str, params: dict[str, Any]) -> _Resp:
        _FakeClient.calls.append((url, params))
        return _Resp(_FakeClient.body)


@pytest.fixture
def live(monkeypatch: pytest.MonkeyPatch) -> type[_FakeClient]:
    monkeypatch.setattr(geocode, "_is_stub", lambda: False)
    monkeypatch.setattr(geocode, "_throttle", lambda: None)
    monkeypatch.setattr(geocode, "client", _FakeClient)
    store: dict[str, Any] = {}
    monkeypatch.setattr(geocode, "cache_get", store.get)
    monkeypatch.setattr(geocode, "cache_set", lambda k, v, ttl: store.__setitem__(k, v))
    _FakeClient.calls = []
    return _FakeClient


def test_label_parts_city_and_village() -> None:
    city = {"road": "Anna Salai", "suburb": "Teynampet", "city": "Chennai", "state": "Tamil Nadu"}
    assert geocode.label_parts(city) == ["Anna Salai", "Teynampet", "Chennai"]
    village = {"village": "Kumily", "state_district": "Idukki", "state": "Kerala"}
    assert geocode.label_parts(village) == ["Kumily"]
    rural_road = {"road": "NH 183", "hamlet": "Chelimada", "county": "Peermade"}
    assert geocode.label_parts(rural_road) == ["NH 183", "Chelimada", "Peermade"]
    assert geocode.label_parts({"suburb": "Pune", "city": "Pune"}) == ["Pune"]
    assert geocode.label_parts({}) == []


def test_accept_language_always_falls_back_to_english() -> None:
    assert geocode._accept_language(None) == "en"
    assert geocode._accept_language("en") == "en"
    assert geocode._accept_language("hi") == "hi,en"
    assert geocode._accept_language("xx") == "en"


def test_search_is_india_only_language_aware_and_cached(live: type[_FakeClient]) -> None:
    live.body = [{"lat": "18.5286", "lon": "73.8743", "display_name": "Pune Junction, Pune, India"}]
    first = geocode.search("  Pune   station ", lang="hi")
    assert first == [geocode.Place(lat=18.5286, lon=73.8743, label="Pune Junction, Pune, India")]
    url, params = live.calls[0]
    assert url.endswith("/search")
    assert params["countrycodes"] == "in"
    assert params["q"] == "Pune station"
    assert params["accept-language"] == "hi,en"
    assert "viewbox" not in params
    assert geocode.search("Pune station", lang="hi") == first
    assert len(live.calls) == 1  # second answer came from the cache
    geocode.search("Adyar", viewbox=(80.1, 12.85, 80.33, 13.2))
    assert live.calls[1][1]["bounded"] == 1


def test_reverse_label_parts_and_cache(live: type[_FakeClient]) -> None:
    live.body = {"address": {"road": "MG Road", "suburb": "Ashok Nagar", "city": "Bengaluru"}}
    assert geocode.reverse_label(12.975, 77.606) == "MG Road, Ashok Nagar, Bengaluru"
    assert geocode.reverse_label(12.975, 77.606, max_parts=2) == "MG Road, Ashok Nagar"
    assert len(live.calls) == 1
    live.body = {"error": "Unable to geocode"}
    assert geocode.reverse_label(8.0, 93.0) is None
    assert geocode.reverse_label(8.0, 93.0) is None
    assert len(live.calls) == 2  # "no name here" is cached too
