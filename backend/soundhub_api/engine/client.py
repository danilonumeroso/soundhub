"""Single backend coordinator; reconnect never replays submitted commands."""
import asyncio
from collections import OrderedDict
from copy import deepcopy
from uuid import uuid4
import json
from jsonschema import Draft202012Validator

from .protocol import Protocol, encode


class Coordinator:
    def __init__(self, limits, schema):
        self.limits = limits
        self.protocol = Protocol(schema, limits.message_bytes)
        self.events = Draft202012Validator(dict(oneOf=[{'$ref': '#/$defs/Snapshot'},
            {'$ref': '#/$defs/CommandResult'}], **{'$defs': schema['$defs']}))
        self.lock = asyncio.Lock()
        self.reader = self.writer = None
        self.snapshot = None
        self.sequence = 0
        self.outcomes = OrderedDict()

    def uncertain(self):
        for record in self.outcomes.values():
            if record['result'] is None or record['result']['status'] == 'accepted':
                record['result'] = dict(protocol_version=1,
                    engine_instance_id=record['instance'], revision=0,
                    command_id=record['command']['command_id'], sequence=record['command']['sequence'],
                    status='uncertain', code='outcome_unknown', sample_position=None)

    async def read(self):
        frame = await asyncio.wait_for(self.reader.readline(), 5)
        if not frame or len(frame) > self.limits.message_bytes or not frame.endswith(b'\n'):
            raise ConnectionError('engine disconnected or oversized event')
        try:
            message = json.loads(frame, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        except (ValueError, UnicodeError, RecursionError) as error:
            raise ConnectionError('invalid engine frame') from error
        if not self.events.is_valid(message):
            raise ConnectionError('invalid engine event')
        return message

    async def connect(self, path):
        async with self.lock:
            await self._close()
            self.uncertain()
            self.reader, self.writer = await asyncio.wait_for(asyncio.open_unix_connection(str(path), limit=self.limits.message_bytes), 5)
            try:
                message = await self.read()
                if 'session' not in message:
                    raise ConnectionError('initial snapshot required')
            except BaseException:
                await self._close()
                raise
            self.snapshot = message
            self.sequence = message['last_sequence']
            return message

    async def submit(self, command_id, kind, payload):
        async with self.lock:
            existing = self.outcomes.get(command_id)
            if existing:
                if existing['command']['type'] != kind or existing['command']['payload'] != payload:
                    raise ValueError('command_id_conflict')
                return existing['result']
            # Keep metadata rather than forgetting IDs and accidentally retrying effects.
            # HTTP persistence/expired retry handling belongs to SH-011.
            if len(self.outcomes) >= self.limits.recent_ids:
                raise ValueError('queue_full')
            if self.writer is None or self.snapshot is None:
                raise ConnectionError('engine_unavailable')
            self.sequence += 1
            command = dict(protocol_version=1, command_id=command_id,
                sequence=self.sequence, type=kind, payload=deepcopy(payload))
            self.protocol.decode(encode(command))
            record = dict(command=command, result=None, instance=self.snapshot['engine_instance_id'])
            self.outcomes[command_id] = record
            try:
                frame = encode(command)
                if len(frame) > self.limits.message_bytes:
                    raise ValueError('invalid_payload')
                self.writer.write(frame)
                await asyncio.wait_for(self.writer.drain(), 5)
                while True:
                    message = await self.read()
                    if message.get('engine_instance_id') != record['instance']:
                        raise ConnectionError('engine instance changed')
                    if 'session' in message:
                        self.snapshot = message
                    elif message.get('command_id') == command_id:
                        record['result'] = message
                        if message['status'] != 'accepted':
                            return message
            except asyncio.CancelledError:
                self.uncertain()
                await self._close()
                raise
            except (ConnectionError, OSError, ValueError, asyncio.TimeoutError, TimeoutError):
                self.uncertain()
                await self._close()
                return record['result']

    async def _close(self):
        if self.writer:
            self.writer.close()
            try:
                await asyncio.wait_for(self.writer.wait_closed(), 5)
            except (OSError, asyncio.TimeoutError, TimeoutError):
                pass
        self.reader = self.writer = None
        self.snapshot = None

    async def close(self):
        async with self.lock:
            self.uncertain()
            await self._close()

    async def refresh(self):
        result = await self.submit(str(uuid4()), 'request_snapshot', {})
        if not result or result['status'] != 'applied':
            raise ConnectionError('engine_unavailable')
        async with self.lock:
            try:
                while True:
                    if (self.snapshot and self.snapshot['engine_instance_id'] == result['engine_instance_id']
                            and self.snapshot['last_sequence'] >= result['sequence']):
                        return self.snapshot
                    message = await self.read()
                    if 'session' in message:
                        self.snapshot = message
            finally:
                # Internal read barriers are never retried by HTTP clients.
                self.outcomes.pop(result['command_id'], None)
