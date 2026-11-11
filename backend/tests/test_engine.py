import asyncio
from copy import deepcopy
import errno
import json
import tempfile
from pathlib import Path

import pytest

from soundhub_api.engine.client import Coordinator
from soundhub_api.engine.core import Engine, Limits
from soundhub_api.engine.protocol import InvalidFrame, Protocol, encode
from soundhub_api.engine.server import Server

SCHEMA = json.loads((Path(__file__).resolve().parents[2] / 'contracts/v1/schema.json').read_text())


def command(sequence=1, key='one', kind='request_snapshot', payload=None):
    return dict(protocol_version=1, command_id=key, sequence=sequence, type=kind, payload=payload or {})


def test_shared_contract_frames():
    protocol = Protocol(SCHEMA, 65536)
    assert protocol.decode(encode(command())) == command()
    for frame in [b'bad\n', b'[]\n', b'{}', b'\xff\n', b'NaN\n']:
        with pytest.raises(InvalidFrame):
            protocol.decode(frame)
    for change, code in [({'protocol_version': 2}, 'unsupported_version'),
                         ({'payload': {'extra': 1}}, 'invalid_payload'),
                         ({'sequence': True}, 'invalid_payload')]:
        with pytest.raises(InvalidFrame) as error:
            protocol.decode(encode(command() | change))
        assert error.value.code == code
    with pytest.raises(InvalidFrame):
        Protocol(SCHEMA, 5).decode(encode(command()))


def test_admission_dedup_bounds_order_and_barrier():
    engine = Engine(Limits(commands=1))
    first = command()
    accepted = engine.admit(first)
    assert accepted['status'] == 'accepted'
    assert engine.admit(first) == accepted
    assert engine.admit(first | {'payload': {'changed': True}})['code'] == 'command_id_conflict'
    assert engine.admit(command(2, 'two'))['code'] == 'queue_full'
    assert engine.admit(command(1, 'stale'))['code'] == 'stale_sequence'
    terminal, snapshot = engine.step()
    assert terminal['status'] == 'applied'
    assert snapshot['revision'] == terminal['revision']
    assert engine.admit(first) == terminal
    assert engine.step() == []
    assert engine.admit(command(3, 'effect', 'trigger_effect', {'binding_id': 'binding'}))['status'] == 'accepted'
    assert engine.step()[0]['code'] == 'asset_not_ready'
    assert engine.snapshot()['session']['status'] == 'idle'


def test_retention_and_restart():
    clock = [0]
    engine = Engine(Limits(recent_ids=1, retention_seconds=1), lambda: clock[0])
    engine.admit(command())
    clock[0] = 2
    assert engine.admit(command(2, 'two'))['code'] == 'queue_full'  # Pending never evicted.
    engine.step()
    assert engine.admit(command(3, 'three'))['status'] == 'accepted'
    assert len(engine.recent) == 1
    restarted = Engine()
    assert restarted.instance_id != engine.instance_id
    assert restarted.snapshot()['session']['status'] == 'idle'


def test_repeated_internal_snapshot_barriers_do_not_exhaust_coordinator():
    from collections import deque
    async def scenario():
        now = [0]
        engine = Engine(clock=lambda: now[0])
        coordinator = Coordinator(Limits(), SCHEMA)
        events = deque()
        class Writer:
            def write(self, frame):
                now[0] += 5
                events.append(engine.admit(json.loads(frame)))
                events.extend(engine.step())
            async def drain(self): pass
        async def read():
            return events.popleft()
        coordinator.writer = Writer()
        coordinator.snapshot = engine.snapshot()
        coordinator.read = read
        for _ in range(1100):
            snapshot = await coordinator.refresh()
            assert snapshot['last_sequence'] == coordinator.sequence
        assert coordinator.outcomes == {}
    asyncio.run(scenario())


def test_slow_subscriber_disconnects_without_unbounded_history():
    class Writer:
        closed = False
        def close(self):
            self.closed = True
    server = Server(Engine(Limits(events=1)), Protocol(SCHEMA, 65536))
    writer = Writer()
    server.clients[writer] = asyncio.Queue(1)
    server.publish(server.engine.snapshot())
    server.publish(server.engine.snapshot())
    assert writer.closed and not server.clients


def test_coordinator_uncertain_is_never_replayed():
    client = Coordinator(Limits(), SCHEMA)
    client.outcomes['lost'] = dict(command=command(key='lost'), result=None, instance='old')
    client.uncertain()
    result = asyncio.run(client.submit('lost', 'request_snapshot', {}))
    assert result['status'] == 'uncertain'
    assert result['code'] == 'outcome_unknown'


