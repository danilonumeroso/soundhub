"""Preparation cannot delay stops or resurrect a superseded source."""
import asyncio
from array import array
import threading

import pytest

from soundhub_api.engine.audio import AudioPipeline
from soundhub_api.engine.core import Engine
from soundhub_api.engine.server import Server
from soundhub_api.engine.protocol import Protocol, encode
from test_audio import Sink
from test_engine import SCHEMA


class Stream:
    closed = False
    exhausted = False
    error = None

    def read(self, count):
        return array('f', [.1]) * count

    def close(self):
        self.closed = True


class Library:
    def __init__(self):
        self.started = threading.Event()
        self.release = threading.Event()
        self.stream = Stream()

    def validate_effect_source(self, asset):
        return (1, 1)

    def get_asset(self, asset):
        return {'availability': 'available'}

    def load_samples(self, asset, seconds):
        self.started.set()
        assert self.release.wait(3)
        return array('f', [.1]) * 960

    def open_music(self, asset, **options):
        self.started.set()
        assert self.release.wait(3)
        return self.stream


def command(sequence, kind, payload):
    return dict(protocol_version=1, command_id=str(sequence), sequence=sequence,
                type=kind, payload=payload)


async def wait_started(library):
    for _ in range(1000):
        if library.started.is_set():
            return
        await asyncio.sleep(.001)
    raise AssertionError('preparation did not start')


@pytest.mark.parametrize('kind,stop,payload', [
    ('trigger_effect', 'stop_effects', {'asset_id': 'effect', 'gain': 1}),
    ('start_ambience', 'stop_session', {'asset_id': 'ambience', 'gain': 1}),
    ('play_asset', 'stop_music', {'asset_id': 'music'}),
])
def test_stop_executes_during_cold_preparation_without_late_start(kind, stop, payload):
    async def exercise():
        pipeline = AudioPipeline(Sink())
        engine, library = Engine(pipeline=pipeline), Library()
        server = Server(engine, None, library)
        events = []
        server.publish = events.append
        first = command(1, kind, payload)
        server.dispatch(first)
        await wait_started(library)
        # Identical retries share the one retained preparation task.
        server.dispatch(first)
        assert len(server.preparing) == 1
        server.dispatch(command(2, stop, {} if stop == 'stop_music' else {'fade_ms': 0}))
        engine.step()
        assert engine.recent['2'][1]['status'] == 'applied'
        assert not library.release.is_set()
        library.release.set()
        await asyncio.gather(*list(server.preparing.values()))
        engine.step()
        assert engine.recent['1'][1]['code'] == 'command_superseded'
        assert not pipeline.effects and not pipeline.layers and not pipeline.music
        assert not engine.prepared
        if kind != 'trigger_effect':
            assert library.stream.closed
        assert engine.sequence == 2
        await server.close()
    asyncio.run(exercise())


def test_shutdown_waits_for_preparation_owner_and_closes_returned_stream():
    async def exercise():
        library = Library()
        server = Server(Engine(pipeline=AudioPipeline(Sink())), None, library)
        server.dispatch(command(1, 'start_ambience', {'asset_id': 'rain', 'gain': 1}))
        await wait_started(library)
        closing = asyncio.create_task(server.close())
        await asyncio.sleep(.01)
        assert not closing.done()
        library.release.set()
        await asyncio.wait_for(closing, 2)
        assert library.stream.closed and not server.preparing
        assert not server.engine.prepared
    asyncio.run(exercise())


def test_same_ipc_reader_accepts_stop_while_cold_effect_is_preparing():
    class Writer:
        def write(self, frame):
            pass

        async def drain(self):
            pass

        def close(self):
            pass

        async def wait_closed(self):
            pass

    async def exercise():
        library = Library()
        engine = Engine(pipeline=AudioPipeline(Sink()))
        server = Server(engine, Protocol(SCHEMA, engine.limits.message_bytes), library)
        reader = asyncio.StreamReader()
        connection = asyncio.create_task(server.connection(reader, Writer()))
        reader.feed_data(encode(command(1, 'trigger_effect', {'asset_id': 'effect', 'gain': 1})))
        await wait_started(library)
        reader.feed_data(encode(command(2, 'stop_effects', {'fade_ms': 0})))
        for _ in range(100):
            if engine.queue:
                break
            await asyncio.sleep(.001)
        assert engine.queue[0]['type'] == 'stop_effects'
        engine.step()
        library.release.set()
        await asyncio.gather(*list(server.preparing.values()))
        assert engine.recent['1'][1]['code'] == 'command_superseded'
        assert not engine.pipeline.effects
        reader.feed_eof()
        await connection
        await server.close()
    asyncio.run(exercise())
