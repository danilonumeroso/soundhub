"""Local FastAPI boundary for SoundHub's engine and receiver adapters."""

from contextlib import asynccontextmanager
from dataclasses import asdict
import json
import asyncio
from uuid import uuid4
from urllib.parse import urlsplit

import httpx

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field, StrictBool, StrictInt

from soundhub_api.config import get_settings
from soundhub_api.engine.client import Coordinator
from soundhub_api.engine.core import Limits
from soundhub_api.media import MediaError, MediaLibrary
from soundhub_api.playlists import PlaylistStore
from soundhub_api.scenes import SceneStore


def _check_local_mutation(request: Request) -> None:
    """Limit the temporary unauthenticated controller to same-origin loopback.

    SOUNDHUB_ALLOW_LAN=1 lifts only the loopback host requirement (anyone on the network can then
    control playback); the same-origin check below still rejects cross-site browser requests.
    """
    host = (request.url.hostname or "").lower()
    if host not in {"127.0.0.1", "localhost", "::1"} and not request.app.state.allow_lan:
        raise HTTPException(403, "local_only")
    origin = request.headers.get("origin")
    if origin:
        try:
            parsed_origin = urlsplit(origin)
            origin_port = parsed_origin.port
        except ValueError:
            raise HTTPException(403, "origin_mismatch") from None
        same_origin = origin.rstrip("/") == str(request.base_url).rstrip("/")
        frontend_origin = request.app.state.frontend_origin
        local_vite_origin = origin == frontend_origin if frontend_origin else (parsed_origin.scheme == "http" and parsed_origin.hostname == host
                             and origin_port == 5173 and parsed_origin.path == ""
                             and not parsed_origin.query and not parsed_origin.fragment
                             and not parsed_origin.username and not parsed_origin.password)
        if not (same_origin or local_vite_origin):
            raise HTTPException(403, "origin_mismatch")


