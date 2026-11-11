"""Progressive sources exercise actual ffmpeg without large fixture assets."""
import asyncio
import shutil
import subprocess
import sys
import time
from array import array

import pytest

from soundhub_api.engine.audio import AudioPipeline
from soundhub_api.engine.music import MusicStream
from soundhub_api.media import MediaError, MediaLibrary


pytestmark = pytest.mark.skipif(not shutil.which('ffmpeg'), reason='ffmpeg unavailable')


def eventually(predicate, seconds=5):
    deadline = time.monotonic() + seconds
    while not predicate():
        assert time.monotonic() < deadline
        time.sleep(.005)


@pytest.fixture
def long_asset(tmp_path):
    source = tmp_path / 'long.flac'
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                    'anullsrc=r=8000:cl=mono', '-t', '3601', str(source)], check=True, timeout=30)
    library = MediaLibrary(tmp_path / 'library')
    library.initialize()
    async def chunks():
        with source.open('rb') as stream:
            while chunk := stream.read(65536):
                yield chunk
    asset = asyncio.run(library.import_stream('long.flac', chunks()))
    yield library, asset, source
    library.close()


class Sink:
    status = 'ready'
    def start(self, *_): pass
    def discard(self): pass
    def close(self): pass


def test_hour_source_preserved_with_bounded_readahead_and_cleanup(long_asset):
    library, asset, source = long_asset
    assert asset['duration_seconds'] == pytest.approx(3601)
    stored = library.audio_dir / (asset['id'] + '.source')
    assert stored.stat().st_size == source.stat().st_size < 2_000_000
    assert not list(library.audio_dir.glob('*.f32'))
    decoder = library.open_music(asset['id'])
    try:
        eventually(lambda: decoder.blocks.full())
        assert decoder.blocks.qsize() == 100
        assert sum(len(block) * 4 for block in list(decoder.blocks.queue)) == 384000
        pipeline = AudioPipeline(Sink())
        pipeline.play_music(decoder)
        pipeline.render()
        assert pipeline.music_cursor == 960
        pipeline.pause_music()
        for _ in range(10):
            assert not any(pipeline.render())
        assert pipeline.music_cursor == 960
        pipeline.resume_music()
        pipeline.render()
        assert pipeline.music_cursor == 1920
        replacement = library.open_music(asset['id'])
        pipeline.play_music(replacement)
        assert pipeline.music_cursor == 0
        eventually(lambda: not decoder.thread.is_alive())
        assert decoder.process.poll() is not None
        pipeline.stop_music()
        eventually(lambda: not replacement.thread.is_alive())
        assert replacement.process.poll() is not None
        pipeline.close()
    finally:
        decoder.close()
        decoder.thread.join(3)


def test_storage_quota_keeps_existing_asset_and_no_partial_import(long_asset, monkeypatch):
    import soundhub_api.media as media
    library, asset, source = long_asset
    monkeypatch.setattr(media, 'MAX_LIBRARY_BYTES', source.stat().st_size)
    async def chunks():
        yield source.read_bytes()
    with pytest.raises(MediaError) as error:
        asyncio.run(library.import_stream('second.flac', chunks()))
    assert (error.value.code, error.value.status_code) == ('library_storage_limit', 413)
    assert library.list_assets() == [asset]
    assert not list(library.root.glob('import-*'))


def test_eof_and_underrun_preserve_source_sample_position(tmp_path):
    path = tmp_path / 'short.f32'
    path.write_bytes(array('f', [.25] * 1000).tobytes())
    decoder = MusicStream(path, raw=True).prepare()
    pipeline = AudioPipeline(Sink())
    try:
        eventually(lambda: decoder.done)
        pipeline.play_music(decoder)
        assert list(pipeline.render()) == [.25] * 960
        final = pipeline.render()
        assert list(final[:40]) == [.25] * 40
        assert not any(final[40:])
        assert pipeline.music_cursor == 1000
        assert pipeline.state == 'idle' and not pipeline.music
    finally:
        pipeline.close()
        decoder.thread.join(3)

    class Starved:
        exhausted = False
        def read(self, _): return array('f')
        def close(self): pass
    pipeline = AudioPipeline(Sink())
    pipeline.play_music(Starved())
    assert not any(pipeline.render())
    assert pipeline.music_cursor == 0 and pipeline.state == 'playing'
    pipeline.close()


def test_decoder_reservations_bound_replacements_and_release_after_reaping(long_asset):
    library, asset, _ = long_asset
    streams = [library.open_music(asset['id']) for _ in range(3)]
    try:
        with pytest.raises(MediaError):
            library.open_music(asset['id'])
    finally:
        for stream in streams:
            stream.close()
        for stream in streams:
            stream.thread.join(3)
            assert not stream.thread.is_alive()
            assert stream.process.poll() is not None
    restarted = library.open_music(asset['id'])
    restarted.close()
    restarted.thread.join(3)


def test_cancel_escalates_when_decoder_ignores_termination(monkeypatch, tmp_path):
    import soundhub_api.engine.music as music
    popen = subprocess.Popen
    def stubborn(*args, **kwargs):
        return popen([sys.executable, '-c',
            'import os,signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); '
            'os.write(1, bytes(3840)); time.sleep(60)'], **kwargs)
    monkeypatch.setattr(music.subprocess, 'Popen', stubborn)
    decoder = MusicStream(tmp_path / 'unused').prepare()
    started = time.monotonic()
    decoder.close()
    decoder.thread.join(3)
    assert not decoder.thread.is_alive()
    assert decoder.process.poll() is not None
    assert time.monotonic() - started < 3


def test_real_decoder_seek_starts_at_requested_pcm_content(tmp_path):
    import io
    import struct
    import wave
    payload = io.BytesIO()
    with wave.open(payload, 'wb') as output:
        output.setnchannels(2)
        output.setsampwidth(2)
        output.setframerate(48000)
        output.writeframes(struct.pack('<h', 8192) * 48000 + struct.pack('<h', -16384) * 48000)
    library = MediaLibrary(tmp_path / 'library')
    library.initialize()
    async def chunks():
        yield payload.getvalue()
    asset = asyncio.run(library.import_stream('seek.wav', chunks()))
    opened = []
    try:
        beginning = library.open_music(asset['id'])
        opened.append(beginning)
        assert list(beginning.read(960)) == [.25] * 960
        beginning.close()
        beginning.thread.join(3)
        sought = library.open_music(asset['id'], position_seconds=.5)
        opened.append(sought)
        assert list(sought.read(960)) == [-.5] * 960
        assert sought.position_seconds == .5
    finally:
        for stream in opened:
            stream.close()
            stream.thread.join(3)
            assert not stream.thread.is_alive()
        library.close()
