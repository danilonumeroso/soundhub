"""Bounded HTTP JSON-RPC adapter; native identities remain private."""
import asyncio
from dataclasses import replace
import json
import logging
import math
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5

from ..receivers import Capabilities, ControlResult, Receiver

logger = logging.getLogger(__name__)


class HTTPTransport:
    def __init__(self, endpoint, *, timeout=2, max_bytes=262144, transport=None):
        import httpx
        if type(max_bytes) is not int or max_bytes < 1 or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError('invalid_transport_limits')
        url = urlsplit(endpoint)
        if url.scheme != 'http' or url.hostname not in {'127.0.0.1', 'localhost', '::1'} or url.path != '/jsonrpc' or url.username or url.password or url.query or url.fragment:
            raise ValueError('local_jsonrpc_endpoint_required')
        # Snapserver's embedded HTTP server answers out of step on reused connections (empty or
        # mismatched JSON-RPC replies), so every request opens a fresh connection.
        self.client = httpx.AsyncClient(timeout=timeout, follow_redirects=False, trust_env=False, transport=transport,
            limits=httpx.Limits(max_keepalive_connections=0), headers={'Connection': 'close'})
        self.endpoint, self.max_bytes = endpoint, max_bytes

    async def request(self, request):
        async with self.client.stream('POST', self.endpoint, json=request) as response:
            response.raise_for_status()
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > self.max_bytes:
                    raise ValueError('response_too_large')
            return json.loads(body, parse_constant=lambda _: (_ for _ in ()).throw(ValueError('invalid_number')))

    async def close(self):
        await self.client.aclose()


