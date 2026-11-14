from fastapi.testclient import TestClient

from soundhub_api.config import Settings
from soundhub_api.main import create_app


def settings_for(tmp_path, dist):
    return Settings(data_dir=tmp_path / "data", media_root=tmp_path / "media", frontend_dist=dist, _env_file=None)


def test_built_frontend_is_served_next_to_the_api(tmp_path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><title>SoundHub</title>")

    with TestClient(create_app(settings_for(tmp_path, dist))) as client:
        page = client.get("/")
        health = client.get("/api/v1/health")

    assert page.status_code == 200 and "SoundHub" in page.text
    # API routes keep priority over the static mount.
    assert health.status_code == 200 and health.json()["status"] == "ok"


def test_frontend_is_not_mounted_without_a_built_index(tmp_path) -> None:
    empty = tmp_path / "dist"
    empty.mkdir()

    with TestClient(create_app(settings_for(tmp_path, empty))) as client:
        assert client.get("/").status_code == 404
        assert client.get("/api/v1/health").status_code == 200


def test_empty_frontend_dist_setting_means_disabled(tmp_path) -> None:
    settings = Settings(data_dir=tmp_path / "data", media_root=tmp_path / "media", frontend_dist="", _env_file=None)

    assert settings.frontend_dist is None
