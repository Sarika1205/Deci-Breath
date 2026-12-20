"""`decibreath.ingest.load.bootstrap` builds each missing city model, without a database."""

import sys
import types
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from decibreath.ingest import load


class _FakeDb:
    def scalar(self, _stmt: Any) -> int:
        return 1  # data already loaded


@pytest.fixture
def fakes(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[str]]:
    calls: dict[str, list[str]] = {"run": [], "admin": [], "load": []}

    @contextmanager
    def session() -> Iterator[_FakeDb]:
        yield _FakeDb()

    def run_all(city: str | None) -> list[dict[str, Any]]:
        assert city is not None, "bootstrap must build one city at a time"
        calls["run"].append(city)
        if city == "bengaluru":
            raise RuntimeError("killed")
        return [{"city": city}]

    pipeline = types.ModuleType("decibreath.ml.pipeline")
    pipeline.run_all = run_all  # type: ignore[attr-defined]
    users = types.ModuleType("decibreath.auth.users")
    users.ensure_bootstrap_admin = lambda: calls["admin"].append("x")  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "decibreath.ml.pipeline", pipeline)
    monkeypatch.setitem(sys.modules, "decibreath.auth.users", users)
    monkeypatch.setattr(load, "new_session", session)
    monkeypatch.setattr(load, "load_all", lambda: calls["load"].append("x"))
    return calls


def test_builds_only_the_cities_without_a_model(
    fakes: dict[str, list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Built cities are skipped: only the ones without a model are attempted.
    monkeypatch.setattr(load, "cities_without_model", lambda db: ["delhi"])
    load.bootstrap()
    assert fakes["run"] == ["delhi"] and fakes["admin"] == ["x"] and fakes["load"] == []


def test_one_failed_city_does_not_stop_the_others(
    fakes: dict[str, list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(load, "cities_without_model", lambda db: ["bengaluru", "chennai"])
    with pytest.raises(RuntimeError, match="bengaluru"):
        load.bootstrap()
    assert fakes["run"] == ["bengaluru", "chennai"]
    assert fakes["admin"] == ["x"]  # the admin account is still ensured


def test_nothing_missing_builds_nothing(
    fakes: dict[str, list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(load, "cities_without_model", lambda db: [])
    load.bootstrap()
    assert fakes["run"] == [] and fakes["admin"] == ["x"]
