from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from banyan.config import Settings
from banyan.db.base import Database
from banyan.main import create_app
from banyan.middleware import host_name


@pytest.fixture
def client(db: Database, tmp_path: Path) -> TestClient:
    settings = Settings(run_worker=False, data_dir=tmp_path)
    return TestClient(create_app(settings, db), base_url="http://127.0.0.1:8010")


def test_health_reports_version_and_dialect(client: TestClient, db: Database) -> None:
    with client:
        response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["database"] == db.dialect


@pytest.mark.parametrize("host", ["localhost:3010", "[::1]:8010", "127.0.0.1"])
def test_loopback_hosts_are_allowed(client: TestClient, host: str) -> None:
    with client:
        assert client.get("/api/v1/health", headers={"host": host}).status_code == 200


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8010", "127.0.0.1.nip.io", ""])
def test_other_hosts_are_rejected(client: TestClient, host: str) -> None:
    with client:
        response = client.get("/api/v1/health", headers={"host": host})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_HOST"


def test_allowed_hosts_can_add_a_public_name(db: Database, tmp_path: Path) -> None:
    settings = Settings(run_worker=False, data_dir=tmp_path, allowed_hosts="127.0.0.1,banyan.example.com")
    with TestClient(create_app(settings, db), base_url="https://banyan.example.com") as client:
        assert client.get("/api/v1/health").status_code == 200


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("LocalHost:8010", "localhost"),
        ("[::1]:8010", "[::1]"),
        ("[::1]", "[::1]"),
        ("example.com", "example.com"),
    ],
)
def test_host_name_parsing(header: str, expected: str) -> None:
    assert host_name(header) == expected


def test_sqlite_url_defaults_to_the_data_dir(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    assert settings.resolved_database_url == f"sqlite:///{(tmp_path / 'banyan.db').resolve()}"
