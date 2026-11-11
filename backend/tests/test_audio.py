from array import array
import asyncio
import errno
import os
import struct
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

import pytest

from soundhub_api.engine.audio import AudioPipeline, FORMAT, test_signal as signal_samples
from soundhub_api.engine.server import Server
from soundhub_api.integrations.snapcast.pcm import FIFOSink, encode_s16le


def test_pcm_conversion_and_signal():
    assert struct.unpack('<6h', encode_s16le(array('f', [-2, -1, 0, 0.5, 1, 2]))) == (-32768, -32768, 0, 16384, 32767, 32767)
    samples = signal_samples()
    assert samples.typecode == 'f' and len(samples) == 9600
    assert samples[::2] == samples[1::2] and samples[0] == samples[-1] == 0
    for invalid in [array('f', [0]), array('f', [float('nan'), 0])]:
        with pytest.raises(ValueError):
            encode_s16le(invalid)


class Sink:
    status = 'ready'
    def start(self, format, block_frames):
        assert format == FORMAT
        assert block_frames == 480
        self.blocks = []
    def service(self): pass
    def submit(self, position, samples):
        self.blocks.append((position, samples))
        return 'accepted'
    def discard(self): self.blocks.clear()
    def close(self): self.status = 'unavailable'


def test_timeline_idle_pacing_failure_freeze_and_explicit_resume():
    now = [0.0]
    sink = Sink()
    pipeline = AudioPipeline(sink, clock=lambda: now[0], grace_seconds=0.02)
    assert pipeline.tick()
    assert pipeline.sample_position == 480 and not any(sink.blocks[-1][1])
    assert not pipeline.tick()

    pipeline.trigger(array('f', [0.25]) * 1920)
    with pytest.raises(RuntimeError, match='voice_limit'):
        pipeline.trigger(signal_samples())
    now[0] = 10
    pipeline.tick()
    assert pipeline.sample_position == 960
    assert not pipeline.tick()
    sink.status = 'degraded'
    now[0] = 10.01
    pipeline.tick()
    now[0] = 10.04
    pipeline.tick()
    frozen = pipeline.sample_position
    assert pipeline.state == 'paused' and not pipeline.effect
    sink.status = 'ready'
    now[0] = 11
    pipeline.tick()
    assert pipeline.sample_position == frozen
    assert pipeline.output_position > frozen
    assert not any(sink.blocks[-1][1])
    with pytest.raises(RuntimeError): pipeline.trigger(signal_samples())
    pipeline.resume()
    now[0] = 12
    pipeline.tick()
    assert pipeline.sample_position == frozen + 480
    pipeline.close()
    pipeline.close()
    assert not pipeline.tick()


def test_recovery_at_first_tick_after_grace_cannot_autoplay():
    now = [0.0]
    sink = Sink()
    pipeline = AudioPipeline(sink, clock=lambda: now[0], grace_seconds=0.02)
    pipeline.trigger(array('f', [0.25]) * 960)
    pipeline.tick()
    assert sink.blocks[-1][1] == array('f', [0.25]) * 960
    assert pipeline.state == 'idle'
    pipeline.trigger(array('f', [0.5]) * 1920)
    sink.status = 'unavailable'
    now[0] = 0.01
    pipeline.tick()
    frozen = pipeline.sample_position
    sink.service = lambda: setattr(sink, 'status', 'ready')
    now[0] = 1
    pipeline.tick()
    assert pipeline.state == 'paused' and not pipeline.effect
    assert pipeline.sample_position == frozen
    assert not any(sink.blocks[-1][1])


def test_sample_clock_absorbs_wakeup_jitter_without_bursting_after_stall():
    now = [0.0]
    pipeline = AudioPipeline(Sink(), clock=lambda: now[0])
    assert pipeline.tick()
    # A 1 ms late wake-up must not shift every subsequent deadline by 1 ms.
    for block in range(1, 100):
        now[0] = block * .01 + .001
        assert pipeline.tick()
        assert pipeline.next_deadline == pytest.approx((block + 1) * .01)
        assert not pipeline.tick()
    assert pipeline.output_position == 100 * 480
    now[0] = 3.0
    assert pipeline.tick()
    assert pipeline.next_deadline == pytest.approx(3.01)
    assert not pipeline.tick()


def test_server_audio_loop_keeps_realtime_rate_with_processing_and_wakeup_cost(monkeypatch):
    now = [0.0]
    sink = Sink()
    pipeline = AudioPipeline(sink, clock=lambda: now[0])
    submit = sink.submit

    def costly_submit(position, samples):
        now[0] += .0006
        return submit(position, samples)

    def step():
        now[0] += .0004
        return []

    sleeps = [0]

    async def sleep(delay):
        now[0] += delay + .0002
        sleeps[0] += 1
        if sleeps[0] == 100:
            raise asyncio.CancelledError

    sink.submit = costly_submit
    monkeypatch.setattr(asyncio, 'sleep', sleep)
    server = Server(SimpleNamespace(pipeline=pipeline, step=step), None)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(server.audio_loop())
    assert pipeline.output_position == 48000
    assert now[0] == pytest.approx(1.0006)


