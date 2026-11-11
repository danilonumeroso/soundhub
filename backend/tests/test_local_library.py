"""External catalog scans retain originals and resolve only managed sources."""
import asyncio
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
import wave

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi.testclient import TestClient

from soundhub_api.config import Settings
from soundhub_api.main import create_app
from soundhub_api.media import ASSETS, MediaError, MediaLibrary


def audio(path, seconds=.1):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), 'wb') as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(8000)
        stream.writeframes(b'\x00\x20' * int(seconds * 8000))


@pytest.fixture
def local(tmp_path):
    if not shutil.which('ffprobe') or not shutil.which('ffmpeg'):
        pytest.skip('ffmpeg tools unavailable')
    root = tmp_path / 'music'
    root.mkdir()
    library = MediaLibrary(tmp_path / 'data', root)
    library.initialize()
    yield library, root
    library.close()


def scan(library):
    async def run():
        assert library.start_scan()['status'] == 'running'
        await library.scan_task
    asyncio.run(run())
    assert library.scan_state['status'] == 'completed'


def test_recursive_scan_stable_ids_modification_missing_return_and_invalid(local, monkeypatch):
    library, root = local
    source = root / 'nested' / '日本語.wav'
    audio(source)
    before = source.read_bytes()
    (root / 'broken.mp3').write_bytes(b'not audio')
    (root / 'notes.txt').write_text('not a source')
    # External source size and library quotas must never apply to scanning.
    import soundhub_api.media as media
    monkeypatch.setattr(media, 'MAX_UPLOAD_BYTES', 1)
    monkeypatch.setattr(media, 'MAX_LIBRARY_BYTES', 1)
    scan(library)
    assets = {item['name']: item for item in library.list_assets()}
    asset_id = assets['日本語.wav']['id']
    assert assets['broken.mp3']['availability'] == 'invalid'
    assert assets['日本語.wav']['source_type'] == 'local'
    assert source.read_bytes() == before
    assert list(library.audio_dir.iterdir()) == []
    scan(library)
    assert len(library.list_assets()) == 2
    assert library.get_asset(asset_id)['duration_seconds'] == pytest.approx(.1)
    audio(source, .2)
    with library.engine.begin() as connection:
        connection.execute(ASSETS.update().where(ASSETS.c.id == asset_id).values(name='Custom title'))
    with pytest.raises(MediaError, match='asset_changed'):
        library.open_music(asset_id)
    scan(library)
    assert library.get_asset(asset_id)['duration_seconds'] == pytest.approx(.2)
    assert library.get_asset(asset_id)['name'] == 'Custom title'
    source.unlink()
    scan(library)
    assert library.get_asset(asset_id)['availability'] == 'missing'
    with pytest.raises(MediaError):
        library.open_music(asset_id)
    audio(source)
    scan(library)
    assert library.get_asset(asset_id)['status'] == 'ready'
    root.rename(root.with_name('offline'))
    library._scan()
    assert library.scan_state['code'] == 'library_root_unavailable'
    assert library.get_asset(asset_id)['status'] == 'ready'
    with pytest.raises(MediaError):
        library.open_music(asset_id)


def test_symlinks_traversal_and_path_replacement_are_rejected(local, tmp_path):
    library, root = local
    outside = tmp_path / 'outside.wav'
    audio(outside)
    (root / 'linked.wav').symlink_to(outside)
    (root / 'linked-dir').symlink_to(tmp_path, target_is_directory=True)
    audio(root / 'nested' / 'safe.wav')
    scan(library)
    assets = library.list_assets()
    assert [item['name'] for item in assets] == ['safe.wav']
    asset_id = assets[0]['id']
    (root / 'nested' / 'safe.wav').unlink()
    (root / 'nested' / 'safe.wav').symlink_to(outside)
    with pytest.raises(MediaError):
        library.open_music(asset_id)
    with library.engine.begin() as connection:
        connection.execute(ASSETS.update().where(ASSETS.c.id == asset_id).values(relative_path='../outside.wav'))
    with pytest.raises(MediaError):
        library.open_music(asset_id)
    assert outside.is_file()


def test_real_external_source_decodes_bounded_and_survives_unlink(local):
    library, root = local
    source = root / 'long.wav'
    audio(source, 4)
    scan(library)
    asset = library.list_assets()[0]
    decoder = library.open_music(asset['id'])
    try:
        assert max(decoder.read(960)) > .1
        assert decoder.blocks.maxsize == 100
        source.unlink()
        # The decoder holds an already validated file descriptor.
        deadline = time.monotonic() + 3
        samples = []
        while not decoder.exhausted and time.monotonic() < deadline:
            samples.extend(decoder.read(9600))
            time.sleep(.001)
        assert decoder.error is None
        assert len(samples) > 48000
    finally:
        decoder.close()
        decoder.thread.join(3)
    assert decoder.descriptor is None