def create_app(settings_override=None, coordinator_override=None, receiver_control_override=None) -> FastAPI:
    """Create an API instance; overrides support isolated integration tests."""
    settings = settings_override or get_settings()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        coordinator = coordinator_override
        receiver_control = receiver_control_override
        application.state.coordinator = coordinator
        library = MediaLibrary(settings.data_dir, settings.media_root, settings.loudness_target_lufs)
        await asyncio.to_thread(library.initialize)
        # Only the API process measures loudness; the engine just reads the stored results.
        library.start_analysis()
        application.state.media_library = library
        if coordinator is None and settings.engine_socket_path:
            try:
                schema = json.loads(settings.engine_schema_path.read_text())
                coordinator = Coordinator(Limits(), schema)
                application.state.coordinator = coordinator
                await coordinator.connect(settings.engine_socket_path)
            except (OSError, ValueError, KeyError, TypeError, TimeoutError):
                pass
        application.state.receiver_control = receiver_control
        application.state.receiver_status = {"status": "unavailable", "code": "not_configured"}
        if receiver_control is not None:
            application.state.receiver_status = {"status": receiver_control.status, "code": receiver_control.code}
        elif settings.snapcast_jsonrpc_url:
            try:
                from soundhub_api.integrations.snapcast.control import HTTPTransport, SnapcastControl

                receiver_control = SnapcastControl("snapcast", HTTPTransport(settings.snapcast_jsonrpc_url))
                application.state.receiver_control = receiver_control
                await receiver_control.start()
                application.state.receiver_status = {"status": receiver_control.status, "code": receiver_control.code}
            except (ImportError, OSError, ValueError, TimeoutError):
                application.state.receiver_status = {"status": "unavailable", "code": "provider_unavailable"}
        try:
            yield
        finally:
            if coordinator:
                await coordinator.close()
            if receiver_control:
                await receiver_control.close()
            if getattr(application.state, "media_library", None):
                await application.state.media_library.stop_scan()
                await asyncio.to_thread(application.state.media_library.close)

    app = FastAPI(title="SoundHub API", version="0.1.0", description="Local API for controlling a shared audio atmosphere.", lifespan=lifespan)
    app.state.frontend_origin = settings.frontend_origin
    app.state.allow_lan = settings.allow_lan

    class CommandRequest(BaseModel):
        command_id: str = Field(default_factory=lambda: str(uuid4()), min_length=1)
        type: str = "trigger_effect"
        payload: dict = Field(default_factory=dict)

    class ReceiverControlRequest(BaseModel):
        volume_percent: StrictInt | None = Field(default=None, ge=0, le=100)
        muted: StrictBool | None = None

    @app.post("/api/v1/wled/{action}")
    async def control_wled(action: str, request: Request):
        _check_local_mutation(request)
        if action not in {"music", "off"}:
            raise HTTPException(404, "unknown_wled_action")
        if not settings.wled_url:
            raise HTTPException(503, "wled_unconfigured")
        state = {"on": True, "ps": settings.wled_music_preset} if action == "music" else {"on": False}
        try:
            async with httpx.AsyncClient(timeout=3, trust_env=False) as client:
                response = await client.post(settings.wled_url.rstrip("/") + "/json/state", json=state)
                response.raise_for_status()
                if response.json().get("success") is not True:
                    raise ValueError("WLED did not acknowledge state")
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, AttributeError):
            raise HTTPException(502, "wled_command_failed") from None
        return {"accepted": True}

    @app.get("/api/v1/assets", tags=["assets"])
    async def list_assets(request: Request) -> dict[str, object]:
        library = getattr(request.app.state, "media_library", None)
        if library is None:
            return {"assets": []}
        return {"assets": await asyncio.to_thread(library.list_assets)}

    @app.post("/api/v1/assets", tags=["assets"])
    async def import_asset(request: Request) -> dict[str, object]:
        _check_local_mutation(request)
        raise HTTPException(410, "upload_disabled")

    @app.get("/api/v1/library", tags=["assets"])
    async def library_status(request: Request):
        return await asyncio.to_thread(request.app.state.media_library.library_status)

    @app.post("/api/v1/library/refresh", status_code=202, tags=["assets"])
    async def refresh_library(request: Request):
        _check_local_mutation(request)
        try:
            return request.app.state.media_library.start_scan()
        except MediaError as error:
            raise HTTPException(error.status_code, error.code) from error

    @app.post("/api/v1/library/cancel", tags=["assets"])
    async def cancel_library_scan(request: Request):
        _check_local_mutation(request)
        return request.app.state.media_library.cancel_scan()

    @app.get("/api/v1/player", tags=["player"])
    async def get_player(request: Request) -> dict[str, object]:
        coordinator = getattr(request.app.state, "coordinator", None)
        if coordinator is None:
            return {"status": "unavailable", "current_asset_id": None, "position_seconds": None, "duration_seconds": None, "code": "engine_unavailable"}
        try:
            snapshot = await coordinator.refresh()
        except (AttributeError, ConnectionError, OSError, TimeoutError):
            return {"status": "unavailable", "current_asset_id": None, "position_seconds": None, "duration_seconds": None, "code": "engine_unavailable"}
        session = snapshot.get("session", {})
        asset_id = session.get("music_entry_id")
        library = getattr(request.app.state, "media_library", None)
        try:
            asset = await asyncio.to_thread(library.get_asset, asset_id) if library and asset_id else None
        except MediaError:
            asset = None
        position = session.get("music_position_samples")
        return {"status": session.get("status", "idle"), "current_asset_id": asset_id,
                "position_seconds": position / 48000 if isinstance(position, (int, float)) else None,
                "duration_seconds": asset.get("duration_seconds") if asset else None,
                "queue": session.get("music_queue", []), "current_queue_entry_id": session.get("current_queue_entry_id"),
                "loop": session.get("loop", "off"), "shuffle": session.get("shuffle", False),
                "crossfade_seconds": session.get("crossfade_seconds", 0), "error": session.get("music_error"), "session": session}

    @app.get("/api/v1/playlists", tags=["playlists"])
    async def list_playlists(request: Request):
        return {"playlists": await asyncio.to_thread(PlaylistStore(request.app.state.media_library.engine).list)}

    @app.post("/api/v1/playlists", status_code=201, tags=["playlists"])
    async def create_playlist(request: Request):
        _check_local_mutation(request)
        try:
            return await asyncio.to_thread(PlaylistStore(request.app.state.media_library.engine).save, await request.json())
        except MediaError as error:
            raise HTTPException(error.status_code, error.code) from error
        except ValueError:
            raise HTTPException(422, 'invalid_playlist') from None

    @app.put("/api/v1/playlists/{playlist_id}", tags=["playlists"])
    async def update_playlist(playlist_id: str, request: Request):
        _check_local_mutation(request)
        try:
            return await asyncio.to_thread(PlaylistStore(request.app.state.media_library.engine).save, await request.json(), playlist_id)
        except MediaError as error:
            raise HTTPException(error.status_code, error.code) from error
        except ValueError:
            raise HTTPException(422, 'invalid_playlist') from None

    @app.delete("/api/v1/playlists/{playlist_id}", tags=["playlists"])
    async def delete_playlist(playlist_id: str, request: Request):
        _check_local_mutation(request)
        try:
            await asyncio.to_thread(PlaylistStore(request.app.state.media_library.engine).delete, playlist_id)
            return {"status": "deleted"}
        except MediaError as error:
            raise HTTPException(error.status_code, error.code) from error

    def scene_store(request):
        return SceneStore(request.app.state.media_library.engine, json.loads(settings.engine_schema_path.read_text()))

    @app.get('/api/v1/scenes', tags=['scenes'])
    async def list_scenes(request: Request):
        return {'scenes': await asyncio.to_thread(scene_store(request).list)}

    @app.get('/api/v1/scenes/{scene_id}', tags=['scenes'])
    async def get_scene(scene_id: str, request: Request):
        try:
            return await asyncio.to_thread(scene_store(request).get, scene_id)
        except MediaError as error:
            raise HTTPException(error.status_code, error.code) from error

    @app.post('/api/v1/scenes', status_code=201, tags=['scenes'])
    async def create_scene(request: Request):
        _check_local_mutation(request)
        try:
            return await asyncio.to_thread(scene_store(request).save, await request.json())
        except MediaError as error:
            raise HTTPException(error.status_code, error.code) from error

    @app.put('/api/v1/scenes/{scene_id}', tags=['scenes'])
    async def update_scene(scene_id: str, request: Request):
        _check_local_mutation(request)
        try:
            return await asyncio.to_thread(scene_store(request).save, await request.json(), scene_id)
        except MediaError as error:
            raise HTTPException(error.status_code, error.code) from error

    @app.delete('/api/v1/scenes/{scene_id}', tags=['scenes'])
    async def delete_scene(scene_id: str, request: Request):
        _check_local_mutation(request)
        try:
            await asyncio.to_thread(scene_store(request).delete, scene_id)
            return {'status': 'deleted'}
        except MediaError as error:
            raise HTTPException(error.status_code, error.code) from error

    @app.post('/api/v1/scenes/{scene_id}/activate', tags=['scenes'])
    async def activate_scene(scene_id: str, request: Request):
        _check_local_mutation(request)
        coordinator = getattr(request.app.state, 'coordinator', None)
        if coordinator is None or coordinator.writer is None:
            raise HTTPException(503, 'engine_unavailable')
        try:
            payload = await asyncio.to_thread(scene_store(request).resolve, scene_id)
            return await coordinator.submit(str(uuid4()), 'activate_scene', payload)
        except MediaError as error:
            raise HTTPException(error.status_code, error.code) from error
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        except (ConnectionError, OSError, TimeoutError):
            raise HTTPException(503, 'engine_unavailable') from None

    @app.post('/api/v1/scenes/save-session', status_code=201, tags=['scenes'])
    async def save_session_scene(request: Request):
        _check_local_mutation(request)
        body = await request.json()
        if not isinstance(body, dict) or set(body) != {'title', 'tags'}:
            raise HTTPException(422, 'invalid_scene')
        coordinator = getattr(request.app.state, 'coordinator', None)
        if coordinator is None or coordinator.writer is None:
            raise HTTPException(503, 'engine_unavailable')
        playlist = None
        try:
            snapshot = await coordinator.refresh()
            session = snapshot['session']
            queue = session['music_queue']
            music = None
            if queue:
                if len(queue) == 1:
                    kind, identifier = 'asset', queue[0]['asset_id']
                else:
                    playlist = await asyncio.to_thread(PlaylistStore(request.app.state.media_library.engine).save,
                        dict(name=body['title'], entries=[{'asset_id': entry['asset_id']} for entry in queue]))
                    kind, identifier = 'playlist', playlist['id']
                music = dict(source_kind=kind, source_id=identifier, gain=session['music_source_gain'],
                    loop=session['loop'] != 'off', loop_mode=session['loop'], shuffle=session['shuffle'], crossfade_seconds=session['crossfade_seconds'])
            scene = dict(title=body['title'], tags=body['tags'], music=music, layers=session['layers'],
                bindings=session['bindings'], mix=session['mix'], transition_ms=250, receiver_overrides=[])
            return await asyncio.to_thread(scene_store(request).save, scene)
        except MediaError as error:
            if playlist:
                await asyncio.to_thread(PlaylistStore(request.app.state.media_library.engine).delete, playlist['id'])
            raise HTTPException(error.status_code, error.code) from error
        except (ConnectionError, OSError, TimeoutError):
            raise HTTPException(503, 'engine_unavailable') from None

    @app.get("/api/v1/health", tags=["health"])
    def health(request: Request) -> dict[str, object]:
        receiver_status = getattr(request.app.state, "receiver_status", {"status": "unavailable", "code": "not_configured"})
        receiver_control = getattr(request.app.state, "receiver_control", None)
        if receiver_control is not None:
            receiver_status = {"status": receiver_control.status, "code": receiver_control.code}
        coordinator = getattr(request.app.state, "coordinator", None)
        engine_available = bool(coordinator and coordinator.writer is not None and coordinator.snapshot is not None)
        transport_status = coordinator.snapshot.get("transport_status", "unavailable") if engine_available else "unavailable"
        return {"status": "ok", "environment": settings.environment, "integrations": {
            "audio_engine": {"status": "available" if engine_available else "unavailable"},
            "receiver_control": {**receiver_status, "provider": "snapcast" if (settings.snapcast_jsonrpc_url or receiver_control_override is not None) else None},
            "audio_output": {"status": transport_status, "reason": None if transport_status == "ready" else transport_status, "provider": "pcm" if transport_status != "unavailable" or engine_available else None},
        }}

    @app.get("/api/v1/receivers", tags=["receivers"])
    async def list_receivers(request: Request) -> dict[str, object]:
        control = getattr(request.app.state, "receiver_control", None)
        if control is None:
            return {"status": "unavailable", "code": "not_configured", "devices": []}
        try:
            devices = await control.refresh()
        except (OSError, TimeoutError):
            return {"status": "unavailable", "code": "provider_unavailable", "devices": []}
        return {"status": control.status, "code": control.code, "devices": [asdict(device) for device in devices]}

    @app.post("/api/v1/receivers/{device_id}/control", tags=["receivers"])
    async def control_receiver(device_id: str, body: ReceiverControlRequest, request: Request) -> dict[str, object]:
        _check_local_mutation(request)
        if body.volume_percent is None and body.muted is None:
            raise HTTPException(422, "control_required")
        control = getattr(request.app.state, "receiver_control", None)
        if control is None:
            raise HTTPException(503, "receiver_unavailable")
        results = []
        if body.volume_percent is not None:
            results.append(asdict(await control.set_volume(device_id, body.volume_percent)))
        if body.muted is not None:
            results.append(asdict(await control.set_mute(device_id, body.muted)))
        return {"results": results}

    @app.post("/api/v1/commands", tags=["commands"])
    async def submit_command(body: CommandRequest, request: Request) -> dict[str, object]:
        _check_local_mutation(request)
        allowed = {"trigger_effect": {"asset_id", "gain"}, "start_ambience": {"asset_id", "gain"}, "stop_ambience": {"layer_id", "fade_ms"}, "stop_effects": {"fade_ms"}, "set_mix": {"master_gain", "music_gain", "effects_gain", "ambience_gain", "fade_ms"}, "play_asset": {"asset_id"}, "pause_music": set(), "resume_session": set(), "stop_session": {"fade_ms"}, "request_snapshot": set(), "set_queue": {"entries", "current_entry_id"}, "next_music": set(), "previous_music": set(), "seek_music": {"position_seconds"}, "set_playback_options": {"loop", "shuffle", "crossfade_seconds"}}
        if body.type not in allowed or set(body.payload) != allowed[body.type]:
            if body.type == 'stop_music' and not body.payload:
                pass
            else:
                raise HTTPException(422, "invalid_payload")
        # Use the shared command contract at the HTTP boundary too.
        from jsonschema import Draft202012Validator
        schema = json.loads(settings.engine_schema_path.read_text())
        validator = Draft202012Validator({'$ref': '#/$defs/Command', '$defs': schema['$defs']})
        if not validator.is_valid(dict(protocol_version=1, command_id=body.command_id, sequence=1, type=body.type, payload=body.payload)):
            raise HTTPException(422, 'invalid_payload')
        coordinator = getattr(request.app.state, "coordinator", None)
        if coordinator is None:
            raise HTTPException(503, "engine_unavailable")
        if coordinator.writer is None:
            if not settings.engine_socket_path:
                raise HTTPException(503, "engine_unavailable")
            try:
                await coordinator.connect(settings.engine_socket_path)
            except (OSError, ConnectionError, TimeoutError):
                raise HTTPException(503, "engine_unavailable") from None
        if body.type == "play_asset":
            library = getattr(request.app.state, "media_library", None)
            try:
                asset = await asyncio.to_thread(library.get_asset, body.payload["asset_id"]) if library else None
            except MediaError as error:
                raise HTTPException(error.status_code, error.code) from error
            if asset is None or asset.get("status") != "ready":
                raise HTTPException(404, "asset_unavailable")
        try:
            result = await coordinator.submit(body.command_id, body.type, body.payload)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        except ConnectionError as error:
            raise HTTPException(503, "engine_unavailable") from error
        return result or {"command_id": body.command_id, "status": "uncertain", "code": "outcome_unknown"}

    # Registered last so every /api route wins; serves the built UI on the same origin as the API.
    if settings.frontend_dist is not None and (settings.frontend_dist / "index.html").is_file():
        from fastapi.staticfiles import StaticFiles

        app.mount("/", StaticFiles(directory=settings.frontend_dist, html=True), name="ui")

    return app


app = create_app()