def test_fifo_missing_reader_real_transfer_disconnect_and_cleanup(tmp_path):
    sink = FIFOSink(tmp_path / 'runtime')
    sink.start(FORMAT)
    try:
        assert sink.status == 'unavailable'
        assert sink.path.stat().st_mode & 0o777 == 0o600
        assert sink.submit(0, array('f', [0]) * 960) == 'dropped'
        reader = os.open(sink.path, os.O_RDONLY | os.O_NONBLOCK)
        sink.service()
        assert sink.status == 'ready'
        assert sink.submit(0, array('f', [0.5]) * 960) == 'accepted'
        with pytest.raises(ValueError, match='nonmonotonic'):
            sink.submit(0, array('f', [0.5]) * 960)
        sink.service()
        assert os.read(reader, 4096) == struct.pack('<h', 16384) * 960
        os.close(reader)
        sink.submit(480, array('f', [0.5]) * 960)
        sink.service()
        assert sink.status == 'unavailable' and sink.queued_bytes == 0
        reader = os.open(sink.path, os.O_RDONLY | os.O_NONBLOCK)
        sink.service()
        assert sink.status == 'ready' and sink.queued_bytes == 0
        os.close(reader)
    finally:
        sink.close()
        sink.close()
    assert not sink.path.exists()


def test_partial_write_slow_reader_bounded_queue_and_disconnect(tmp_path):
    sink = FIFOSink(tmp_path / 'runtime', queue_blocks=2)
    sink.start(FORMAT)
    reader = os.open(sink.path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        sink.service()
        block = array('f', [0.5]) * 960
        sink.submit(0, block)
        with patch('os.write', return_value=17):
            sink.service()
        assert sink.offset == 34
        with patch('os.write', side_effect=BlockingIOError(errno.EAGAIN, 'full')):
            sink.service()
        assert sink.status == 'degraded'
        sink.status = 'ready'
        sink.submit(480, block)
        assert sink.submit(960, block) == 'backpressure'
        assert len(sink.queue) == 2 and sink.queued_bytes <= 3840
        with patch('os.write', side_effect=BrokenPipeError()):
            sink.service()
        assert not sink.queue and sink.offset == 0 and sink.fd is None
    finally:
        os.close(reader)
        sink.close()


def test_fifo_refuses_existing_paths_and_shared_directory(tmp_path):
    runtime = tmp_path / 'runtime'
    runtime.mkdir(mode=0o700)
    path = runtime / 'audio.pcm'
    path.write_text('keep')
    sink = FIFOSink(runtime)
    with pytest.raises(FileExistsError): sink.start(FORMAT)
    sink.close()
    assert path.read_text() == 'keep'
    runtime.chmod(0o755)
    with pytest.raises(PermissionError): FIFOSink(runtime).start(FORMAT)


def test_pipeline_negotiation_and_replaced_fifo(tmp_path):
    sink = FIFOSink(tmp_path / 'mismatch', block_frames=960)
    with pytest.raises(ValueError):
        AudioPipeline(sink)
    assert sink.closed and not sink.path.exists()
    sink = FIFOSink(tmp_path / 'replaced')
    sink.start(FORMAT)
    sink.path.unlink()
    sink.path.write_bytes(b'keep')
    sink.service()
    assert sink.fd is None and sink.status == 'unavailable'
    sink.close()
    assert sink.path.read_bytes() == b'keep'


def test_slow_transport_freezes_and_discards_before_recovery(tmp_path):
    now = [0.0]
    sink = FIFOSink(tmp_path / 'slow')
    pipeline = AudioPipeline(sink, grace_seconds=0.02, clock=lambda: now[0])
    reader = os.open(sink.path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        sink.service()
        pipeline.trigger(array('f', [0.5]) * 9600)
        pipeline.tick()
        with patch('os.write', side_effect=BlockingIOError(errno.EAGAIN, 'full')):
            now[0] = 0.01
            pipeline.tick()
            now[0] = 0.04
            pipeline.tick()
        assert pipeline.state == 'paused' and not pipeline.effect
        frozen = pipeline.sample_position
        now[0] = 0.06
        pipeline.tick()
        assert pipeline.sample_position == frozen and sink.status == 'ready'
        # Nothing nonzero survived in the adapter queue across freeze/recovery.
        received = os.read(reader, 8192)
        assert received and not any(received)
        assert all(not any(chunk) for chunk in sink.queue)
    finally:
        os.close(reader)
        pipeline.close()


def test_runnable_probe_transfers_tone_and_shuts_down(tmp_path):
    runtime = tmp_path / 'probe'
    process = subprocess.Popen([sys.executable, '-m', 'soundhub_api.integrations.snapcast',
        '--runtime-directory', str(runtime), '--seconds', '0.5', '--tone'],
        cwd=Path(__file__).resolve().parents[1], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    reader = None
    try:
        deadline = time.monotonic() + 3
        while not (runtime / 'audio.pcm').exists() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.001)
        reader = os.open(runtime / 'audio.pcm', os.O_RDONLY | os.O_NONBLOCK)
        data = bytearray()
        while process.poll() is None and time.monotonic() < deadline:
            try:
                data.extend(os.read(reader, 8192))
            except BlockingIOError:
                pass
            time.sleep(0.001)
        stdout, stderr = process.communicate(timeout=1)
        assert process.returncode == 0, stderr.decode()
        assert b'output_frames=' in stdout and b'state=idle' in stdout
        assert len(data) % 4 == 0 and any(data)
        assert not (runtime / 'audio.pcm').exists()
    finally:
        if reader is not None:
            os.close(reader)
        if process.poll() is None:
            process.kill()
        process.communicate()
