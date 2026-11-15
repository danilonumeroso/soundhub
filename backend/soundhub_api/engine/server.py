"""Async Unix IPC outside the protocol state machine."""
import asyncio
from collections import deque, OrderedDict
import logging
import os
import socket
import time
from pathlib import Path

from .protocol import InvalidFrame, encode

logger = logging.getLogger(__name__)


class Server:
    def __init__(self, engine, protocol, library=None):
        self.engine, self.protocol = engine, protocol
        self.library = library
        self.preparation_lock = asyncio.Lock()
        self.audio_task = None
        self.player_task = None
        if library and engine.pipeline:
            from .player import Player
            engine.player = Player(engine, library)
            engine.player.preparation_lock = self.preparation_lock
        self.clients = {}
        self.tasks = set()
        self.diagnostics = deque(maxlen=32)
        self.listener = None
        self.effect_cache = OrderedDict()
        self.effect_signatures = {}
        self.preparing = {}
        self.generations = dict(effect=0, ambience=0, music=0, scene=0)
        self.closing = False

    def publish(self, event):
        for writer, queue in list(self.clients.items()):
            try:
                if len(encode(event)) > self.engine.limits.message_bytes:
                    raise asyncio.QueueFull
                queue.put_nowait(event)
            except asyncio.QueueFull:
                # Disconnect forces a resnapshot; never silently omit a terminal event.
                logger.warning('Dropping IPC client: event queue full or event too large (event=%s)', event.get('type'))
                writer.close()
                del self.clients[writer]

    async def write(self, writer, queue):
        try:
            while True:
                writer.write(encode(await queue.get()))
                await asyncio.wait_for(writer.drain(), 5)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning('IPC client write failed; closing the connection', exc_info=True)
            raise

    def finish_preparation(self, command, code):
        prepared = self.engine.prepared.pop(command["command_id"], None)
        if hasattr(prepared, "close"):
            prepared.close()
        self.engine.scene_tokens.pop(command['command_id'], None)
        if self.engine.session['pending_scene_command_id'] == command['command_id']:
            self.engine.session['pending_scene_command_id'] = None
        logger.warning('Command %s %s rejected during preparation: %s', command['type'], command['command_id'][:8], code)
        result = self.engine.result(command, "rejected", code)
        original, _, expiry = self.engine.recent[command["command_id"]]
        self.engine.recent[command["command_id"]] = (original, result, expiry)
        self.publish(result)
        self.publish(self.engine.snapshot())

    async def prepare_command(self, command, group, generation):
        started = time.monotonic()
        try:
            async with self.preparation_lock:
                if generation != self.generations[group] or self.closing:
                    self.finish_preparation(command, "command_superseded")
                    return
                if command['type'] == 'activate_scene' and self.library:
                    from .scenes import prepare_scene
                    if self.engine.player and self.engine.player.warm:
                        stream = self.engine.player.warm[1]
                        self.engine.player.warm = None
                        stream.close()
                        if hasattr(stream, 'thread'):
                            await asyncio.to_thread(stream.thread.join, 3)
                    self.engine.prepared[command['command_id']] = await prepare_scene(self.library, command['payload'])
                if command['type'] in {'trigger_effect', 'start_ambience'} and self.library:
                    asset_id = command['payload']['asset_id']
                    prepared = None
                    worker = None
                    try:
                        if command['type'] == 'trigger_effect':
                            signature = await asyncio.to_thread(self.library.validate_effect_source, asset_id)
                            prepared = self.effect_cache.get(asset_id) if self.effect_signatures.get(asset_id) == signature else None
                            scene_effect = self.engine.scene_effects.get(asset_id)
                            if prepared is None and scene_effect and scene_effect[0] == signature:
                                prepared = scene_effect[1]
                            # Revalidate availability even for prepared local assets.
                            asset = await asyncio.to_thread(self.library.get_asset, asset_id)
                            if asset.get('availability', 'available') != 'available':
                                raise RuntimeError('asset_unavailable')
                            if prepared is None:
                                worker = asyncio.create_task(asyncio.to_thread(self.library.load_samples, asset_id, 10))
                                prepared = await asyncio.shield(worker)
                                if len(prepared) * 4 > 32 * 1024 * 1024:
                                    raise RuntimeError('cache_capacity')
                                while self.effect_cache and (len(self.effect_cache) >= 8 or sum(len(value) * 4 for value in self.effect_cache.values()) + len(prepared) * 4 > 32 * 1024 * 1024):
                                    evicted, _ = self.effect_cache.popitem(last=False)
                                    self.effect_signatures.pop(evicted, None)
                                self.effect_cache[asset_id] = prepared
                                self.effect_signatures[asset_id] = signature
                            if asset_id in self.effect_cache:
                                self.effect_cache.move_to_end(asset_id)
                        else:
                            pipeline = self.engine.pipeline
                            if asset_id in pipeline.layers:
                                raise RuntimeError('layer_exists')
                            if len(pipeline.layers) >= 2:
                                raise RuntimeError('layer_limit')
                            worker = asyncio.create_task(asyncio.to_thread(self.library.open_music, asset_id, loop=True))
                            prepared = await asyncio.shield(worker)
                    except asyncio.CancelledError:
                        if worker is not None:
                            prepared = await worker
                            if hasattr(prepared, 'close'):
                                prepared.close()
                        raise
                    except Exception as error:
                        logger.warning('Preparing %s %s failed: %s', command['type'], command['command_id'][:8], getattr(error, 'code', error), exc_info=True)
                        prepared = getattr(error, 'code', str(error)) or 'asset_not_ready'
                    self.engine.prepared[command['command_id']] = prepared
                    del prepared, worker
                # At most one bounded prepared replacement exists, in addition
                # to the playing source. Disk IO/validation never runs in tick.
                if command['type'] == 'play_asset' and self.library:
                    if self.engine.player:
                        warm = self.engine.player.warm
                        if warm:
                            warm[1].close()
                            self.engine.player.warm = None
                        if warm and hasattr(warm[1], 'thread'):
                            await asyncio.to_thread(warm[1].thread.join, 3)
                        outgoing = self.engine.pipeline.outgoing
                        if outgoing is not None:
                            outgoing.close()
                            self.engine.pipeline.outgoing = None
                            if hasattr(outgoing, 'thread'):
                                await asyncio.to_thread(outgoing.thread.join, 3)
                    worker = None
                    try:
                        worker = asyncio.create_task(asyncio.to_thread(self.library.open_music, command['payload']['asset_id']))
                        try:
                            samples = await asyncio.shield(worker)
                        except asyncio.CancelledError:
                            prepared = await worker
                            prepared.close()
                            raise
                    except Exception:
                        logger.warning('Preparing play_asset %s failed', command['command_id'][:8], exc_info=True)
                        samples = None
                    if samples is not None:
                        self.engine.prepared[command['command_id']] = samples
                    # The long-lived IPC coroutine must not retain the last
                    # source after stop/replacement via a task result/local.
                    del samples, worker
            if generation != self.generations[group] or self.closing:
                self.finish_preparation(command, "command_superseded")
            else:
                logger.info('Prepared %s %s in %.2fs', command['type'], command['command_id'][:8], time.monotonic() - started)
                self.engine.queue.append(command)
        except asyncio.CancelledError:
            self.finish_preparation(command, "command_superseded")
            raise
        except Exception as error:
            code = getattr(error, 'code', str(error))
            logger.error('Preparing %s %s raised %s', command['type'], command['command_id'][:8], code, exc_info=True)
            self.finish_preparation(command, code if code in {'asset_not_ready', 'asset_unavailable', 'decoder_capacity', 'invalid_payload', 'effect_too_long'} else 'asset_not_ready')

    def dispatch(self, command):
        if self.closing:
            self.publish(self.engine.result(command, 'rejected', 'output_not_ready'))
            return
        kind = command["type"]
        duplicate = command['command_id'] in self.engine.recent
        outcome = self.engine.admit(command)
        if kind != 'request_snapshot':
            level = logging.INFO if outcome['status'] == 'accepted' else logging.WARNING
            logger.log(level, 'Command %s %s: %s%s', kind, command['command_id'][:8], outcome['status'], f" ({outcome['code']})" if outcome.get('code') else '')
        self.publish(outcome)
        if duplicate or outcome["status"] != "accepted":
            return
        # A duplicate accepted command already owns its preparation or queue slot.
        if command["command_id"] in self.preparing:
            return
        invalidated = {"activate_scene": ("effect", "ambience", "music", "scene"), "stop_effects": ("effect", "scene"), "stop_ambience": ("ambience", "scene"),
                       "stop_music": ("music",), "set_queue": ("music",),
                       "stop_session": ("effect", "ambience", "music", "scene")}.get(kind, ())
        for group in invalidated:
            self.generations[group] += 1
        if kind not in {'request_snapshot', 'trigger_effect', 'activate_scene'} and 'scene' not in invalidated:
            self.generations['scene'] += 1
        self.engine.scene_generation = self.generations['scene']
        if self.library and kind in {"trigger_effect", "start_ambience", "play_asset", "activate_scene"}:
            # Reserve the command ID and sequence before asynchronous preparation.
            # Stops can execute while cold decoding runs, without stale-sequence replay.
            self.engine.queue.remove(command)
            if len(self.preparing) >= self.engine.limits.commands:
                self.finish_preparation(command, "queue_full")
                return
            group = {"trigger_effect": "effect", "start_ambience": "ambience", "play_asset": "music", "activate_scene": "scene"}[kind]
            if kind == 'activate_scene':
                self.engine.session['pending_scene_command_id'] = command['command_id']
                self.engine.scene_tokens[command['command_id']] = self.generations['scene']
            task = asyncio.create_task(self.prepare_command(command, group, self.generations[group]))
            self.preparing[command["command_id"]] = task
            task.add_done_callback(lambda _, key=command["command_id"]: self.preparing.pop(key, None))
        elif not self.engine.pipeline:
            for event in self.engine.step():
                self.publish(event)

    async def connection(self, reader, writer):
        if len(self.clients) >= self.engine.limits.commands:
            writer.close()
            await writer.wait_closed()
            return
        task = asyncio.current_task()
        self.tasks.add(task)
        queue = asyncio.Queue(self.engine.limits.events)
        self.clients[writer] = queue
        queue.put_nowait(self.engine.snapshot())
        logger.info('IPC client connected (%d active)', len(self.clients))
        output = asyncio.create_task(self.write(writer, queue))
        output.add_done_callback(lambda _: writer.close())
        try:
            while not reader.at_eof():
                try:
                    frame = await reader.readline()
                    if not frame:
                        break
                    command = self.protocol.decode(frame)
                except InvalidFrame as error:
                    logger.warning('Invalid IPC frame: %s', error.code)
                    self.diagnostics.append(error.code)
                    if error.command is None:
                        break
                    self.publish(self.engine.result(error.command, 'rejected', error.code))
                    continue
                except (ValueError, asyncio.LimitOverrunError):
                    logger.warning('Unreadable IPC frame; closing the connection')
                    self.diagnostics.append('invalid_payload')
                    break
                self.dispatch(command)
        finally:
            self.clients.pop(writer, None)
            logger.info('IPC client disconnected (%d active)', len(self.clients))
            output.cancel()
            await asyncio.gather(output, return_exceptions=True)
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), 5)
            except (OSError, asyncio.TimeoutError):
                pass
            self.tasks.discard(task)

    async def start(self, path):
        self.path = Path(path)
        # Never unlink another process's live socket or an arbitrary file.
        if self.path.exists() or self.path.is_symlink():
            raise FileExistsError(str(path))
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.bind(str(path))
            sock.setblocking(False)
            self.listener = await asyncio.start_unix_server(self.connection, sock=sock, limit=self.engine.limits.message_bytes)
        except BaseException:
            sock.close()
            raise
        os.chmod(path, 0o600)
        self.socket_identity = self.path.stat().st_ino
        if self.engine.pipeline:
            self.audio_task = asyncio.create_task(self.audio_loop())
            if self.engine.player:
                self.player_task = asyncio.create_task(self.engine.player.run())

    async def audio_loop(self):
        try:
            await self._audio_loop()
        except asyncio.CancelledError:
            raise
        except Exception:
            # Without this the task would die silently while sources keep running.
            logger.critical('Audio loop crashed; no more audio is rendered', exc_info=True)
            raise

    async def _audio_loop(self):
        last_late_log = 0.
        while True:
            pipeline = self.engine.pipeline
            if pipeline.next_deadline is None or pipeline.clock() >= pipeline.next_deadline:
                late = 0. if pipeline.next_deadline is None else pipeline.clock() - pipeline.next_deadline
                if late > .1 and time.monotonic() - last_late_log > 5:
                    last_late_log = time.monotonic()
                    logger.warning('Audio loop is running %.0f ms late', late * 1000)
                events = self.engine.step()
                pipeline.tick()
                for event in events:
                    self.publish(event)
            # Sleep against the sample deadline, excluding render/IPC work.
            # A fixed polling interval adds that work to every audio period.
            delay = max(0, pipeline.next_deadline - pipeline.clock())
            await asyncio.sleep(delay)

    async def close(self):
        self.closing = True
        preparations = list(self.preparing.values())
        for task in preparations:
            task.cancel()
        await asyncio.gather(*preparations, return_exceptions=True)
        if self.player_task:
            self.player_task.cancel()
            await asyncio.gather(self.player_task, return_exceptions=True)
        if self.audio_task:
            self.audio_task.cancel()
            await asyncio.gather(self.audio_task, return_exceptions=True)
        if self.engine.pipeline:
            self.engine.pipeline.close()
        if self.listener:
            self.listener.close()
            await self.listener.wait_closed()
        for writer in list(self.clients):
            writer.close()
        tasks = list(self.tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for prepared in self.engine.prepared.values():
            if hasattr(prepared, 'close'):
                prepared.close()
        self.engine.prepared.clear()
        self.effect_cache.clear()
        self.effect_signatures.clear()
        if self.library:
            from .music import close_decoders
            await asyncio.to_thread(close_decoders)
        if self.listener and self.path.exists() and self.path.stat().st_ino == self.socket_identity:
            self.path.unlink()
