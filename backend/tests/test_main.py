"""App shell: unknown API paths are JSON 404s, everything else falls back to the web app."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient


def _web_app(tmp_path: Path) -> TestClient:
    from decibreath.main import mount_web

    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path / "index.html").write_text("<!doctype html><title>Deci-Breath</title>")
    (tmp_path / "robots.txt").write_text("User-agent: *")
    app = FastAPI()

    @app.get("/api/v1/ping")
    def ping() -> dict[str, str]:
        return {"pong": "yes"}

    mount_web(app, tmp_path)
    return TestClient(app)


def test_unknown_api_paths_are_json_404_not_the_spa(tmp_path: Path) -> None:
    c = _web_app(tmp_path)
    for path in ("/api/v1/nonexistent", "/api/public/v1/nope", "/api", "/api/"):
        r = c.get(path)
        assert r.status_code == 404, path
        assert r.headers["content-type"].startswith("application/json"), path
        assert r.json() == {"detail": "Not Found"}, path
    for method in ("post", "patch", "delete"):
        r = getattr(c, method)("/api/v1/nonexistent")
        assert r.status_code == 404, method
        assert r.json() == {"detail": "Not Found"}, method
    assert c.get("/api/v1/ping").json() == {"pong": "yes"}


def test_spa_fallback_and_static_files(tmp_path: Path) -> None:
    c = _web_app(tmp_path)
    page = c.get("/map/chennai")
    assert page.status_code == 200 and "<title>Deci-Breath</title>" in page.text
    assert c.get("/").status_code == 200
    assert c.get("/robots.txt").text == "User-agent: *"
    assert c.get("/assets/app.js").status_code == 200
    # Path traversal never escapes the build directory; it just gets the shell.
    assert "<title>Deci-Breath</title>" in c.get("/..%2F..%2Fetc%2Fpasswd").text
    # "apiary" is a client route, not the API.
    assert c.get("/apiary").status_code == 200


def test_main_app_unknown_api_path_is_json_404() -> None:
    from decibreath.main import app

    r = TestClient(app, base_url="http://testserver").get("/api/v1/nonexistent")
    assert r.status_code == 404
    assert r.json() == {"detail": "Not Found"}
