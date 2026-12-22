"""Geocoding without the network: names, languages, request shape, caching, fallback, breaker."""

from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from decibreath.config import get_settings
from decibreath.services import geocode

NOMINATIM = "https://nominatim.test"
PHOTON = "https://photon.test"
OPENMETEO = "https://openmeteo.test"


class _Upstream:
    """Fake Nominatim + Photon + Open-Meteo behind httpx.MockTransport; records every request."""

    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []
        # path ("/search", "/reverse", "/api") on each host -> (status, JSON body or raw text)
        self.nominatim: dict[str, tuple[int, Any]] = {}
        self.photon: dict[str, tuple[int, Any]] = {}
        # Open-Meteo is down unless a test says otherwise, so the older tests keep their meaning.
        self.openmeteo: dict[str, tuple[int, Any]] = {"/v1/search": (503, "down")}
        self.cache: dict[str, tuple[Any, int]] = {}  # key -> (value, ttl)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        table = {"nominatim.test": self.nominatim, "openmeteo.test": self.openmeteo}.get(
            request.url.host, self.photon
        )
        code, body = table.get(request.url.path, (200, []))
        if isinstance(body, str):
            return httpx.Response(code, text=body)
        return httpx.Response(code, json=body)

    def hosts(self) -> list[str]:
        return [str(r.url.host).split(".")[0] for r in self.calls]

    def client(self, timeout: float = 0.0) -> httpx.Client:
        return httpx.Client(
            transport=httpx.MockTransport(self.handler),
            headers={"User-Agent": get_settings().http_user_agent},
        )


@pytest.fixture
def live(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Upstream]:
    up = _Upstream()
    settings = get_settings()
    monkeypatch.setattr(geocode, "_is_stub", lambda: False)
    monkeypatch.setattr(geocode, "_throttle", lambda *_: None)
    monkeypatch.setattr(geocode, "client", up.client)
    monkeypatch.setattr(settings, "nominatim_url", NOMINATIM)
    monkeypatch.setattr(settings, "photon_url", PHOTON)
    monkeypatch.setattr(settings, "openmeteo_geocode_url", OPENMETEO)
    store = up.cache
    monkeypatch.setattr(geocode, "cache_get", lambda k: store[k][0] if k in store else None)
    monkeypatch.setattr(geocode, "cache_set", lambda k, v, ttl: store.__setitem__(k, (v, ttl)))
    geocode.reset_breakers()
    yield up
    geocode.reset_breakers()


def _photon_feature(lon: float, lat: float, **props: Any) -> dict[str, Any]:
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [lon, lat]},
        "properties": props,
    }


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


def test_search_is_india_only_language_aware_and_cached(live: _Upstream) -> None:
    body = [{"lat": "18.5286", "lon": "73.8743", "display_name": "Pune Junction, Pune, India"}]
    live.nominatim["/search"] = (200, body)
    first = geocode.search("  Pune   station ", lang="hi")
    assert first == [geocode.Place(lat=18.5286, lon=73.8743, label="Pune Junction, Pune, India")]
    params = live.calls[0].url.params
    assert live.calls[0].url.path == "/search"
    assert params["countrycodes"] == "in"
    assert params["q"] == "Pune station"
    assert params["accept-language"] == "hi,en"
    assert "viewbox" not in params
    assert geocode.search("pune STATION", lang="hi") == first
    assert len(live.calls) == 1  # second answer came from the cache
    geocode.search("Adyar", viewbox=(80.1, 12.85, 80.33, 13.2))
    assert live.calls[1].url.params["bounded"] == "1"
    assert live.hosts() == ["nominatim", "nominatim"]


def test_user_agent_names_the_app_and_project_not_a_person(live: _Upstream) -> None:
    live.nominatim["/search"] = (200, [{"lat": "1", "lon": "2", "display_name": "x"}])
    geocode.search("anything")
    ua = live.calls[0].headers["user-agent"]
    assert ua.startswith("Deci-Breath/")
    assert "https://github.com/Sarika1205/Deci-Breath" in ua
    assert "@" not in ua and "python-httpx" not in ua


def test_reverse_label_parts_and_cache(live: _Upstream) -> None:
    live.nominatim["/reverse"] = (
        200,
        {"address": {"road": "MG Road", "suburb": "Ashok Nagar", "city": "Bengaluru"}},
    )
    assert geocode.reverse_label(12.975, 77.606) == "MG Road, Ashok Nagar, Bengaluru"
    assert geocode.reverse_label(12.975, 77.606, max_parts=2) == "MG Road, Ashok Nagar"
    assert len(live.calls) == 1
    live.nominatim["/reverse"] = (200, {"error": "Unable to geocode"})
    live.photon["/reverse"] = (200, {"type": "FeatureCollection", "features": []})
    assert geocode.reverse_label(8.0, 93.0) is None
    assert geocode.reverse_label(8.0, 93.0) is None
    assert live.hosts()[1:] == ["nominatim", "photon"]  # "no name here" is cached too
    ttl = live.cache[f"rev3:en:{8.0:.4f},{93.0:.4f}"][1]
    assert ttl == geocode.MISS_TTL


