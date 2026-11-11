from array import array
import shutil
import time
import wave

import pytest

from soundhub_api.engine.audio import AudioPipeline
from soundhub_api.engine.music import MusicStream, close_decoders
from soundhub_api.engine.core import Engine
from soundhub_api.media import MediaLibrary, MediaError
from test_audio import Sink


class Loop:
    exhausted = False
    error = None
    closed = False

    def read(self, count):
        return array('f', [.2]) * count

    def close(self):
        self.closed = True


def test_music_multiple_effects_and_ambience_mix_and_independent_stops():
    pipeline = AudioPipeline(Sink())
    music, ambience = Loop(), Loop()
    pipeline.play_music(music)
    pipeline.start_ambience('rain', ambience, .5)
    pipeline.trigger_effect(array('f', [.1]) * 2880)
    pipeline.trigger_effect(array('f', [.2]) * 2880)
    assert pipeline.render()[0] == pytest.approx(.6)
    pipeline.pause_music()
    assert pipeline.render()[0] == pytest.approx(.4)
    pipeline.stop_effects()
    assert pipeline.render()[0] == pytest.approx(.1)
    assert pipeline.music is music and not ambience.closed
    pipeline.stop_session()
    assert music.closed and ambience.closed and not pipeline.effects and not pipeline.layers


def test_correlated_peak_protection_and_bus_gain_fade_numeric():
    pipeline = AudioPipeline(Sink())
    pipeline.play_music(Loop())
    for _ in range(8):
        pipeline.trigger_effect(array('f', [.8, .4]) * 960)
    output = pipeline.render()
    assert max(output) <= 1 and pipeline.mix_peak == pytest.approx(6.6)
    assert output[1] / output[0] == pytest.approx(3.4 / 6.6)
    with pytest.raises(RuntimeError, match='voice_limit'):
        pipeline.trigger_effect(array('f', [.1, .1]))
    pipeline.stop_effects()
    pipeline.set_mix(dict(master_gain=0), 10)
    output = pipeline.render()
    assert output[0] == pytest.approx(.2 * 479 / 480)
    assert output[-1] == pytest.approx(0, abs=1e-7)
    assert pipeline.mix_current['master_gain'] == pytest.approx(0)


def test_fade_stop_and_outage_cleanup():
    now = [0.]
    sink = Sink()
    pipeline = AudioPipeline(sink, clock=lambda: now[0], grace_seconds=.02)
    ambience = Loop()
    pipeline.start_ambience('rain', ambience)
    pipeline.trigger_effect(array('f', [.2]) * 9600)
    pipeline.stop_session(10)
    output = pipeline.render()
    assert output[0] == pytest.approx(.4)
    assert output[-1] == pytest.approx(.4 / 480)
    assert ambience.closed and not pipeline.layers and not pipeline.effects
    ambience = Loop()
    pipeline.start_ambience('rain', ambience)
    pipeline.trigger_effect(array('f', [.2]) * 9600)
    sink.status = 'degraded'
    pipeline.tick()
    now[0] = .03
    pipeline.tick()
    assert ambience.closed and not pipeline.layers and not pipeline.effects
    assert pipeline.state == 'paused'


@pytest.mark.skipif(not shutil.which('ffmpeg'), reason='ffmpeg required')
@pytest.mark.parametrize('sample_rate', [44100, 48000])
def test_progressive_loop_decoder_reserved_capacity_backpressure_and_cleanup(tmp_path, sample_rate):
    path = tmp_path / 'loop.wav'
    with wave.open(str(path), 'wb') as source:
        source.setnchannels(2)
        source.setsampwidth(2)
        source.setframerate(sample_rate)
        source.writeframes(b'\x00\x20' * (sample_rate // 100 * 2))
    streams = []
    try:
        streams = [MusicStream(path, loop=True, duration_seconds=.01).prepare() for _ in range(4)]
        with pytest.raises(RuntimeError, match='decoder_capacity'):
            MusicStream(path, loop=True)
        # Music crossfade and one scene staging slot remain independently bounded.
        streams += [MusicStream(path).prepare() for _ in range(3)]
        looping = streams[0]
        first = looping.read(960)
        assert len(first) == 960 and first[0] == 0 and first[-1] == 0
        assert first[480] > .2
        pipeline = AudioPipeline(Sink())
        pipeline.play_music(streams[4])
        pipeline.start_ambience('rain', looping)
        pipeline.trigger_effect(array('f', [.1]) * 960)
        pipeline.trigger_effect(array('f', [.1]) * 960)
        block = pipeline.render()
        assert max(block) > .4 and max(block) <= 1
        consumed = 0
        deadline = time.monotonic() + 3
        while consumed < 48000 * 2 and time.monotonic() < deadline:
            consumed += len(looping.read(960))
            time.sleep(.001)
        assert consumed >= 48000 * 2 and not looping.exhausted
        assert looping.blocks.qsize() <= looping.queue_blocks
    finally:
        close_decoders()
    assert all(not stream.thread.is_alive() for stream in streams)


@pytest.mark.skipif(not shutil.which('ffprobe') or not shutil.which('ffmpeg'), reason='ffmpeg tools required')
def test_local_library_coexistence_and_cached_source_validation(tmp_path):
    from test_local_library import audio, scan
    root = tmp_path / 'music'
    root.mkdir()
    source = root / 'Rain.wav'
    audio(source, .1)
    library = MediaLibrary(tmp_path / 'data', root)
    library.initialize()
    pipeline = AudioPipeline(Sink())
    engine = Engine(pipeline=pipeline)
    try:
        scan(library)
        identifier = library.list_assets()[0]['id']
        samples = library.load_samples(identifier, 10)
        pipeline.play_music(library.open_music(identifier))
        pipeline.start_ambience(identifier, library.open_music(identifier, loop=True), .5)
        pipeline.trigger_effect(samples, .25)
        pipeline.trigger_effect(samples, .25)
        assert pipeline.render()[480] == pytest.approx(samples[480] * 2, abs=.002)
        session = engine.snapshot()['session']
        assert len(session['active_effect_ids']) == 2
        assert session['layers'][0]['asset_id'] == identifier
        assert session['status'] == 'playing'
        signature = library.validate_effect_source(identifier)
        assert signature[0] > 0
        audio(source, .2)
        with pytest.raises(MediaError, match='asset_changed'):
            library.validate_effect_source(identifier)
        pipeline.stop_music()
        assert pipeline.layers and pipeline.effects
        pipeline.stop_session()
        assert not pipeline.layers and not pipeline.effects
    finally:
        pipeline.close()
        close_decoders()
        library.close()
