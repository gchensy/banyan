"""The exported UI on the API's port: which paths are files, which fall back, which never do."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx import Response

from banyan import webui
from banyan.config import Settings
from banyan.db.base import Database
from banyan.main import create_app

INDEX = "<!DOCTYPE html><html><body>banyan</body></html>"
CHUNK = "/_next/static/chunks/app-1a2b3c.js"


@pytest.fixture
def export(tmp_path: Path) -> Path:
    """A small stand-in for web/out, with a file outside it that must never be served."""
    root = tmp_path / "out"
    (root / "_next/static/chunks").mkdir(parents=True)
    (root / "index.html").write_text(INDEX)
    (root / "index.txt").write_text("rsc payload")
    (root / "icon.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"/>')
    (root / CHUNK.lstrip("/")).write_text("console.log('banyan')")
    (tmp_path / "secret").write_text("not for the browser")
    return root


def _client(db: Database, tmp_path: Path, **settings: Any) -> TestClient:
    app = create_app(Settings(run_worker=False, data_dir=tmp_path / "data", **settings), db)
    return TestClient(app, base_url="http://127.0.0.1:8010", follow_redirects=False)


@pytest.fixture
def client(db: Database, tmp_path: Path, export: Path) -> Iterator[TestClient]:
    with _client(db, tmp_path, web_dir=export) as client:
        yield client


def _is_index(response: Response) -> bool:
    return (
        response.status_code == 200
        and response.text == INDEX
        and response.headers["content-type"].startswith("text/html")
        and response.headers["cache-control"] == "no-cache"
    )


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/contents/123",
        "/contents/a%20b/",
        "/settings/channels?tab=x",
        "/apix",
        "/mcpanel",
        "/_nextish",
        # A dot in the last segment is not a file extension unless it names a static asset.
        "/accounts/ana.smith",
        "/accounts/v1.2",
        "/settings.backup",
    ],
)
def test_ui_paths_fall_back_to_index_html(client: TestClient, path: str) -> None:
    assert _is_index(client.get(path))


def test_head_on_a_deep_link(client: TestClient) -> None:
    response = client.head("/contents/123")
    assert response.status_code == 200 and response.content == b""
    assert response.headers["content-type"].startswith("text/html")


def test_files_are_served_as_files(client: TestClient) -> None:
    payload = client.get("/index.txt")
    assert payload.status_code == 200 and payload.text == "rsc payload"
    assert payload.headers["cache-control"] == "no-cache"
    assert client.get("/icon.svg").headers["content-type"] == "image/svg+xml"
    assert _is_index(client.get("/index.html"))


def test_hashed_assets_are_cached_for_a_year(client: TestClient) -> None:
    chunk = client.get(CHUNK)
    assert chunk.status_code == 200 and chunk.text == "console.log('banyan')"
    assert chunk.headers["content-type"].startswith("text/javascript")
    assert chunk.headers["cache-control"] == "public, max-age=31536000, immutable"


@pytest.mark.parametrize(
    "path",
    [
        "/_next/static/chunks/gone-9z8y.js",  # a missing chunk must not be parsed as HTML
        "/_next/static/chunks/gone",
        "/_next/data",
        "/_next",
        "/favicon.ico",  # browsers ask for it unprompted
        "/FAVICON.ICO",
        "/contents/123.txt",  # what <Link> fetches; the export has no such payload
        "/apple-touch-icon.png",
        "/manifest.webmanifest",
        "/old-page.html",
    ],
)
def test_missing_files_are_404_not_html(client: TestClient, path: str) -> None:
    response = client.get(path)
    assert response.status_code == 404 and response.json()["error"]["code"] == "NOT_FOUND"


@pytest.mark.parametrize("path", ["/%2e%2e/secret", "/_next/..%2f..%2fsecret", "/..%2fsecret"])
def test_paths_cannot_leave_the_export(client: TestClient, path: str) -> None:
    response = client.get(path)
    assert "not for the browser" not in response.text
    assert response.status_code in (200, 404)  # the app shell, or nothing


@pytest.mark.parametrize("method", ["GET", "POST", "DELETE"])
@pytest.mark.parametrize("path", ["/api", "/api/", "/api/v1/nope", "/api/v2/health", "/mcp/x"])
def test_api_and_mcp_never_fall_back(client: TestClient, method: str, path: str) -> None:
    response = client.request(method, path)
    assert response.status_code == 404 and response.json()["error"]["code"] == "NOT_FOUND"


@pytest.mark.parametrize("method", ["GET", "POST", "DELETE"])
def test_mcp_endpoint_never_falls_back_to_ui(
    client: TestClient, db: Database, tmp_path: Path, export: Path, method: str
) -> None:
    # Mounted Streamable HTTP /mcp rejects unauthenticated calls with JSON 401, never index.html.
    response = client.request(method, "/mcp")
    assert response.status_code == 401 and response.json()["error"]["code"] == "UNAUTHENTICATED"
    assert not response.headers["content-type"].startswith("text/html")

    # Even when Streamable HTTP MCP is disabled, /mcp returns JSON 404, never index.html.
    with _client(db, tmp_path, web_dir=export, mcp_http_enabled=False) as disabled:
        off = disabled.request(method, "/mcp")
        assert off.status_code == 404 and off.json()["error"]["code"] == "MCP_HTTP_DISABLED"
        assert not off.headers["content-type"].startswith("text/html")


def test_api_routes_behave_as_before(client: TestClient) -> None:
    assert client.get("/api/v1/health").json()["status"] == "ok"
    # A route that matches the path but not the method still wins over the UI.
    wrong_method = client.post("/api/v1/health")
    assert wrong_method.status_code == 405 and wrong_method.json()["error"]["code"] == "METHOD_NOT_ALLOWED"
    redirect = client.get("/api/v1/health/")
    assert redirect.status_code == 307 and redirect.headers["location"].endswith("/api/v1/health")
    assert client.get("/api/openapi.json").status_code == 200
    assert client.get("/api/docs").headers["content-type"].startswith("text/html")


def test_ui_paths_answer_only_get_and_head(client: TestClient) -> None:
    for path in ("/", "/contents/123", "/index.html"):
        response = client.post(path)
        assert response.status_code == 405 and response.json()["error"]["code"] == "METHOD_NOT_ALLOWED"


def test_unchanged_files_revalidate_to_304(client: TestClient) -> None:
    etag = client.get("/").headers["etag"]
    again = client.get("/contents/123", headers={"if-none-match": etag})
    assert again.status_code == 304 and again.headers["cache-control"] == "no-cache"


def test_request_guards_cover_the_ui(client: TestClient) -> None:
    response = client.get("/contents/123", headers={"host": "evil.example"})
    assert response.status_code == 400 and response.json()["error"]["code"] == "INVALID_HOST"
    # Per-router body limits still apply with the UI installed.
    too_big = client.post(
        "/api/v1/auth/login", content=b"x" * (1024 * 1024 + 1), headers={"content-type": "application/json"}
    )
    assert too_big.status_code == 413 and too_big.json()["error"]["code"] == "REQUEST_TOO_LARGE"


def test_without_an_export_ui_paths_say_how_to_build_it(
    db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(webui, "PACKAGE_DIR", tmp_path / "nothing")
    with _client(db, tmp_path) as client:
        missing = client.get("/contents/123")
        assert missing.status_code == 404 and "pnpm build" in missing.json()["error"]["message"]
        assert client.get("/api/v1/health").status_code == 200
        assert "pnpm build" not in client.get("/api/v1/nope").json()["error"]["message"]


def test_a_bundled_export_is_used_when_web_dir_is_unset(
    db: Database, tmp_path: Path, export: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(webui, "PACKAGE_DIR", export)
    with _client(db, tmp_path) as client:
        assert _is_index(client.get("/contents/123"))


def test_a_web_dir_without_an_export_fails_at_start_up(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="no index.html"):
        create_app(Settings(run_worker=False, data_dir=tmp_path / "data", web_dir=tmp_path))


def test_an_empty_web_dir_setting_means_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BANYAN_WEB_DIR", "")
    assert Settings().web_dir is None
