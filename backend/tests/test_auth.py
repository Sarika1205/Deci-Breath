import re
from typing import Any

from conftest import csrf

PW = "kolam-at-dawn-42"


def test_register_sets_httponly_cookies_and_sends_verification(
    client: Any, mailbox: list[dict[str, str]]
) -> None:
    r = client.post(
        "/api/v1/auth/register",
        json={"email": "Meena@Example.org", "password": PW, "display_name": "Meena"},
    )
    assert r.status_code == 201, r.text
    assert r.json()["email"] == "meena@example.org" and not r.json()["email_verified"]
    cookies = r.headers.get_list("set-cookie")
    assert any(c.startswith("decibreath_at=") and "HttpOnly" in c for c in cookies)
    assert any(
        c.startswith("decibreath_rt=") and "HttpOnly" in c and "Path=/api/v1/auth" in c
        for c in cookies
    )
    token = re.search(r"token=([\w-]+)", mailbox[0]["body"]).group(1)  # type: ignore[union-attr]
    v = client.post("/api/v1/auth/verify", json={"token": token}, headers=csrf(client))
    assert v.json()["email_verified"]
    assert client.post("/api/v1/auth/verify", json={"token": token}).status_code == 400


def test_weak_password_and_duplicate_email(client: Any, make_user: Any) -> None:
    r = client.post(
        "/api/v1/auth/register",
        json={"email": "a@example.org", "password": "short", "display_name": "A"},
    )
    assert r.status_code == 422
    make_user(email="b@example.org")
    r = client.post(
        "/api/v1/auth/register",
        json={"email": "b@example.org", "password": PW, "display_name": "B"},
    )
    assert r.status_code == 409


def test_login_wrong_password(client: Any, make_user: Any) -> None:
    make_user()
    r = client.post(
        "/api/v1/auth/login", json={"email": "asha@example.org", "password": "wrong-password-1"}
    )
    assert r.status_code == 401


def test_refresh_rotates_and_reuse_revokes_family(client: Any, make_user: Any) -> None:
    make_user()
    client.post("/api/v1/auth/login", json={"email": "asha@example.org", "password": PW})
    old_rt = client.cookies.get("decibreath_rt")
    r = client.post("/api/v1/auth/refresh", headers=csrf(client))
    assert r.status_code == 200
    new_rt = client.cookies.get("decibreath_rt")
    assert new_rt != old_rt
    # attacker replays the old token → whole family revoked
    client.cookies.set("decibreath_rt", old_rt, path="/api/v1/auth")
    assert client.post("/api/v1/auth/refresh", headers=csrf(client)).status_code == 401
    client.cookies.set("decibreath_rt", new_rt, path="/api/v1/auth")
    assert client.post("/api/v1/auth/refresh", headers=csrf(client)).status_code == 401


def test_csrf_required_for_cookie_sessions(login: Any) -> None:
    client = login()
    assert client.patch("/api/v1/me", json={"display_name": "Renamed"}).status_code == 403
    assert (
        client.patch(
            "/api/v1/me", json={"display_name": "Renamed"}, headers={"x-csrf-token": "nope"}
        ).status_code
        == 403
    )
    assert (
        client.patch("/api/v1/me", json={"display_name": "Renamed"}, headers=csrf(client)).json()[
            "display_name"
        ]
        == "Renamed"
    )


def test_foreign_origin_refused(client: Any) -> None:
    r = client.post(
        "/api/v1/auth/login",
        json={"email": "x@example.org", "password": PW},
        headers={"origin": "https://evil.example"},
    )
    assert r.status_code == 403


def test_logout_ends_session(login: Any) -> None:
    client = login()
    assert client.post("/api/v1/auth/logout", headers=csrf(client)).status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401


def test_password_reset_revokes_sessions(
    client: Any, make_user: Any, mailbox: list[dict[str, str]]
) -> None:
    make_user()
    client.post("/api/v1/auth/login", json={"email": "asha@example.org", "password": PW})
    access = client.cookies.get("decibreath_at")
    assert (
        client.post("/api/v1/auth/password/forgot", json={"email": "asha@example.org"}).status_code
        == 202
    )
    assert (
        client.post(
            "/api/v1/auth/password/forgot", json={"email": "nobody@example.org"}
        ).status_code
        == 202
    )
    assert len(mailbox) == 1
    token = re.search(r"token=([\w-]+)", mailbox[0]["body"]).group(1)  # type: ignore[union-attr]
    r = client.post(
        "/api/v1/auth/password/reset", json={"token": token, "password": "new-monsoon-pass-9"}
    )
    assert r.status_code == 200
    client.cookies.set("decibreath_at", access)
    assert client.get("/api/v1/auth/me").status_code == 401
    ok = client.post(
        "/api/v1/auth/login", json={"email": "asha@example.org", "password": "new-monsoon-pass-9"}
    )
    assert ok.status_code == 200


def test_login_rate_limited(client: Any) -> None:
    codes = [
        client.post(
            "/api/v1/auth/login", json={"email": "z@example.org", "password": "whatever-123"}
        ).status_code
        for _ in range(12)
    ]
    assert codes[-1] == 429 and 401 in codes


def test_delete_account(login: Any) -> None:
    client = login()
    r = client.request(
        "DELETE",
        "/api/v1/me",
        json={"password": PW, "confirm": "delete my account"},
        headers=csrf(client),
    )
    assert r.status_code == 200
    assert (
        client.post(
            "/api/v1/auth/login", json={"email": "citizen@example.org", "password": PW}
        ).status_code
        == 401
    )
