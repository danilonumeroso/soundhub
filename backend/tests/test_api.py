import io
import asyncio
import wave
import pytest

from fastapi.testclient import TestClient

from soundhub_api.config import Settings
from soundhub_api.integrations.receivers import Capabilities, ControlResult, Receiver
from soundhub_api.main import app, create_app
from soundhub_api.media import MediaLibrary


def test_receiver_endpoint_is_explicitly_unavailable_by_default():
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get("/api/v1/receivers")

    assert response.status_code == 200
    assert response.json() == {"status": "unavailable", "code": "not_configured", "devices": []}


def test_library_and_player_routes_report_empty_and_unavailable_state(tmp_path):
    test_app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    with TestClient(test_app, base_url="http://127.0.0.1") as client:
        assets = client.get("/api/v1/assets")
        player = client.get("/api/v1/player")

    assert assets.status_code == 200
    assert assets.json() == {"assets": []}
    assert player.status_code == 200
    assert player.json() == {"status": "unavailable", "current_asset_id": None,
        "position_seconds": None, "duration_seconds": None, "code": "engine_unavailable"}


def test_upload_route_is_disabled_with_any_content_type(tmp_path):
    test_app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    with TestClient(test_app, base_url="http://127.0.0.1") as client:
        response = client.post("/api/v1/assets", content=b"audio", headers={
            "origin": "http://127.0.0.1", "x-filename": "track.wav", "content-type": "audio/wav"})

    assert response.status_code == 410
    assert response.json()["detail"] == "upload_disabled"


def test_disabled_upload_never_invokes_importer(tmp_path, monkeypatch):
    async def imported(self, filename, chunks):
        pytest.fail('Disabled upload invoked importer')

    monkeypatch.setattr(MediaLibrary, "import_stream", imported)
    test_app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    with TestClient(test_app, base_url="http://127.0.0.1") as client:
        response = client.post("/api/v1/assets", content=b"content", headers={
            "origin": "http://127.0.0.1", "x-filename": "%E6%97%A5%E6%9C%AC%E8%AA%9E.wav",
            "content-type": "application/octet-stream"})

    assert response.status_code == 410
    assert response.json()["detail"] == "upload_disabled"


def test_disabled_upload_rejects_streams_without_consuming_them(tmp_path, monkeypatch):
    received = []
    async def imported(self, filename, chunks):
        received.append(b''.join([chunk async for chunk in chunks]))
        return {'name': filename}
    monkeypatch.setattr(MediaLibrary, 'import_stream', imported)
    test_app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    headers = {'content-type': 'application/octet-stream', 'x-filename': 'track.wav'}
    with TestClient(test_app, base_url='http://127.0.0.1') as client:
        exact = client.post('/api/v1/assets', content=b'12345', headers=headers)
        declared_excess = client.post('/api/v1/assets', content=b'123456', headers=headers)
        streamed_excess = client.post('/api/v1/assets', content=iter([b'123', b'456']), headers=headers)
    for response in (exact, declared_excess, streamed_excess):
        assert response.status_code == 410
        assert response.json()['detail'] == 'upload_disabled'
    assert received == []


def test_imported_asset_can_be_submitted_to_music_player(tmp_path):
    class Coordinator:
        writer = object()
        snapshot = {"engine_instance_id": "engine-test"}

        async def submit(self, command_id, kind, payload):
            assert kind == "play_asset"
            assert set(payload) == {"asset_id"}
            return {"command_id": command_id, "status": "applied", "code": None}

        async def close(self):
            pass

    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b"\x00\x00" * 800)
    test_app = create_app(Settings(_env_file=None, data_dir=tmp_path), coordinator_override=Coordinator())
    headers = {"origin": "http://127.0.0.1", "content-type": "application/octet-stream"}
    with TestClient(test_app, base_url="http://127.0.0.1") as client:
        async def chunks():
            yield output.getvalue()
        asset = asyncio.run(test_app.state.media_library.import_stream('track.wav', chunks()))
        listing = client.get("/api/v1/assets").json()["assets"]
        played = client.post("/api/v1/commands", json={"command_id": "play-1", "type": "play_asset", "payload": {"asset_id": asset["id"]}}, headers={"origin": "http://127.0.0.1"})

    assert listing[0]["id"] == asset["id"]
    assert played.status_code == 200
    assert played.json()["status"] == "applied"


