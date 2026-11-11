"""Exercise the real HTTP adapter against an in-memory JSON-RPC server."""
import asyncio
from dataclasses import asdict
import json

import httpx
import pytest

from soundhub_api.integrations.snapcast.control import HTTPTransport, SnapcastControl


class Server:
    def __init__(self):
        self.clients = [dict(id='private-mac', connected=True, config=dict(name='Kitchen', volume=dict(percent=40, muted=False)))]
        self.calls = []
        self.failure = None
        self.group = 'private-group'

    async def handle(self, request):
        data = json.loads(request.content)
        self.calls.append(data)
        if self.failure == 'unavailable':
            raise httpx.ConnectError('offline')
        if self.failure == 'malformed':
            return httpx.Response(200, json=dict(id=True, jsonrpc='2.0', result={}))
        if self.failure == 'oversized':
            return httpx.Response(200, content=b'x' * 300000)
        if self.failure == 'rpc_error':
            return httpx.Response(200, json=dict(id=data['id'], jsonrpc='2.0', error=dict(code=-32601, message='Method not found')))
        if data['method'] == 'Server.GetStatus':
            result = dict(server=dict(groups=[dict(id=self.group, clients=self.clients)]))
        else:
            assert data['method'] == 'Client.SetVolume'
            assert data['params']['id'] == 'private-mac'
            result = dict(volume=data['params']['volume'])
            self.clients[0]['config']['volume'] = result['volume']
        return httpx.Response(200, json=dict(jsonrpc='2.0', id=data['id'], result=result))

    def adapter(self, **kwargs):
        return SnapcastControl('output-main', HTTPTransport('http://127.0.0.1:1780/jsonrpc', transport=httpx.MockTransport(self.handle)), **kwargs)


def test_status_controls_disconnect_reconnect_and_private_identity():
    async def run():
        server = Server()
        adapter = server.adapter()
        receiver, = await adapter.start()
        assert receiver.connected and receiver.volume_percent == 40
        assert 'private-' not in json.dumps(asdict(receiver))
        assert not receiver.capabilities.synchronized_playback
        assert receiver.capabilities.latency_reporting == 'none'
        assert (await adapter.set_mute(receiver.id, True)).status == 'applied'
        assert server.calls[-1]['params']['volume'] == dict(percent=40, muted=True)
        assert (await adapter.set_volume(receiver.id, 25)).status == 'applied'
        server.failure = 'unavailable'
        offline, = await adapter.refresh()
        assert not offline.connected and offline.volume_percent is None and offline.muted is None
        count = len(server.calls)
        assert (await adapter.set_volume(receiver.id, 20)).code == 'receiver_unavailable'
        assert len(server.calls) == count
        server.failure = None
        server.group = 'replacement-private-group'
        online, = await adapter.refresh()
        assert online.id == receiver.id and online.connected
        server.clients = []
        missing, = await adapter.refresh()
        assert missing.id == receiver.id and not missing.connected
        await adapter.close()
        await adapter.close()
    asyncio.run(run())


@pytest.mark.parametrize('failure', ['malformed', 'oversized', 'rpc_error', 'unavailable'])
def test_failure_discards_observed_state(failure):
    async def run():
        server = Server()
        adapter = server.adapter()
        await adapter.start()
        server.failure = failure
        receiver, = await adapter.refresh()
        assert adapter.status == 'unavailable' and not receiver.connected
        assert receiver.volume_percent is None
        await adapter.close()
    asyncio.run(run())


def test_partial_capabilities_and_invalid_controls_fail_before_io():
    async def run():
        server = Server()
        server.clients[0]['config']['volume'] = dict(percent=10)
        adapter = server.adapter()
        receiver, = await adapter.start()
        count = len(server.calls)
        assert not receiver.capabilities.volume and not receiver.capabilities.mute
        assert (await adapter.set_volume(receiver.id, 20)).code == 'unsupported_capability'
        assert (await adapter.set_mute(receiver.id, True)).code == 'unsupported_capability'
        assert (await adapter.set_volume(receiver.id, True)).code == 'invalid_volume'
        assert (await adapter.set_mute(receiver.id, 1)).code == 'invalid_mute'
        assert len(server.calls) == count
        await adapter.close()
    asyncio.run(run())


