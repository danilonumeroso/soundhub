from fastapi.testclient import TestClient

from soundhub_api.main import app


def test_health_reports_unavailable_integrations() -> None:
    response = TestClient(app).get("/api/v1/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["integrations"]["audio_engine"]["status"] == "unavailable"
    output = payload["integrations"]["audio_output"]
    assert output["status"] == "unavailable"
    assert output["provider"] is None
