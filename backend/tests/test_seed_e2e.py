"""`decibreath seed-e2e`: the accounts, model and case the Playwright suite relies on."""

import json
from typing import Any

import pytest

from decibreath import seed_e2e
from decibreath.auth.passwords import password_problems


def test_contract_password_meets_policy() -> None:
    for email, _, _ in seed_e2e.E2E_USERS:
        assert password_problems(seed_e2e.E2E_PASSWORD, email) == []


def test_seed_is_idempotent_and_usable(
    client: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from decibreath.cli import main
    from decibreath.ml import pipeline

    monkeypatch.setattr(pipeline, "reverse_label", lambda lat, lon, **_: "Test Road, Test Nagar")
    assert main(["seed-e2e"]) == 0
    first = json.loads(capsys.readouterr().out)
    assert first["city"]["source"] == "synthetic"
    assert {u["email"]: u["role"] for u in first["users"]} == {
        "citizen@decibreath.test": "citizen",
        "contributor@decibreath.test": "contributor",
        "official@decibreath.test": "official",
        "admin@decibreath.test": "admin",
    }
    assert all(u["created"] for u in first["users"])
    case = first["case"]
    assert case["created"] and case["status"] == "new" and case["city"] == "chennai"
    assert (case["lat"], case["lon"]) == (13.0418, 80.2337)

    second = seed_e2e.run()
    assert second["city"] == {**first["city"], "source": "existing"}
    assert not any(u["created"] for u in second["users"])
    assert second["case"]["id"] == case["id"] and not second["case"]["created"]

    # Every seeded account can sign in with the contract password.
    for email, role, _ in seed_e2e.E2E_USERS:
        r = client.post(
            "/api/v1/auth/login", json={"email": email, "password": seed_e2e.E2E_PASSWORD}
        )
        assert r.status_code == 200, (email, r.text)
        assert r.json()["role"] == role.value and r.json()["email_verified"]
        assert client.get("/api/v1/auth/me").json()["email"] == email
        if role.value == "official":
            queue = client.get("/api/v1/dashboard/chennai/cases").json()
            assert any(c["id"] == case["id"] and c["status"] == "new" for c in queue)
        client.cookies.clear()


def test_seed_refused_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    from decibreath.config import Settings

    prod = Settings(env="prod", geocoder="nominatim", router="osrm")
    monkeypatch.setattr(seed_e2e, "get_settings", lambda: prod)
    with pytest.raises(SystemExit, match="refused"):
        seed_e2e.run()