def test_in_memory_connection_order_malformed_and_shutdown():
    class Writer:
        def __init__(self):
            self.frames = []
            self.closed = False
        def write(self, data):
            self.frames.append(json.loads(data))
        async def drain(self):
            pass
        def close(self):
            self.closed = True
        async def wait_closed(self):
            pass

    async def exercise():
        engine = Engine()
        server = Server(engine, Protocol(SCHEMA, 65536))
        reader = asyncio.StreamReader()
        writer = Writer()
        task = asyncio.create_task(server.connection(reader, writer))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        reader.feed_data(encode(command()))
        for _ in range(8):
            await asyncio.sleep(0)
        reader.feed_data(encode(command(2, 'invalid') | {'protocol_version': 2}))
        for _ in range(8):
            await asyncio.sleep(0)
        reader.feed_data(b'garbage\n')
        await task
        assert writer.closed
        assert writer.frames[0]['session']['status'] == 'idle'
        results = [frame for frame in writer.frames if 'status' in frame]
        assert [result['status'] for result in results] == ['accepted', 'applied', 'rejected']
        assert results[-1]['code'] == 'unsupported_version'
        assert results[0]['revision'] < results[1]['revision'] < results[2]['revision']
        assert not server.clients and not server.tasks
        assert list(server.diagnostics) == ['unsupported_version', 'invalid_payload']
    asyncio.run(exercise())


def test_in_memory_backend_reconnect_engine_restart_and_lost_ack(monkeypatch):
    engine = Engine()
    lost_ack = [False]
    malformed = [False]

    class Writer:
        def __init__(self, reader):
            self.reader = reader
        def write(self, frame):
            cmd = Protocol(SCHEMA, 65536).decode(frame)
            events = [engine.admit(cmd), *engine.step()]
            if malformed[0]:
                self.reader.feed_data(b'[]\n')
            elif lost_ack[0]:
                self.reader.feed_eof()
            else:
                for event in events:
                    self.reader.feed_data(encode(event))
        async def drain(self):
            pass
        def close(self):
            self.reader.feed_eof()
        async def wait_closed(self):
            pass

    async def connect(*args, **kwargs):
        reader = asyncio.StreamReader()
        reader.feed_data(encode(engine.snapshot()))
        return reader, Writer(reader)

    monkeypatch.setattr(asyncio, 'open_unix_connection', connect)

    async def exercise():
        nonlocal engine
        client = Coordinator(Limits(), SCHEMA)
        first = await client.connect('memory')
        assert (await client.submit('one', 'request_snapshot', {}))['status'] == 'applied'
        # A new backend learns the engine sequence without resetting engine state.
        await client.close()
        backend = Coordinator(Limits(), SCHEMA)
        assert (await backend.connect('memory'))['engine_instance_id'] == first['engine_instance_id']
        assert (await backend.submit('two', 'request_snapshot', {}))['sequence'] == 2
        with pytest.raises(ValueError, match='command_id_conflict'):
            await backend.submit('two', 'resume_session', {})
        malformed[0] = True
        assert (await backend.submit('malformed', 'request_snapshot', {}))['status'] == 'uncertain'
        malformed[0] = False
        await backend.connect('memory')
        lost_ack[0] = True
        assert (await backend.submit('lost', 'request_snapshot', {}))['status'] == 'uncertain'
        sequence = engine.sequence
        lost_ack[0] = False
        await backend.connect('memory')
        assert (await backend.submit('lost', 'request_snapshot', {}))['status'] == 'uncertain'
        assert engine.sequence == sequence
        engine = Engine()
        snapshot = await backend.connect('memory')
        assert snapshot['engine_instance_id'] != first['engine_instance_id']
        assert snapshot['session']['status'] == 'idle'
        assert (await backend.submit('three', 'request_snapshot', {}))['sequence'] == 1
        await backend.close()
    asyncio.run(exercise())


def test_unix_reconnect_restart_and_shutdown(tmp_path):
    async def exercise():
        limits = Limits()
        server = Server(Engine(limits), Protocol(SCHEMA, limits.message_bytes))
        path = Path(tempfile.mkdtemp(prefix='sh-', dir='/tmp')) / 'engine.sock'
        try:
            await server.start(path)
        except OSError as error:
            if error.errno in (errno.EPERM, errno.EACCES):
                pytest.skip(f'Unix socket bind blocked by environment: {error}')
            raise
        client = Coordinator(limits, SCHEMA)
        try:
            first = await client.connect(path)
            other = Server(Engine(limits), Protocol(SCHEMA, limits.message_bytes))
            with pytest.raises(FileExistsError):
                await other.start(path)
            result = await client.submit('snapshot', 'request_snapshot', {})
            assert result['status'] == 'applied'
            assert (await client.connect(path))['engine_instance_id'] == first['engine_instance_id']
            assert await client.submit('snapshot', 'request_snapshot', {}) == result
            await client.close()
        finally:
            await server.close()
        assert not path.exists()
        replacement = Server(Engine(limits), Protocol(SCHEMA, limits.message_bytes))
        await replacement.start(path)
        try:
            snapshot = await client.connect(path)
            assert snapshot['engine_instance_id'] != first['engine_instance_id']
            assert snapshot['session']['status'] == 'idle'
        finally:
            await client.close()
            await replacement.close()
    asyncio.run(exercise())


@pytest.mark.parametrize('kwargs', [{'events': 0}, {'commands': -1}, {'retention_seconds': float('inf')}])
def test_invalid_limits(kwargs):
    with pytest.raises(ValueError):
        Limits(**kwargs)
