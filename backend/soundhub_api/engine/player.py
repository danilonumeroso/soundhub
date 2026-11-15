"""Engine-owned ordered queue; preparation runs outside the audio scheduler."""
import asyncio
import logging
import random
from uuid import uuid4

logger = logging.getLogger(__name__)


class Player:
    def __init__(self, engine, library, randomizer=None):
        self.engine, self.library = engine, library
        self.random = randomizer or random.Random()
        self.order = []
        self.history = []
        self.pending = None
        self.generation = 0
        self.warm = None
        self.duration = None
        self.failed = set()
        self.running = False
        self.intended_paused = False
        self.record_history = True
        self.preparation_lock = asyncio.Lock()
        self.command = None

    def complete(self, status='applied', code=None):
        if self.command is not None:
            command, self.command = self.command, None
            result = self.engine.result(command, status, code)
            original, _, expiry = self.engine.recent[command['command_id']]
            self.engine.recent[command['command_id']] = (original, result, expiry)
            self.engine.events.extend([result, self.engine.snapshot()])

    @property
    def session(self):
        return self.engine.session

    def entry(self, identifier):
        return next((entry for entry in self.session['music_queue'] if entry['id'] == identifier), None)

    def invalidate(self):
        self.generation += 1
        self.pending = None
        if self.warm:
            self.warm[1].close()
            self.warm = None

    def stop(self):
        self.complete('rejected', 'command_superseded')
        self.invalidate()
        self.running = False

    def request(self, identifier, position=0, paused=False, record_history=True):
        self.generation += 1
        self.pending = (identifier, position, paused)
        self.running = True
        self.intended_paused = paused
        self.record_history = record_history
        self.session['music_error'] = None

    def set_queue(self, entries, selected):
        if len(entries) > 256 or len({e['id'] for e in entries}) != len(entries) or (selected is not None and selected not in {e['id'] for e in entries}):
            raise ValueError('invalid_queue')
        self.stop()
        self.engine.pipeline.stop_music()
        self.session['music_queue'] = entries
        self.session['current_queue_entry_id'] = None
        self.session['music_entry_id'] = None
        self.history = []
        self.failed.clear()
        self.order = [e['id'] for e in entries]
        if self.session['shuffle']:
            if selected:
                self.order.remove(selected)
            self.random.shuffle(self.order)
            if selected:
                self.order.insert(0, selected)
        if entries:
            self.request(selected or self.order[0])

    def next_id(self, automatic=False):
        current = self.session['current_queue_entry_id']
        if not self.order:
            return None
        if automatic and self.session['loop'] == 'track' and current not in self.failed:
            return current
        index = self.order.index(current) if current in self.order else -1
        candidates = self.order[index + 1:]
        if self.session['loop'] == 'playlist':
            candidates += self.order[:index + 1]
        return next((identifier for identifier in candidates if identifier not in self.failed), None)

    def navigate(self, previous=False):
        current = self.session['current_queue_entry_id']
        target = self.history.pop() if previous and self.history else (current if previous else self.next_id())
        if target is None:
            self.stop()
            self.engine.pipeline.stop_music()
        else:
            self.request(target, paused=self.intended_paused, record_history=not previous)

    def options(self, payload):
        self.generation += 1
        self.session.update(payload)
        if payload['shuffle']:
            current = self.session['current_queue_entry_id']
            remaining = [e['id'] for e in self.session['music_queue'] if e['id'] != current]
            self.random.shuffle(remaining)
            self.order = ([current] if current else []) + remaining
        else:
            self.order = [e['id'] for e in self.session['music_queue']]
        if self.warm:
            self.warm[1].close()
            self.warm = None

    async def prepare(self, identifier, position):
        async with self.preparation_lock:
            return await self._prepare(identifier, position)

    async def _prepare(self, identifier, position):
        entry = self.entry(identifier)
        if entry is None:
            raise ValueError('asset_not_ready')
        asset = await asyncio.to_thread(self.library.get_asset, entry['asset_id'])
        duration = asset['duration_seconds']
        position = min(position, max(0, duration - 1 / 48000))
        # Cancellation must not orphan a decoder returned by the worker.
        deadline = asyncio.get_running_loop().time() + 3
        while True:
            worker = asyncio.create_task(asyncio.to_thread(self.library.open_music, entry['asset_id'], position))
            try:
                stream = await asyncio.shield(worker)
                break
            except asyncio.CancelledError:
                try:
                    stream = await worker
                    stream.close()
                except Exception:
                    pass
                raise
            except Exception as error:
                if getattr(error, 'code', None) != 'decoder_capacity' or asyncio.get_running_loop().time() >= deadline:
                    raise
                await asyncio.sleep(.01)
        return stream, position, duration

    async def run(self):
        pipeline = self.engine.pipeline
        try:
            while True:
                if self.session['pending_scene_command_id']:
                    await asyncio.sleep(.02)
                    continue
                if self.pending:
                    identifier, position, paused = self.pending
                    token = self.generation
                    stream = None
                    try:
                        if self.warm and self.warm[0] == identifier and position == 0:
                            _, stream, duration = self.warm
                            self.warm = None
                        else:
                            released = [self.warm[1]] if self.warm else []
                            if self.warm:
                                self.warm[1].close()
                                self.warm = None
                            # Seeking/replacement can release both active fade
                            # slots; worker reaping stays off the render task.
                            released += [source for source in (pipeline.music, pipeline.outgoing) if hasattr(source, 'thread')]
                            pipeline.stop_music()
                            for source in released:
                                if hasattr(source, 'thread'):
                                    await asyncio.to_thread(source.thread.join, 3)
                            stream, position, duration = await self.prepare(identifier, position)
                        if token != self.generation:
                            stream.close()
                            continue
                        current = self.session['current_queue_entry_id']
                        if current and current != identifier and self.record_history:
                            self.history.append(current)
                            self.history = self.history[-256:]
                        fade = min(self.session['crossfade_seconds'], max(0, (self.duration or 0) - pipeline.music_cursor / 96000)) if pipeline.music else 0
                        pipeline.play_music(stream, fade, pipeline.music_source_gain)
                        pipeline.music_cursor = int(position * 48000) * 2
                        if self.intended_paused:
                            pipeline.pause_music()
                        self.duration = duration
                        self.session['current_queue_entry_id'] = identifier
                        self.session['music_entry_id'] = self.entry(identifier)['asset_id']
                        self.pending = None
                        self.session['music_error'] = None
                        self.engine.revision += 1
                        self.complete()
                    except Exception as error:
                        logger.warning('Player could not start asset %s: %s', identifier, getattr(error, 'code', error), exc_info=True)
                        if stream is not None and stream is not pipeline.music and stream is not pipeline.outgoing:
                            stream.close()
                        if token == self.generation:
                            self.complete('rejected', 'asset_not_ready')
                            self.failed.add(identifier)
                            self.session['current_queue_entry_id'] = identifier
                            self.session['music_error'] = getattr(error, 'code', 'asset_not_ready')
                            self.pending = None
                            target = self.next_id(automatic=True)
                            if target:
                                self.request(target)
                            else:
                                self.running = False
                elif self.running and not pipeline.music_paused and pipeline.state != 'paused':
                    if self.duration is None and self.session['music_entry_id']:
                        token, asset_id = self.generation, self.session['music_entry_id']
                        try:
                            asset = await asyncio.to_thread(self.library.get_asset, asset_id)
                            if token == self.generation and asset_id == self.session['music_entry_id']:
                                self.duration = asset['duration_seconds']
                        except Exception:
                            pass
                        if token != self.generation:
                            continue
                    if not pipeline.music and pipeline.music_error:
                        self.failed.add(self.session['current_queue_entry_id'])
                    target = self.next_id(automatic=True)
                    if not pipeline.music:
                        self.session['music_error'] = pipeline.music_error
                        if target:
                            self.request(target)
                        else:
                            self.stop()
                    elif target and pipeline.outgoing is None:
                        if self.warm is None:
                            token = self.generation
                            try:
                                stream, _, duration = await self.prepare(target, 0)
                                if token == self.generation and target == self.next_id(automatic=True):
                                    self.warm = (target, stream, duration)
                                else:
                                    stream.close()
                            except Exception:
                                self.failed.add(target)
                        elif self.duration is not None and self.session['crossfade_seconds'] > 0 and self.duration - pipeline.music_cursor / 96000 <= self.session['crossfade_seconds']:
                            self.request(self.warm[0])
                await asyncio.sleep(.02)
        finally:
            self.stop()
