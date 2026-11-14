from fastapi.testclient import TestClient

from soundhub_api.config import Settings
from soundhub_api.main import create_app

LAN = "http://raspberrypi.local:8000"


def client_for(tmp_path, allow_lan):
    settings = Settings(data_dir=tmp_path / "data", media_root=tmp_path / "media", allow_lan=allow_lan, _env_file=None)
    return TestClient(create_app(settings), base_url=LAN)


def test_lan_hosts_cannot_control_by_default(tmp_path) -> None:
    with client_for(tmp_path, False) as client:
        response = client.post("/api/v1/library/cancel")

    assert response.status_code == 403 and response.json()["detail"] == "local_only"


def test_allow_lan_accepts_same_origin_control(tmp_path) -> None:
    with client_for(tmp_path, True) as client:
        assert client.post("/api/v1/library/cancel").status_code == 200
        assert client.post("/api/v1/library/cancel", headers={"Origin": LAN}).status_code == 200


def test_allow_lan_still_rejects_cross_site_origins(tmp_path) -> None:
    with client_for(tmp_path, True) as client:
        response = client.post("/api/v1/library/cancel", headers={"Origin": "http://evil.example"})

    assert response.status_code == 403 and response.json()["detail"] == "origin_mismatch"