def test_duplicate_snapshot_is_atomic_and_bounded():
    async def run():
        server = Server()
        adapter = server.adapter()
        receiver, = await adapter.start()
        server.clients.append(server.clients[0])
        snapshot = await adapter.refresh()
        assert len(snapshot) == 1 and snapshot[0].id == receiver.id
        assert not snapshot[0].connected and adapter.status == 'unavailable'
        await adapter.close()
    asyncio.run(run())


def test_timeout_and_cancel_are_bounded():
    class Blocked:
        async def request(self, request):
            await asyncio.Event().wait()
        async def close(self):
            pass
    async def run():
        adapter = SnapcastControl('main', Blocked(), timeout=.01)
        assert await adapter.start() == ()
        assert adapter.status == 'unavailable'
        task = asyncio.create_task(adapter.refresh())
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await adapter.close()
    asyncio.run(run())


def test_control_queue_and_close_do_not_wait_for_lock():
    async def run():
        server = Server()
        adapter = server.adapter(timeout=.01)
        receiver, = await adapter.start()
        await adapter._lock.acquire()
        try:
            result = await asyncio.wait_for(adapter.set_volume(receiver.id, 20), .1)
            assert result.code == 'receiver_control_uncertain'
            await asyncio.wait_for(adapter.close(), .1)
            assert adapter.status == 'unavailable'
        finally:
            adapter._lock.release()
    asyncio.run(run())


def test_offline_intent_reconciles_and_capability_loss_is_visible():
    async def run():
        server = Server()
        adapter = server.adapter()
        receiver, = await adapter.start()
        server.failure = 'unavailable'
        await adapter.refresh()
        assert (await adapter.set_volume(receiver.id, 17)).status == 'failed'
        server.failure = None
        receiver, = await adapter.reconnect()
        assert receiver.volume_percent == 17
        server.clients[0]['config']['volume'] = {}
        receiver, = await adapter.refresh()
        assert not receiver.capabilities.volume and adapter.code == 'unsupported_capability'
        await adapter.close()
    asyncio.run(run())


def test_boolean_control_acknowledgment_is_not_applied():
    class Wrong(Server):
        async def handle(self, request):
            response = await super().handle(request)
            data = json.loads(request.content)
            if data['method'] == 'Client.SetVolume':
                return httpx.Response(200, json=dict(jsonrpc='2.0', id=data['id'], result=dict(volume=dict(percent=True, muted=False))))
            return response
    async def run():
        server = Wrong()
        adapter = server.adapter()
        receiver, = await adapter.start()
        assert (await adapter.set_volume(receiver.id, 1)).code == 'receiver_control_uncertain'
        await adapter.close()
    asyncio.run(run())


def test_snapshot_subscription_delivers_resnapshot():
    async def run():
        server = Server()
        adapter = server.adapter()
        stream = adapter.snapshots(.1)
        first = await anext(stream)
        server.clients[0]['connected'] = False
        second = await anext(stream)
        assert first[0].connected and not second[0].connected
        await stream.aclose()
        await adapter.close()
    asyncio.run(run())


@pytest.mark.parametrize('endpoint', ['http://example.com/jsonrpc', 'http://127.0.0.1:1780/', 'https://localhost/jsonrpc', 'http://user:pass@localhost/jsonrpc'])
def test_control_endpoint_is_local_and_explicit(endpoint):
    with pytest.raises(ValueError, match='local_jsonrpc_endpoint_required'):
        HTTPTransport(endpoint)


@pytest.mark.parametrize('kwargs', [dict(timeout=float('nan')), dict(timeout=float('inf')), dict(max_devices=True), dict(max_devices=1.5)])
def test_adapter_rejects_invalid_limits(kwargs):
    with pytest.raises(ValueError, match='invalid_adapter_configuration'):
        SnapcastControl('main', None, **kwargs)