class SnapcastControl:
    def __init__(self, adapter_id, transport, *, max_devices=64, timeout=3):
        if not isinstance(adapter_id, str) or not adapter_id or type(max_devices) is not int or max_devices < 1 or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError('invalid_adapter_configuration')
        self.adapter_id, self.transport = adapter_id, transport
        self.max_devices, self.timeout = max_devices, timeout
        self.receivers, self._native = {}, {}
        self.status, self.code = 'unavailable', 'not_connected'
        self._sequence, self._closed = 0, False
        self._lock = asyncio.Lock()
        self._desired = {}

    async def snapshots(self, interval=2):
        """Explicit bounded polling subscription; each delivery is authoritative."""
        if not isinstance(interval, (int, float)) or not math.isfinite(interval) or interval < 0.1:
            raise ValueError('poll_interval_too_short')
        while not self._closed:
            yield await self.refresh()
            await asyncio.sleep(interval)

    async def _rpc(self, method, params=None):
        self._sequence += 1
        request = dict(jsonrpc='2.0', id=self._sequence, method=method)
        if params is not None:
            request['params'] = params
        response = await asyncio.wait_for(self.transport.request(request), self.timeout)
        if not isinstance(response, dict) or response.get('jsonrpc') != '2.0' or type(response.get('id')) is not int or response['id'] != request['id'] or ('result' in response) == ('error' in response):
            raise ValueError('invalid_rpc_response')
        if 'error' in response:
            error = response['error']
            if not isinstance(error, dict) or type(error.get('code')) is not int or not isinstance(error.get('message'), str):
                raise ValueError('invalid_rpc_error')
            raise ValueError('provider_rejected')
        return response['result']

    def _offline(self):
        self.status, self.code = 'unavailable', 'receiver_control_unavailable'
        self.receivers = {key: replace(value, connected=False, volume_percent=None, muted=None) for key, value in self.receivers.items()}

    async def start(self):
        return await self.refresh()

    async def refresh(self):
        try:
            return await asyncio.wait_for(self._refresh(), self.timeout)
        except asyncio.TimeoutError:
            logger.warning('Snapcast refresh timed out after %ss', self.timeout)
            self._offline()
            return tuple(self.receivers.values())

    async def reconnect(self):
        return await self.refresh()

    async def _refresh(self):
        async with self._lock:
            if self._closed:
                return tuple(self.receivers.values())
            try:
                result = await self._rpc('Server.GetStatus')
                groups = result['server']['groups']
                if not isinstance(groups, list) or len(groups) > self.max_devices:
                    raise ValueError('invalid_groups')
                current, native = {}, {}
                for group in groups:
                    clients = group['clients']
                    if not isinstance(clients, list) or len(clients) > self.max_devices:
                        raise ValueError('invalid_clients')
                    for client in clients:
                        identity, connected = client['id'], client['connected']
                        if not isinstance(identity, str) or not identity or len(identity) > 512 or type(connected) is not bool:
                            raise ValueError('invalid_client')
                        key = str(uuid5(NAMESPACE_URL, self.adapter_id + '\0' + identity))
                        if key in current or len(current) >= self.max_devices:
                            raise ValueError('duplicate_or_excess_clients')
                        config = client.get('config', {})
                        volume = config.get('volume', {})
                        percent, muted = volume.get('percent'), volume.get('muted')
                        # SetVolume takes both fields; partial observations cannot safely be controlled.
                        capable = type(percent) is int and 0 <= percent <= 100 and type(muted) is bool
                        title = config.get('name')
                        if not isinstance(title, str) or not title:
                            title = 'Receiver ' + key[:8]
                        current[key] = Receiver(key, self.adapter_id, title[:256], Capabilities(volume=capable, mute=capable), connected,
                            percent if capable and connected else None, muted if capable and connected else None)
                        native[key] = identity
                for key, old in self.receivers.items():
                    if key not in current and len(current) < self.max_devices:
                        current[key] = replace(old, connected=False, volume_percent=None, muted=None)
                if self._closed:
                    return tuple(self.receivers.values())
                self.receivers, self._native = current, native
                self._desired = {key: value for key, value in self._desired.items() if key in current}
                self.status, self.code = 'ready', 'snapshot_current'
                for key, wanted in self._desired.items():
                    receiver = self.receivers.get(key)
                    if receiver is None or not receiver.connected:
                        continue
                    if not receiver.capabilities.volume or not receiver.capabilities.mute:
                        self.code = 'unsupported_capability'
                        continue
                    volume = dict(percent=receiver.volume_percent, muted=receiver.muted)
                    volume.update(wanted)
                    if volume != dict(percent=receiver.volume_percent, muted=receiver.muted):
                        await self._apply(key, volume)
            except asyncio.CancelledError:
                self._offline()
                raise
            except Exception as exc:
                logger.warning('Snapcast refresh failed: %s: %s', type(exc).__name__, exc)
                self._offline()
            return tuple(self.receivers.values())

    async def _set(self, device_id, capability, value):
        try:
            return await asyncio.wait_for(self._set_locked(device_id, capability, value), self.timeout)
        except asyncio.TimeoutError:
            logger.warning('Snapcast %s control timed out after %ss', capability, self.timeout)
            self._offline()
            return ControlResult('failed', 'receiver_control_uncertain')

    async def _set_locked(self, device_id, capability, value):
        async with self._lock:
            receiver = self.receivers.get(device_id)
            if receiver is None:
                return ControlResult('rejected', 'device_not_found')
            if not getattr(receiver.capabilities, capability):
                return ControlResult('rejected', 'unsupported_capability')
            field = 'percent' if capability == 'volume' else 'muted'
            self._desired.setdefault(device_id, {})[field] = value
            if self._closed or not receiver.connected or self.status != 'ready':
                return ControlResult('failed', 'receiver_unavailable')
            volume = dict(percent=receiver.volume_percent, muted=receiver.muted)
            volume[field] = value
            try:
                await self._apply(device_id, volume)
                return ControlResult('applied', 'receiver_control_applied')
            except asyncio.CancelledError:
                self._offline()
                raise
            except Exception as exc:
                logger.warning('Snapcast %s control failed: %s: %s', capability, type(exc).__name__, exc)
                self._offline()
                return ControlResult('failed', 'receiver_control_uncertain')

    async def _apply(self, device_id, volume):
        result = await self._rpc('Client.SetVolume', dict(id=self._native[device_id], volume=volume))
        if self._closed:
            raise ConnectionError('adapter_closed')
        observed = result.get('volume') if isinstance(result, dict) else None
        if not isinstance(observed, dict) or type(observed.get('percent')) is not int or type(observed.get('muted')) is not bool or observed != volume:
            raise ValueError('unconfirmed_control')
        self.receivers[device_id] = replace(self.receivers[device_id], volume_percent=volume['percent'], muted=volume['muted'])

    async def set_volume(self, device_id, percent):
        if type(percent) is not int or not 0 <= percent <= 100:
            return ControlResult('rejected', 'invalid_volume')
        return await self._set(device_id, 'volume', percent)

    async def set_mute(self, device_id, muted):
        if type(muted) is not bool:
            return ControlResult('rejected', 'invalid_mute')
        return await self._set(device_id, 'mute', muted)

    async def close(self):
        self._closed = True
        self._offline()
        await asyncio.wait_for(self.transport.close(), self.timeout)