def test_search_falls_back_to_photon_and_keeps_india_only(live: _Upstream) -> None:
    live.nominatim["/search"] = (403, "<html>Access blocked</html>")
    live.photon["/api"] = (
        200,
        {
            "type": "FeatureCollection",
            "features": [
                _photon_feature(
                    77.2195,
                    28.6315,
                    name="Connaught Place",
                    city="New Delhi",
                    state="Delhi",
                    country="India",
                    countrycode="IN",
                    postcode="110001",
                ),
                _photon_feature(
                    74.3436,
                    31.5497,
                    name="Connaught Place",
                    city="Lahore",
                    country="Pakistan",
                    countrycode="PK",
                ),
            ],
        },
    )
    found = geocode.search("Connaught Place")
    assert found == [
        geocode.Place(
            lat=28.6315, lon=77.2195, label="Connaught Place, New Delhi, Delhi, 110001, India"
        )
    ]
    assert live.hosts() == ["nominatim", "photon"]
    photon = live.calls[1].url.params
    assert photon["bbox"] == "68.0,6.5,97.5,37.2"
    assert photon["q"] == "Connaught Place"
    key = next(k for k in live.cache if k.startswith("geo3:"))
    assert live.cache[key][1] == geocode.FALLBACK_HIT_TTL


def test_city_search_passes_the_city_box_to_photon(live: _Upstream) -> None:
    live.nominatim["/search"] = (503, {"error": "busy"})
    live.photon["/api"] = (200, {"type": "FeatureCollection", "features": []})
    assert geocode.search("Adyar", viewbox=(80.1, 12.85, 80.33, 13.2)) == []
    assert live.calls[1].url.params["bbox"] == "80.1,12.85,80.33,13.2"


def test_empty_primary_answer_asks_photon_then_caches_the_miss_briefly(live: _Upstream) -> None:
    live.nominatim["/search"] = (200, [])
    live.photon["/api"] = (200, {"type": "FeatureCollection", "features": []})
    assert geocode.search("Nowhere Nagar") == []
    assert geocode.search("Nowhere Nagar") == []
    assert live.hosts() == ["nominatim", "photon", "openmeteo"]
    key = next(k for k in live.cache if k.startswith("geo3:"))
    assert live.cache[key][1] == geocode.MISS_TTL


