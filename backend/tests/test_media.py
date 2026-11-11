import asyncio
from array import array
import io
import os
import shutil
import wave

import pytest
from soundhub_api.media import MediaLibrary, MediaError
from soundhub_api.engine.audio import AudioPipeline
from soundhub_api.engine.core import Engine


def wav_bytes():
    output = io.BytesIO()
    with wave.open(output, 'wb') as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(24000)
        stream.writeframes(b'\x00\x20' * 2400)
    return output.getvalue()


async def chunks(data):
    yield data


@pytest.fixture
def library(tmp_path):
    result = MediaLibrary(tmp_path)
    result.initialize()
    yield result
    result.close()


def test_real_import_migration_restart_and_invalid_inputs(library):
    if not shutil.which('ffmpeg'):
        pytest.skip('ffmpeg unavailable')
    asset = asyncio.run(library.import_stream('Música.wav', chunks(wav_bytes())))
    assert asset['duration_seconds'] == pytest.approx(.1)
    assert len(library.load_samples(asset['id'])) == 9600
    restarted = MediaLibrary(library.root)
    restarted.initialize()
    assert restarted.list_assets() == [asset]
    restarted.close()
    for filename, data, code in [('../bad.wav', wav_bytes(), 'invalid_filename'),
                                  ('bad.wav', b'not audio', 'invalid_audio'),
                                  ('empty.wav', b'', 'invalid_audio')]:
        with pytest.raises(MediaError) as error:
            asyncio.run(library.import_stream(filename, chunks(data)))
        assert error.value.code == code
    assert library.list_assets() == [asset]
    assert not list(library.root.glob('import-*'))
    with pytest.raises(MediaError):
        library.load_samples('../../etc/passwd')


def test_import_limits_decoder_and_storage_failures(library, monkeypatch):
    import soundhub_api.media as media
    monkeypatch.setattr(media, 'MAX_UPLOAD_BYTES', 5)
    with pytest.raises(MediaError) as error:
        asyncio.run(library.import_stream('large.wav', chunks(b'123456')))
    assert error.value.code == 'upload_too_large'
    monkeypatch.setattr(media.shutil, 'which', lambda _: None)
    with pytest.raises(MediaError) as error:
        asyncio.run(library.import_stream('sound.wav', chunks(b'123')))
    assert error.value.code == 'decoder_unavailable'
    monkeypatch.undo()
    monkeypatch.setattr(media.os, 'replace', lambda *args: (_ for _ in ()).throw(OSError('disk full')))
    with pytest.raises(MediaError) as error:
        asyncio.run(library.import_stream('sound.wav', chunks(wav_bytes())))
    assert error.value.code == 'storage_unavailable'
    assert library.list_assets() == []


def test_import_stream_accepts_exact_limit_and_cleans_up_on_excess(library, monkeypatch):
    import soundhub_api.media as media
    assert media.MAX_UPLOAD_BYTES == 100_000_000
    monkeypatch.setattr(media, 'MAX_UPLOAD_BYTES', 5)
    monkeypatch.setattr(media.shutil, 'which', lambda _: '/decoder')
    prepared = []
    def prepare(filename, source, folder):
        prepared.append(source.read_bytes())
        return {'name': filename}
    monkeypatch.setattr(library, '_prepare', prepare)

    async def streamed(extra=False):
        yield b'123'
        yield b'45'
        if extra:
            yield b'6'
            pytest.fail('Importer read beyond the overflowing chunk')

    assert asyncio.run(library.import_stream('exact.wav', streamed())) == {'name': 'exact.wav'}
    with pytest.raises(MediaError) as error:
        asyncio.run(library.import_stream('excess.wav', streamed(extra=True)))
    assert (error.value.code, error.value.status_code) == ('upload_too_large', 413)
    assert prepared == [b'12345']
    assert not library.import_lock.locked()
    assert not list(library.root.glob('import-*'))


class Sink:
    status = 'ready'
    def __init__(self): self.blocks = []
    def start(self, *_): pass
    def submit(self, _, samples): self.blocks.append(samples); return 'accepted'
    def service(self): pass
    def discard(self): pass
    def close(self): pass


def test_actual_music_pcm_pause_resume_stop_and_replacement(library):
    asset = asyncio.run(library.import_stream('sound.wav', chunks(wav_bytes())))
    now = [0.0]
    sink = Sink()
    pipeline = AudioPipeline(sink, max_effect_frames=48000 * 120, clock=lambda: now[0])
    engine = Engine(pipeline=pipeline)
    def execute(kind, payload):
        sequence = engine.sequence + 1
        command = dict(command_id=str(sequence), sequence=sequence, type=kind, payload=payload)
        if kind == 'play_asset':
            engine.prepared[command['command_id']] = library.load_samples(asset['id'])
        engine.admit(command)
        result = engine.step()[0]
        assert result['status'] == 'applied'
        now[0] += .01
        pipeline.tick()
        return engine.snapshot()
    execute('play_asset', {'asset_id': asset['id']})
    assert max(sink.blocks[-1]) > .1
    position = pipeline.music_cursor
    assert execute('pause_music', {})['session']['status'] == 'paused'
    assert pipeline.music_cursor == position
    assert not any(sink.blocks[-1])
    execute('resume_session', {})
    assert pipeline.music_cursor > position
    old = pipeline.music
    execute('play_asset', {'asset_id': asset['id']})
    assert pipeline.music is not old
    assert engine.prepared == {}
    assert execute('stop_session', {'fade_ms': 0})['session']['status'] == 'idle'
    assert not pipeline.music
    pipeline.close()


def test_imported_asset_through_actual_fifo(library, tmp_path):
    from soundhub_api.integrations.snapcast.pcm import FIFOSink
    import struct
    asset = asyncio.run(library.import_stream('own.wav', chunks(wav_bytes())))
    sink = FIFOSink(tmp_path / 'runtime')
    pipeline = AudioPipeline(sink, max_effect_frames=48000 * 120)
    descriptor = os.open(sink.path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        sink.service()
        pipeline.play_music(library.load_samples(asset['id']))
        pipeline.tick()
        sink.service()
        raw = os.read(descriptor, 1920)
        assert len(raw) == 1920
        assert max(struct.unpack('<960h', raw)) > 1000
    finally:
        os.close(descriptor)
        pipeline.close()
    assert not sink.path.exists()
