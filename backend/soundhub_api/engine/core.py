"""Bounded protocol state without audio or distribution dependencies."""
from collections import OrderedDict, deque
from copy import deepcopy
from dataclasses import dataclass
import math
import time
from uuid import uuid4


@dataclass(frozen=True)
class Limits:
    message_bytes: int = 65536
    commands: int = 32
    events: int = 128
    recent_ids: int = 1024
    retention_seconds: float = 300

    def __post_init__(self):
        for value in (self.message_bytes, self.commands, self.events, self.recent_ids):
            if type(value) is not int or value <= 0:
                raise ValueError('limits must be positive integers')
        if not math.isfinite(self.retention_seconds) or self.retention_seconds <= 0:
            raise ValueError('retention must be finite and positive')


class Engine:
    """Single-owner protocol admission; audio execution is deliberately unavailable."""
    def __init__(self, limits=Limits(), clock=time.monotonic, pipeline=None):
        self.pipeline = pipeline
        self.player = None
        self.events = deque()
        self.prepared = {}
        self.scene_generation = 0
        self.scene_tokens = {}
        self.scene_definition = None
        self.scene_effects = {}
        self.limits, self.clock = limits, clock
        self.instance_id = str(uuid4())
        self.revision = self.sequence = 0
        self.queue = deque()
        self.recent = OrderedDict()
        self.session = dict(id=str(uuid4()), selected_scene_id=None, dirty=False,
            status='idle', music_entry_id=None, music_position_samples=0,
            master_gain=1, layers=[], bindings=[], active_effect_ids=[],
            music_source_gain=1,
            pending_scene_command_id=None, music_queue=[], current_queue_entry_id=None,
            loop='off', shuffle=False, crossfade_seconds=0, music_error=None,
            mix=dict(master_gain=1, music_gain=1, effects_gain=1, ambience_gain=1), mix_peak=0, mix_error=None)

    def snapshot(self):
        if self.pipeline:
            self.session['layers'] = [dict(id=key, asset_id=value.get('asset_id', key), role='ambience', gain=value['gain'], loop=True, fade_in_ms=0, fade_out_ms=0) for key, value in self.pipeline.layers.items()]
            self.session['active_effect_ids'] = [effect['id'] for effect in self.pipeline.effects]
            self.session['mix'] = dict(self.pipeline.mix)
            self.session['master_gain'] = self.pipeline.mix['master_gain']
            self.session['music_source_gain'] = self.pipeline.music_source_gain
            self.session['mix_peak'] = self.pipeline.mix_peak
            self.session['mix_error'] = self.pipeline.mix_error
            self.session['music_position_samples'] = self.pipeline.music_cursor // 2
            self.session['status'] = ('paused' if self.pipeline.music_paused or self.pipeline.state == 'paused'
                else 'playing' if self.pipeline.music or self.pipeline.layers or self.pipeline.effects else 'buffering' if self.player and self.player.pending else 'idle')
            if self.pipeline.music_error:
                self.session['music_error'] = self.pipeline.music_error
        return dict(protocol_version=1, engine_instance_id=self.instance_id,
            revision=self.revision, last_sequence=self.sequence, sample_position=self.pipeline.sample_position if self.pipeline else 0, session=deepcopy(self.session),
            transport_status=self.pipeline.sink.status if self.pipeline else 'unavailable', device_states=[])

    def result(self, command, status, code=None):
        self.revision += 1
        return dict(protocol_version=1, engine_instance_id=self.instance_id,
            revision=self.revision, command_id=command['command_id'],
            sequence=command['sequence'], status=status, code=code,
            sample_position=self.pipeline.sample_position if self.pipeline and status == 'applied' else None)

    def admit(self, command):
        now = self.clock()
        for key, (_, result, expiry) in list(self.recent.items()):
            if expiry <= now and result['status'] != 'accepted':
                del self.recent[key]
        key = command['command_id']
        if key in self.recent:
            original, result, _ = self.recent[key]
            return deepcopy(result) if original == command else self.result(command, 'rejected', 'command_id_conflict')
        if command['sequence'] <= self.sequence:
            return self.result(command, 'rejected', 'stale_sequence')
        self.sequence = command['sequence']
        if len(self.queue) >= self.limits.commands or len(self.recent) >= self.limits.recent_ids:
            return self.result(command, 'rejected', 'queue_full')
        result = self.result(command, 'accepted')
        self.recent[key] = (deepcopy(command), result, now + self.limits.retention_seconds)
        self.queue.append(deepcopy(command))
        return result

    def step(self):
        deferred = list(self.events)
        self.events.clear()
        if not self.queue:
            return deferred
        command = self.queue.popleft()
        kind, payload = command['type'], command['payload']
        status, code = 'applied', None
        samples = None
        try:
            if kind == 'request_snapshot':
                pass
            elif not self.pipeline:
                raise RuntimeError('asset_not_ready')
            elif kind == 'activate_scene':
                samples = self.prepared.pop(command['command_id'], None)
                token = self.scene_tokens.pop(command['command_id'], None)
                if token != self.scene_generation:
                    raise RuntimeError('command_superseded')
                if samples is None:
                    raise RuntimeError('asset_not_ready')
                scene = samples.scene
                self.pipeline.activate_scene(samples.music, samples.layers, scene['mix'], scene['transition_ms'], scene['music']['gain'] if scene['music'] else 1)
                samples.music = None
                samples.layers = []
                if self.player:
                    self.player.stop()
                    self.player.order = [item['id'] for item in samples.entries]
                    self.player.history = []
                    self.player.failed.clear()
                    self.player.duration = samples.duration
                    self.player.running = bool(samples.entries)
                    self.player.intended_paused = False
                music = scene['music']
                self.session.update(selected_scene_id=scene['id'], dirty=False, bindings=deepcopy(scene['bindings']),
                    pending_scene_command_id=None, music_queue=samples.entries,
                    current_queue_entry_id=samples.entries[0]['id'] if samples.entries else None,
                    music_entry_id=samples.entries[0]['asset_id'] if samples.entries else None,
                    loop=music.get('loop_mode', ('track' if music['source_kind'] == 'asset' else 'playlist') if music['loop'] else 'off') if music else 'off',
                    shuffle=music['shuffle'] if music else False, crossfade_seconds=music['crossfade_seconds'] if music else 0,
                    music_error=None)
                for layer in scene['layers']:
                    self.pipeline.layers[layer['id']]['asset_id'] = layer['asset_id']
                self.scene_definition = deepcopy(scene)
                self.scene_effects = samples.effects
            elif kind == 'play_asset':
                samples = self.prepared.pop(command['command_id'], None)
                if samples is None:
                    raise RuntimeError('asset_not_ready')
                self.pipeline.play_music(samples)
                self.session['music_entry_id'] = payload['asset_id']
                if self.player:
                    self.player.stop()
                    identifier = str(uuid4())
                    self.session['music_queue'] = [dict(id=identifier, asset_id=payload['asset_id'])]
                    self.session['current_queue_entry_id'] = identifier
                    self.player.order = [identifier]
                    self.player.history = []
                    self.player.running = True
                    self.player.duration = None
            elif kind in {'trigger_effect', 'start_ambience'}:
                samples = self.prepared.pop(command['command_id'], None)
                if isinstance(samples, str):
                    raise RuntimeError(samples)
                if samples is None:
                    raise RuntimeError('asset_not_ready')
                if kind == 'trigger_effect':
                    self.pipeline.trigger_effect(samples, payload['gain'])
                else:
                    self.pipeline.start_ambience(payload['asset_id'], samples, payload['gain'])
            elif kind == 'stop_ambience':
                self.pipeline.stop_ambience(payload['layer_id'], payload['fade_ms'])
            elif kind == 'stop_effects':
                self.pipeline.stop_effects(payload['fade_ms'])
            elif kind == 'set_mix':
                self.pipeline.set_mix({key: value for key, value in payload.items() if key != 'fade_ms'}, payload['fade_ms'])
            elif kind == 'pause_music':
                self.pipeline.pause_music()
                if self.player:
                    self.player.intended_paused = True
            elif kind == 'stop_music':
                self.pipeline.stop_music()
                if self.player:
                    self.player.stop()
                self.session['music_entry_id'] = None
            elif kind == 'resume_session':
                if self.player and self.player.pending:
                    self.player.intended_paused = False
                else:
                    self.pipeline.resume_music()
                    if self.player:
                        self.player.intended_paused = False
            elif kind == 'stop_session':
                self.pipeline.stop_session(payload.get('fade_ms', 0))
                if self.player:
                    self.player.stop()
                self.session['music_entry_id'] = None
            elif kind == 'set_queue' and self.player:
                self.player.complete('rejected', 'command_superseded')
                self.player.set_queue(deepcopy(payload['entries']), payload['current_entry_id'])
            elif kind in {'next_music', 'previous_music'} and self.player:
                self.player.complete('rejected', 'command_superseded')
                self.player.navigate(kind == 'previous_music')
            elif kind == 'seek_music' and self.player:
                identifier = self.session['current_queue_entry_id']
                if not identifier:
                    raise RuntimeError('asset_not_ready')
                self.player.complete('rejected', 'command_superseded')
                self.player.request(identifier, payload['position_seconds'], self.pipeline.music_paused)
            elif kind == 'set_playback_options' and self.player:
                self.player.options(payload)
            else:
                raise RuntimeError('asset_not_ready')
        except (RuntimeError, ValueError) as error:
            if hasattr(samples, 'close'):
                samples.close()
            status, code = 'rejected', str(error)
        if kind == 'activate_scene' and self.session['pending_scene_command_id'] == command['command_id']:
            self.session['pending_scene_command_id'] = None
        if status == 'applied' and self.session['selected_scene_id'] and kind in {
                'play_asset', 'start_ambience', 'stop_ambience', 'set_mix', 'stop_music',
                'set_queue', 'set_playback_options', 'stop_session'}:
            self.session['dirty'] = True
        if status == 'applied' and kind in {'set_queue', 'next_music', 'previous_music', 'seek_music'} and self.player and self.player.pending:
            self.player.command = command
            return deferred + [self.snapshot()]
        result = self.result(command, status, code)
        original, _, expiry = self.recent[command['command_id']]
        self.recent[command['command_id']] = (original, result, expiry)
        return deferred + [result, self.snapshot()]
