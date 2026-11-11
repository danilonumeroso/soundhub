"""Configuration defaults remain stable across documented launch locations."""

from soundhub_api.config import PROJECT_ROOT, Settings
import pytest


def test_project_paths_do_not_depend_on_working_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    settings = Settings(_env_file=None)
    assert settings.data_dir == PROJECT_ROOT / "data"
    assert Settings.model_config["env_file"] == PROJECT_ROOT / ".env"


def test_snapcast_endpoint_must_be_loopback_jsonrpc():
    assert Settings(snapcast_jsonrpc_url="http://127.0.0.1:1780/jsonrpc").snapcast_jsonrpc_url.endswith("/jsonrpc")
    with pytest.raises(ValueError, match="loopback"):
        Settings(snapcast_jsonrpc_url="http://192.168.1.50:1780/jsonrpc")


@pytest.mark.parametrize("origin", ["http://127.0.0.1:5174", "http://localhost:5174", "http://[::1]:5174"])
def test_frontend_origin_accepts_explicit_loopback_origin(origin, monkeypatch):
    monkeypatch.setenv("SOUNDHUB_FRONTEND_ORIGIN", origin)
    assert Settings(_env_file=None).frontend_origin == origin


@pytest.mark.parametrize("origin", [
    "*", "null", "https://127.0.0.1:5174", "http://example.com:5174",
    "http://127.0.0.1:5174/", "http://127.0.0.1:5174/path",
    "http://user@127.0.0.1:5174", "http://user:pass@127.0.0.1:5174",
    "http://127.0.0.1:5174?query", "http://127.0.0.1:5174#fragment",
    "http://127.0.0.1:bad", "http://127.0.0.1:65536", "http://127.0.0.1:0",
    "http://127.0.0.1:", " http://127.0.0.1:5174", "http://[::1",
])
def test_frontend_origin_rejects_invalid_or_nonlocal_values(origin):
    with pytest.raises(ValueError, match="loopback HTTP origin"):
        Settings(_env_file=None, frontend_origin=origin)


def test_empty_frontend_origin_keeps_legacy_default():
    assert Settings(_env_file=None, frontend_origin="").frontend_origin is None