def test_trigger_does_not_claim_success_without_engine():
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.post("/api/v1/commands", json={"type": "trigger_effect", "payload": {"asset_id": "00000000-0000-0000-0000-000000000001", "gain": 1}}, headers={"origin": "http://127.0.0.1"})

    assert response.status_code == 503
    assert response.json()["detail"] == "engine_unavailable"


def test_mutation_rejects_cross_origin_request():
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.post("/api/v1/commands", json={"type": "trigger_effect", "payload": {"binding_id": "test"}}, headers={"origin": "https://example.invalid"})

    assert response.status_code == 403
    assert response.json()["detail"] == "origin_mismatch"


@pytest.mark.parametrize("origin, expected", [
    ("http://127.0.0.1:5174", 503),
    ("http://127.0.0.1", 503),
    ("http://127.0.0.1:5173", 403),
    ("http://localhost:5174", 403),
    ("http://127.0.0.1:5175", 403),
    ("https://example.invalid", 403),
    ("http://user@127.0.0.1:5174", 403),
    ("http://127.0.0.1:5174/path", 403),
    ("http://127.0.0.1:bad", 403),
])
def test_configured_frontend_origin_is_exact_and_preserves_same_origin(tmp_path, origin, expected):
    test_app = create_app(Settings(_env_file=None, data_dir=tmp_path,
        frontend_origin="http://127.0.0.1:5174"))
    with TestClient(test_app, base_url="http://127.0.0.1") as client:
        response = client.post("/api/v1/commands", json={"type": "request_snapshot", "payload": {}},
            headers={"origin": origin})
    assert response.status_code == expected
    assert response.json()["detail"] == ("engine_unavailable" if expected == 503 else "origin_mismatch")


def test_command_route_forwards_engine_rejection_without_claiming_success():
    class Coordinator:
        writer = object()
        snapshot = {"engine_instance_id": "engine-test"}

        async def submit(self, command_id, kind, payload):
            assert kind == "trigger_effect" and payload == {"asset_id": "00000000-0000-0000-0000-000000000001", "gain": 1}
            return {"command_id": command_id, "status": "rejected", "code": "asset_not_ready"}

        async def close(self):
            pass

    test_app = create_app(Settings(_env_file=None), coordinator_override=Coordinator())
    with TestClient(test_app, base_url="http://127.0.0.1") as client:
        response = client.post("/api/v1/commands", json={"command_id": "click-1", "type": "trigger_effect", "payload": {"asset_id": "00000000-0000-0000-0000-000000000001", "gain": 1}}, headers={"origin": "http://127.0.0.1:5173"})

    assert response.status_code == 200
    assert response.json()["status"] == "rejected"
    assert response.json()["code"] == "asset_not_ready"


def test_receiver_route_serializes_provider_neutral_capabilities():
    class Control:
        status, code = "ready", "snapshot_current"

        async def refresh(self):
            return (Receiver("device-stable", "adapter", "Cucina", Capabilities(volume=True), True, 40, False),)

        async def set_volume(self, device_id, value):
            return ControlResult("applied", "receiver_control_applied")

        async def set_mute(self, device_id, value):
            return ControlResult("applied", "receiver_control_applied")

        async def close(self):
            pass

    test_app = create_app(Settings(_env_file=None), receiver_control_override=Control())
    with TestClient(test_app, base_url="http://127.0.0.1") as client:
        listing = client.get("/api/v1/receivers")
        controlled = client.post("/api/v1/receivers/device-stable/control", json={"volume_percent": 70}, headers={"origin": "http://127.0.0.1"})

    assert listing.status_code == 200
    device = listing.json()["devices"][0]
    assert device["id"] == "device-stable" and device["capabilities"]["volume"] is True
    assert controlled.json()["results"][0]["status"] == "applied"