def test_scan_single_worker_busy_cancel_and_api_remains_responsive(local, monkeypatch):
    library, root = local
    started = threading.Event()
    def worker():
        started.set()
        library.scan_cancel.wait(3)
        library.scan_state.update(status='cancelled')
    monkeypatch.setattr(library, '_scan', worker)
    async def run():
        library.start_scan()
        await asyncio.to_thread(started.wait, 1)
        with pytest.raises(MediaError, match='scan_busy'):
            library.start_scan()
        assert library.library_status()['scan']['status'] == 'running'
        library.cancel_scan()
        await library.stop_scan()
        assert library.scan_state['status'] == 'cancelled'
    asyncio.run(run())


def test_cancelling_active_probe_kills_child_and_retains_unvisited_entries(local, monkeypatch):
    library, root = local
    audio(root / 'one.wav')
    audio(root / 'two.wav')
    scan(library)
    expected_ids = {item['id'] for item in library.list_assets()}
    audio(root / 'one.wav', .2)
    audio(root / 'two.wav', .2)
    started = threading.Event()
    children = []
    original = subprocess.Popen
    def stalled_probe(*args, **kwargs):
        child = original([sys.executable, '-c', 'import time; time.sleep(30)'],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        children.append(child)
        started.set()
        return child
    monkeypatch.setattr('soundhub_api.media.subprocess.Popen', stalled_probe)
    async def run():
        library.start_scan()
        assert await asyncio.to_thread(started.wait, 2)
        library.cancel_scan()
        await asyncio.wait_for(library.stop_scan(), 3)
    asyncio.run(run())
    assert library.scan_state['status'] == 'cancelled'
    assert all(child.poll() is not None for child in children)
    assert {item['id'] for item in library.list_assets()} == expected_ids
    assert all(item['availability'] == 'available' for item in library.list_assets())


def test_external_file_modification_terminates_active_decoder(local):
    library, root = local
    source = root / 'changing.wav'
    audio(source, 4)
    scan(library)
    decoder = library.open_music(library.list_assets()[0]['id'])
    try:
        audio(source, 5)
        deadline = time.monotonic() + 3
        while not decoder.done and time.monotonic() < deadline:
            decoder.read(9600)
            time.sleep(.005)
        assert decoder.done
        assert decoder.error == 'asset_changed'
    finally:
        decoder.close()
        decoder.thread.join(3)


def test_replaced_root_aborts_missing_reconciliation(local, monkeypatch):
    library, root = local
    audio(root / 'retained.wav')
    scan(library)
    asset = library.list_assets()[0]
    original_walk = os.walk
    def replaced_walk(*args, **kwargs):
        root.rename(root.with_name('disconnected'))
        root.mkdir()
        yield from original_walk(*args, **kwargs)
    monkeypatch.setattr('soundhub_api.media.os.walk', replaced_walk)
    library._scan()
    assert library.scan_state['status'] == 'failed'
    assert library.scan_state['code'] == 'library_root_unavailable'
    assert library.get_asset(asset['id'])['availability'] == 'available'


def test_migration_preserves_existing_metadata_and_source_bytes(tmp_path):
    root = tmp_path / 'data'
    root.mkdir()
    engine = sa.create_engine('sqlite:///' + str(root / 'soundhub.sqlite3'))
    with engine.begin() as connection:
        context = MigrationContext.configure(connection)
        spec = importlib.util.spec_from_file_location('old_migration', Path(__file__).parents[1] / 'soundhub_api/migrations/versions/0001_assets.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with Operations.context(context):
            module.upgrade()
        connection.execute(sa.text('CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)'))
        connection.execute(sa.text("INSERT INTO alembic_version VALUES ('0001_assets')"))
        connection.execute(sa.text("INSERT INTO assets VALUES ('legacy-id','legacy.wav',2,96000)"))
    engine.dispose()
    prepared = root / 'prepared'
    prepared.mkdir()
    original = prepared / 'legacy-id.source'
    original.write_bytes(b'legacy user bytes')
    library = MediaLibrary(root, tmp_path / 'music')
    library.initialize()
    try:
        assert library.get_asset('legacy-id')['source_type'] == 'imported'
        assert library.get_asset('legacy-id')['duration_seconds'] == 2
        assert original.read_bytes() == b'legacy user bytes'
    finally:
        library.close()


def test_library_api_scan_and_missing_root(tmp_path):
    application = create_app(Settings(_env_file=None, data_dir=tmp_path / 'data', media_root=tmp_path / 'absent'))
    with TestClient(application, base_url='http://127.0.0.1') as client:
        status = client.get('/api/v1/library').json()
        assert status['root_available'] is False
        assert status['upload_enabled'] is False
        assert client.post('/api/v1/library/refresh').status_code == 202
        for _ in range(100):
            status = client.get('/api/v1/library').json()
            if status['scan']['status'] != 'running':
                break
            time.sleep(.01)
        assert status['scan']['code'] == 'library_root_unavailable'
        assert client.post('/api/v1/library/refresh', headers={'origin': 'http://evil.invalid'}).status_code == 403
        assert client.post('/api/v1/library/cancel').status_code == 200


def test_config_requires_absolute_library_root():
    with pytest.raises(ValueError, match='absolute path'):
        Settings(_env_file=None, media_root='relative/music')
