"""Saved definitions never follow ephemeral runtime changes automatically."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
import threading
from array import array
import pytest
import sqlalchemy as sa

from soundhub_api.scenes import SceneStore
from soundhub_api.media import ASSETS, MediaLibrary, MediaError
from soundhub_api.engine.audio import AudioPipeline
from soundhub_api.engine.core import Engine
from soundhub_api.engine.protocol import Protocol
from soundhub_api.engine.server import Server
from test_audio import Sink
from test_atmosphere import Loop
from test_server_preparation import command

SCHEMA = json.loads((Path(__file__).parents[2] / 'contracts/v1/schema.json').read_text())


def definition():
    return dict(title='Rain', tags=['evening'], music=dict(source_kind='asset', source_id='music', gain=.5,
        loop=True, shuffle=False, crossfade_seconds=1),
        layers=[dict(id='rain', asset_id='rain', role='ambience', gain=.5, loop=True, fade_in_ms=0, fade_out_ms=0)],
        bindings=[dict(id='bell', asset_id='bell', label='Bell', gain=.5, retrigger='overlap')],
        mix=dict(master_gain=1, music_gain=.5, effects_gain=1, ambience_gain=1), transition_ms=10, receiver_overrides=[])


def test_scene_crud_reference_rollback_and_restart(tmp_path):
    library = MediaLibrary(tmp_path)
    library.initialize()
    with library.engine.begin() as connection:
        for identifier in ('music', 'rain', 'bell'):
            connection.execute(ASSETS.insert().values(id=identifier, name=identifier, availability='available', duration_seconds=1, frames=48000))
    store = SceneStore(library.engine, SCHEMA)
    saved = store.save(definition())
    broken = definition()
    broken['layers'][0]['asset_id'] = 'missing'
    with pytest.raises(MediaError, match='asset_not_found'):
        store.save(broken, saved['id'])
    assert store.get(saved['id']) == saved
    assert store.resolve(saved['id'])['entries'][0]['asset_id'] == 'music'
    library.close()
    library.initialize()
    store = SceneStore(library.engine, SCHEMA)
    assert store.list() == [saved]
    store.delete(saved['id'])
    assert store.list() == []
    library.close()


class Library:
    def __init__(self):
        self.opened = []
        self.fail = None
        self.started = threading.Event()
        self.release = threading.Event()
        self.block = False

    def get_asset(self, identifier):
        if identifier == self.fail:
            raise MediaError('asset_unavailable')
        return dict(status='ready', availability='available', duration_seconds=10)

    def validate_effect_source(self, identifier):
        return (1, 1)

    def load_samples(self, identifier, seconds):
        return array('f', [.1]) * 960

    def open_music(self, identifier, **kwargs):
        self.started.set()
        if self.block:
            assert self.release.wait(3)
        stream = Loop()
        self.opened.append(stream)
        return stream


def setup():
    pipeline = AudioPipeline(Sink())
    engine = Engine(pipeline=pipeline)
    library = Library()
    server = Server(engine, Protocol(SCHEMA, 65536), library)
    old = Loop()
    pipeline.play_music(old)
    pipeline.start_ambience('old', Loop())
    return engine, server, library, pipeline, old


def activation(sequence=1):
    scene = definition() | dict(id='saved')
    return command(sequence, 'activate_scene', dict(scene=scene, entries=[dict(id='entry', asset_id='music')]))


async def prepared(server):
    await asyncio.gather(*list(server.preparing.values()))


def test_failed_activation_preserves_old_session_and_audio():
    async def run():
        engine, server, library, pipeline, old = setup()
        library.fail = 'bell'
        before = deepcopy(engine.snapshot()['session'])
        server.dispatch(activation())
        await prepared(server)
        engine.step()
        assert pipeline.music is old and not old.closed and list(pipeline.layers) == ['old']
        assert engine.session == before
        assert engine.recent['1'][1]['status'] == 'rejected'
        await server.close()
    asyncio.run(run())


def test_successful_activation_boundary_mix_fades_dirty_and_stop():
    async def run():
        engine, server, library, pipeline, old = setup()
        server.dispatch(activation())
        await prepared(server)
        assert pipeline.music is old and engine.session['selected_scene_id'] is None
        engine.step()
        assert engine.session['selected_scene_id'] == 'saved' and not engine.session['dirty']
        assert pipeline.outgoing is old and len(pipeline.outgoing_layers) == 1
        block = pipeline.render()
        assert block[0] == pytest.approx(.4, abs=.001)  # Old music + old ambience.
        assert block[-1] == pytest.approx(.15, abs=.002)  # New music .2*.5*.5 + rain .2*.5.
        assert old.closed and not pipeline.outgoing_layers
        server.dispatch(command(2, 'set_mix', dict(master_gain=.5, music_gain=.5, effects_gain=1, ambience_gain=1, fade_ms=0)))
        engine.step()
        assert engine.session['dirty'] and engine.scene_definition['mix']['master_gain'] == 1
        server.dispatch(command(3, 'stop_session', dict(fade_ms=0)))
        engine.step()
        assert not pipeline.music and not pipeline.layers and not pipeline.outgoing_layers
        assert all(stream.closed for stream in library.opened)
        await server.close()
    asyncio.run(run())


@pytest.mark.parametrize('superseding', ['stop_session', 'activate_scene'])
def test_pending_and_already_queued_activation_cannot_start_stale(superseding):
    async def run():
        engine, server, library, pipeline, old = setup()
        server.dispatch(activation())
        await prepared(server)  # Ready and queued, but not committed.
        if superseding == 'stop_session':
            server.dispatch(command(2, 'stop_session', dict(fade_ms=0)))
        else:
            server.dispatch(activation(2))
        engine.step()
        assert engine.recent['1'][1]['code'] == 'command_superseded'
        assert all(stream.closed for stream in library.opened)
        if superseding == 'activate_scene':
            await prepared(server)
        engine.step()
        assert engine.session['selected_scene_id'] == ('saved' if superseding == 'activate_scene' else None)
        await server.close()
    asyncio.run(run())


def test_stop_during_blocking_prepare_closes_staging_without_resurrection():
    async def run():
        engine, server, library, pipeline, old = setup()
        library.block = True
        server.dispatch(activation())
        for _ in range(1000):
            if library.started.is_set():
                break
            await asyncio.sleep(.001)
        server.dispatch(command(2, 'stop_session', dict(fade_ms=0)))
        engine.step()
        library.release.set()
        await prepared(server)
        engine.step()
        assert not pipeline.music and not pipeline.layers
        assert all(stream.closed for stream in library.opened)
        assert engine.recent['1'][1]['code'] == 'command_superseded'
        await server.close()
    asyncio.run(run())


def test_second_ambience_preparation_failure_closes_partial_staging():
    async def run():
        engine, server, library, pipeline, old = setup()
        old_layer = pipeline.layers['old']['stream']
        open_music = library.open_music
        def fail_second(identifier, **kwargs):
            if identifier == 'broken':
                raise RuntimeError('decoder_capacity')
            return open_music(identifier, **kwargs)
        library.open_music = fail_second
        activate = activation()
        activate['payload']['scene']['layers'].append(dict(id='broken', asset_id='broken', role='ambience',
            gain=1, loop=True, fade_in_ms=0, fade_out_ms=0))
        server.dispatch(activate)
        await prepared(server)
        assert pipeline.music is old and not old.closed and not old_layer.closed
        assert len(library.opened) == 2 and all(stream.closed for stream in library.opened)
        assert engine.recent['1'][1]['code'] == 'decoder_capacity'
        assert engine.session['selected_scene_id'] is None
        await server.close()
    asyncio.run(run())


def test_two_ambience_replacement_uses_four_bounded_real_decoders(tmp_path):
    import wave
    from soundhub_api.engine.music import MusicStream, close_decoders
    path = tmp_path / 'loop.wav'
    with wave.open(str(path), 'wb') as source:
        source.setnchannels(2)
        source.setsampwidth(2)
        source.setframerate(48000)
        source.writeframes(b'\x00\x20' * 4800 * 2)
    pipeline = AudioPipeline(Sink())
    streams = []
    try:
        for identifier in ('old-a', 'old-b'):
            stream = MusicStream(path, loop=True, duration_seconds=.1).prepare()
            streams.append(stream)
            pipeline.start_ambience(identifier, stream, .2)
        staged = []
        for identifier in ('new-a', 'new-b'):
            stream = MusicStream(path, loop=True, duration_seconds=.1).prepare()
            streams.append(stream)
            staged.append((identifier, stream, .2))
        with pytest.raises(RuntimeError, match='decoder_capacity'):
            MusicStream(path, loop=True)
        assert all(not stream.cancelled.is_set() for stream in streams)
        pipeline.activate_scene(None, staged, dict(pipeline.mix), 10)
        assert len(pipeline.layers) == 2 and len(pipeline.outgoing_layers) == 2
        block = pipeline.render()
        assert len(block) == 960 and max(block) > 0
        assert not pipeline.outgoing_layers
        assert all(stream.cancelled.is_set() for stream in streams[:2])
    finally:
        pipeline.close()
        close_decoders()
    assert all(not stream.thread.is_alive() for stream in streams)


def test_scene_playlist_reference_blocks_deletion(tmp_path):
    from soundhub_api.playlists import PlaylistStore
    library = MediaLibrary(tmp_path)
    library.initialize()
    with library.engine.begin() as connection:
        for identifier in ('music', 'rain', 'bell'):
            connection.execute(ASSETS.insert().values(id=identifier, name=identifier, availability='available', duration_seconds=1, frames=48000))
    playlists = PlaylistStore(library.engine)
    playlist = playlists.save(dict(name='Music', entries=[dict(asset_id='music')]))
    body = definition()
    body['music'].update(source_kind='playlist', source_id=playlist['id'])
    scenes = SceneStore(library.engine, SCHEMA)
    scene = scenes.save(body)
    with pytest.raises(MediaError, match='playlist_referenced_by_scene'):
        playlists.delete(playlist['id'])
    assert scenes.get(scene['id']) == scene
    scenes.delete(scene['id'])
    playlists.delete(playlist['id'])
    library.close()


def test_http_save_session_is_an_explicit_new_definition_and_rollback(tmp_path):
    from fastapi.testclient import TestClient
    from soundhub_api.config import Settings
    from soundhub_api.main import create_app
    session = dict(music_queue=[dict(id='a', asset_id='music'), dict(id='b', asset_id='music')],
        layers=[], bindings=[], mix=dict(master_gain=.7, music_gain=.4, ambience_gain=.5, effects_gain=.6),
        music_source_gain=.8, loop='track', shuffle=True, crossfade_seconds=2,
        selected_scene_id='original', dirty=True)
    class Coordinator:
        writer = object()
        snapshot = {'session': session}
        async def refresh(self):
            return self.snapshot
        async def close(self):
            pass
        async def submit(self, identifier, kind, payload):
            assert kind == 'activate_scene' and payload['scene']['title'] == 'Captured'
            return dict(command_id=identifier, status='accepted', code=None)
    coordinator = Coordinator()
    app = create_app(Settings(_env_file=None, data_dir=tmp_path), coordinator_override=coordinator)
    with TestClient(app, base_url='http://127.0.0.1') as client:
        with app.state.media_library.engine.begin() as connection:
            connection.execute(ASSETS.insert().values(id='music', name='Music', availability='available', duration_seconds=1, frames=48000))
        invalid = client.post('/api/v1/scenes/save-session', json=dict(title='Invalid', tags=[2]))
        assert invalid.status_code == 422
        assert client.get('/api/v1/playlists').json() == {'playlists': []}
        response = client.post('/api/v1/scenes/save-session', json=dict(title='Captured', tags=['night']))
        assert response.status_code == 201
        saved = response.json()
        assert saved['music']['gain'] == .8 and saved['mix'] == session['mix']
        assert saved['music']['shuffle'] and saved['music']['crossfade_seconds'] == 2
        assert saved['music']['loop_mode'] == 'track'
        assert session['selected_scene_id'] == 'original' and session['dirty']
        assert client.get('/api/v1/scenes').json() == {'scenes': [saved]}
        assert client.post('/api/v1/scenes/' + saved['id'] + '/activate').json()['status'] == 'accepted'
        assert client.post('/api/v1/scenes', json=definition(), headers={'origin': 'https://untrusted.invalid'}).status_code == 403
        assert client.delete('/api/v1/scenes/' + saved['id']).status_code == 200