def test_breaker_skips_a_failed_provider_until_it_cools_down(
    live: _Upstream, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [1000.0]
    monkeypatch.setattr(geocode.time, "monotonic", lambda: now[0])
    live.nominatim["/search"] = (429, {"error": "rate limited"})
    hit = {
        "type": "FeatureCollection",
        "features": [
            _photon_feature(80.27, 13.08, name="Chennai Central", city="Chennai", countrycode="IN")
        ],
    }
    live.photon["/api"] = (200, hit)
    assert geocode.search("Chennai Central")[0].label == "Chennai Central, Chennai"
    assert not geocode.provider_available(geocode.NOMINATIM)
    geocode.search("Egmore station")  # a new query: Nominatim is skipped, not retried
    assert live.hosts() == ["nominatim", "photon", "photon"]
    now[0] += geocode.BREAKER_S + 1
    live.nominatim["/search"] = (200, [{"lat": "13.07", "lon": "80.26", "display_name": "Egmore"}])
    assert geocode.search("Egmore")[0].label == "Egmore"
    assert live.hosts()[-1] == "nominatim"


def test_every_provider_down_raises_and_is_not_cached(live: _Upstream) -> None:
    live.nominatim["/search"] = (502, "bad gateway")
    live.photon["/api"] = (200, "<html>not json</html>")
    with pytest.raises(geocode.GeocodeUnavailableError):
        geocode.search("Mylapore")
    assert live.cache == {}
    with pytest.raises(geocode.GeocodeUnavailableError):
        geocode.search("Mylapore")
    assert len(live.calls) == 3  # all breakers open: the second search costs nothing upstream


def test_fallbacks_can_be_switched_off(live: _Upstream, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "photon_url", "")
    monkeypatch.setattr(get_settings(), "openmeteo_geocode_url", "")
    live.nominatim["/search"] = (500, "oops")
    with pytest.raises(geocode.GeocodeUnavailableError):
        geocode.search("Mylapore")
    assert live.hosts() == ["nominatim"]


def _om(name: str, lat: float, lon: float, cc: str = "IN", **extra: Any) -> dict[str, Any]:
    return {"name": name, "latitude": lat, "longitude": lon, "country_code": cc, **extra}


def test_search_falls_back_to_open_meteo_when_osm_services_are_blocked(live: _Upstream) -> None:
    live.nominatim["/search"] = (403, "<html>Access blocked</html>")
    live.photon["/api"] = (403, "<html>Access blocked</html>")
    live.openmeteo["/v1/search"] = (
        200,
        {
            "results": [
                _om(
                    "Koramangala",
                    12.9352,
                    77.6245,
                    admin1="Karnataka",
                    admin2="Bengaluru Urban",
                ),
                _om("Bengaluru", 12.97, 77.59, admin1="Karnataka", admin2="Bengaluru"),
                _om("Koramangala", 33.0, 70.0, cc="PK", admin1="Punjab"),
            ]
        },
    )
    found = geocode.search("Koramangala", limit=5)
    assert found == [
        geocode.Place(lat=12.9352, lon=77.6245, label="Koramangala, Bengaluru Urban, Karnataka"),
        geocode.Place(lat=12.97, lon=77.59, label="Bengaluru, Karnataka"),  # admin2 de-duplicated
    ]
    assert live.hosts() == ["nominatim", "photon", "openmeteo"]
    params = live.calls[2].url.params
    assert live.calls[2].url.path == "/v1/search"
    assert params["name"] == "Koramangala"
    assert params["countryCode"] == "IN"
    assert params["language"] == "en"
    assert params["count"] == "5"
    key = next(k for k in live.cache if k.startswith("geo3:"))
    assert live.cache[key][1] == geocode.FALLBACK_HIT_TTL


def test_open_meteo_retries_the_first_comma_part(live: _Upstream) -> None:
    live.nominatim["/search"] = (403, "blocked")
    live.photon["/api"] = (403, "blocked")
    answers = iter(
        [
            {"generationtime_ms": 0.5},  # no "results": nothing matches "Adyar, Chennai"
            {"results": [_om("Adyar", 13.0012, 80.2565, admin1="Tamil Nadu", admin2="Chennai")]},
        ]
    )
    live.openmeteo = {}
    seen: list[str] = []
    handler = live.handler

    def scripted(request: httpx.Request) -> httpx.Response:
        if request.url.host == "openmeteo.test":
            live.calls.append(request)
            seen.append(request.url.params["name"])
            return httpx.Response(200, json=next(answers))
        return handler(request)

    live.handler = scripted  # type: ignore[method-assign]
    found = geocode.search("Adyar, Chennai")
    assert found == [geocode.Place(lat=13.0012, lon=80.2565, label="Adyar, Chennai, Tamil Nadu")]
    assert seen == ["Adyar, Chennai", "Adyar"]


def test_open_meteo_honours_the_city_box(live: _Upstream) -> None:
    live.nominatim["/search"] = (403, "blocked")
    live.photon["/api"] = (403, "blocked")
    box = (80.1, 12.85, 80.33, 13.2)  # Chennai
    live.openmeteo["/v1/search"] = (
        200,
        {
            "results": [
                _om("Anna Nagar", 9.92, 78.14, admin1="Tamil Nadu", admin2="Madurai"),
                _om("Anna Nagar", 13.085, 80.21, admin1="Tamil Nadu", admin2="Chennai"),
            ]
        },
    )
    found = geocode.search("Anna Nagar", viewbox=box, limit=1)
    assert found == [geocode.Place(lat=13.085, lon=80.21, label="Anna Nagar, Chennai, Tamil Nadu")]
    assert int(live.calls[2].url.params["count"]) >= 10  # over-ask, then filter to the box
    # Only matches outside the box: an empty answer, not a place in another city.
    live.openmeteo["/v1/search"] = (
        200,
        {"results": [_om("Gandhi Nagar", 9.9, 78.1, admin1="Tamil Nadu", admin2="Madurai")]},
    )
    assert geocode.search("Gandhi Nagar", viewbox=box) == []


def test_reverse_never_asks_open_meteo(live: _Upstream) -> None:
    live.nominatim["/reverse"] = (403, "blocked")
    live.photon["/reverse"] = (403, "blocked")
    assert geocode.reverse_label(13.0, 80.2) is None
    assert "openmeteo" not in live.hosts()


def test_reverse_falls_back_to_photon_and_never_raises(live: _Upstream) -> None:
    live.nominatim["/reverse"] = (403, "blocked")
    live.photon["/reverse"] = (
        200,
        {
            "type": "FeatureCollection",
            "features": [
                _photon_feature(
                    76.21,
                    9.6,
                    name="Shop",
                    street="Main Road",
                    district="Kumily",
                    county="Idukki",
                    state="Kerala",
                    countrycode="IN",
                )
            ],
        },
    )
    assert geocode.reverse_label(9.6, 76.21) == "Main Road, Kumily, Idukki"
    assert live.calls[1].url.params["lat"] == "9.60000"
    # A point Photon places outside India gets no name, and a total outage is just None.
    live.photon["/reverse"] = (
        200,
        {
            "type": "FeatureCollection",
            "features": [
                _photon_feature(88.0, 27.0, street="Somewhere", city="Ilam", countrycode="NP")
            ],
        },
    )
    assert geocode.reverse_label(27.0, 88.0) is None
    live.photon["/reverse"] = (500, "down")
    assert geocode.reverse_label(10.0, 77.0) is None


def test_stub_mode_never_touches_the_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_network(*_: Any, **__: Any) -> None:
        raise AssertionError("stub geocoder made a network call")

    monkeypatch.setattr(geocode, "_is_stub", lambda: True)
    monkeypatch.setattr(geocode, "client", no_network)
    assert geocode.search("Adyar")
    assert geocode.reverse_label(13.0, 80.2) == geocode.STUB_REVERSE_LABEL
