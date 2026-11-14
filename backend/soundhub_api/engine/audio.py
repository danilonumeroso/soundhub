"""Provider-neutral bounded PCM prototype, independent of command IPC."""
from array import array
from dataclasses import dataclass
import math
import time
from typing import Protocol
from uuid import uuid4


@dataclass(frozen=True)
class PCMFormat:
    sample_rate: int = 48000
    channels: int = 2
    encoding: str = 'float32'


FORMAT = PCMFormat()


class PCMSink(Protocol):
    status: str
    def start(self, format: PCMFormat, block_frames: int) -> None: ...
    def submit(self, position: int, samples: array) -> str: ...
    def service(self) -> None: ...
    def discard(self) -> None: ...
    def close(self) -> None: ...


class AudioPipeline:
    """Monotonic block scheduler with a single bounded prepared one-shot."""
    def __init__(self, sink: PCMSink, block_frames=480, grace_seconds=0.25,
                 max_effect_frames=48000, clock=time.monotonic):
        if type(block_frames) is not int or not 480 <= block_frames <= 960:
            raise ValueError('block_frames must be 480 through 960')
        if not math.isfinite(grace_seconds) or grace_seconds <= 0:
            raise ValueError('grace_seconds must be finite and positive')
        if type(max_effect_frames) is not int or max_effect_frames <= 0:
            raise ValueError('max_effect_frames must be positive')
        self.sink, self.clock = sink, clock
        self.block_frames, self.grace_seconds = block_frames, grace_seconds
        self.max_effect_frames = max_effect_frames
        self.sample_position = self.output_position = self.effect_cursor = 0
        self.effect = array('f')
        self.music = array('f')
        self.music_cursor = 0
        self.music_paused = False
        self.music_source_gain = self.outgoing_gain = 1.
        self.music_error = None
        self.outgoing = None
        self.fade_samples = self.fade_cursor = 0
        self.state = 'idle'
        self.failure_since = self.next_deadline = None
        self.closed = False
        self.effects = []
        self.layers = {}
        self.outgoing_layers = []
        self.mix = dict(master_gain=1., music_gain=1., effects_gain=1., ambience_gain=1.)
        self.mix_current = dict(self.mix)
        self.mix_remaining = 0
        self.mix_peak = 0.
        self.mix_error = None
        self.session_stop_remaining = None
        self.session_stop_total = 0
        try:
            sink.start(FORMAT, block_frames)
        except Exception:
            sink.close()
            raise

    def trigger(self, samples):
        if self.closed or self.state == 'paused' or self.sink.status != 'ready':
            raise RuntimeError('output_not_ready')
        if self.state == 'playing':
            raise RuntimeError('voice_limit')
        if samples.typecode != 'f' or len(samples) % 2 or len(samples) > self.max_effect_frames * 2:
            raise ValueError('invalid_effect_format_or_size')
        if any(not math.isfinite(x) for x in samples):
            raise ValueError('nonfinite_effect')
        self.effect, self.effect_cursor = array('f', samples), 0
        self.state = 'playing'

    def resume(self):
        if self.closed or self.sink.status != 'ready':
            raise RuntimeError('output_not_ready')
        self.failure_since = None
        self.state = 'idle'

    def trigger_effect(self, samples, gain=1):
        if self.closed or self.state == 'paused' or self.sink.status != 'ready':
            raise RuntimeError('output_not_ready')
        if len(self.effects) >= 8:
            raise RuntimeError('voice_limit')
        if samples.typecode != 'f' or not samples or len(samples) % 2 or len(samples) > 48000 * 2 * 10 or any(not math.isfinite(x) for x in samples):
            raise ValueError('invalid_effect_format_or_size')
        identifier = str(uuid4())
        self.effects.append(dict(id=identifier, samples=samples, cursor=0, gain=gain, stop=None, total=0))
        return identifier

    def start_ambience(self, identifier, stream, gain=1):
        if self.closed or self.state == 'paused' or self.sink.status != 'ready':
            raise RuntimeError('output_not_ready')
        if identifier in self.layers:
            raise RuntimeError('layer_exists')
        if len(self.layers) >= 2:
            raise RuntimeError('layer_limit')
        self.layers[identifier] = dict(stream=stream, gain=gain, stop=None, total=0)
        self.mix_error = None

    def stop_ambience(self, identifier, fade_ms=0):
        layer = self.layers.get(identifier)
        if layer is None:
            raise RuntimeError('layer_not_found')
        if fade_ms:
            layer['stop'] = layer['total'] = fade_ms * 48
        else:
            layer['stream'].close()
            del self.layers[identifier]

    def stop_effects(self, fade_ms=0):
        if fade_ms:
            for effect in self.effects:
                effect['stop'] = effect['total'] = fade_ms * 48
        else:
            self.effects.clear()

    def set_mix(self, values, fade_ms=0):
        if any(not math.isfinite(value) or not 0 <= value <= 1 for value in values.values()):
            raise ValueError('invalid_gain')
        self.mix.update(values)
        self.mix_remaining = fade_ms * 48
        if not self.mix_remaining:
            self.mix_current.update(self.mix)

    def stop_session(self, fade_ms=0):
        if fade_ms:
            self.session_stop_remaining = self.session_stop_total = fade_ms * 48
        else:
            self.stop_music()
            self.stop_effects()
            self.effect = array('f')
            self.effect_cursor = 0
            for identifier in list(self.layers):
                self.stop_ambience(identifier)
            for layer in self.outgoing_layers:
                layer['stream'].close()
            self.outgoing_layers.clear()
            self.session_stop_remaining = None

    def activate_scene(self, music, layers, mix, transition_ms, music_gain=1):
        """Commit prepared sources at the scheduler boundary; never perform IO."""
        if self.closed or self.state == 'paused' or self.sink.status != 'ready':
            raise RuntimeError('output_not_ready')
        self.session_stop_remaining = None
        for layer in self.outgoing_layers:
            layer['stream'].close()
        self.outgoing_layers.clear()
        for layer in self.layers.values():
            if transition_ms:
                layer['stop'] = layer['total'] = transition_ms * 48
                self.outgoing_layers.append(layer)
            else:
                layer['stream'].close()
        self.layers = {}
        if music is not None:
            if transition_ms and not self.music:
                from .silence import Silence
                self.music = Silence(transition_ms * 48)
            self.play_music(music, transition_ms / 1000, music_gain)
        else:
            # Keep an outgoing source while silence fades in.
            from .silence import Silence
            self.play_music(Silence(transition_ms * 48), transition_ms / 1000) if transition_ms and self.music else self.stop_music()
        for identifier, stream, gain in layers:
            self.layers[identifier] = dict(stream=stream, gain=gain, stop=None, total=0,
                start=transition_ms * 48, start_total=transition_ms * 48)
        self.stop_effects(transition_ms)
        self.set_mix(mix, transition_ms)

    def play_music(self, samples, crossfade_seconds=0, gain=1):
        if self.closed or self.sink.status != 'ready':
            raise RuntimeError('output_not_ready')
        streaming = hasattr(samples, 'read') and hasattr(samples, 'exhausted')
        if not streaming and (samples.typecode != 'f' or not samples or len(samples) % 2 or len(samples) > self.max_effect_frames * 2):
            raise ValueError('invalid_music_format_or_size')
        previous = self.music
        previous_gain = self.music_source_gain
        if self.outgoing is not None and hasattr(self.outgoing, 'close'):
            self.outgoing.close()
        self.outgoing = None
        if crossfade_seconds > 0 and previous and hasattr(previous, 'read'):
            self.outgoing = previous
            self.outgoing_gain = previous_gain
            self.fade_samples = max(2, int(crossfade_seconds * 48000) * 2)
            self.fade_cursor = 0
        else:
            self._release_music()
            self.sink.discard()
        self.music, self.music_cursor = samples, 0
        self.music_source_gain = gain
        self.music_error = None
        self.music_paused = False
        self.failure_since = None
        self.state = 'playing'

    def pause_music(self):
        self.music_paused = bool(self.music)
        self.sink.discard()

    def resume_music(self):
        if self.closed or self.sink.status != 'ready':
            raise RuntimeError('output_not_ready')
        if not self.music:
            raise RuntimeError('asset_not_ready')
        self.music_paused = False
        self.failure_since = None
        self.state = 'playing'

    def stop_music(self):
        self._release_music()
        self.music_cursor = 0
        self.music_paused = False
        self.sink.discard()
        self.state = 'idle'

    def _release_music(self):
        if hasattr(self.music, 'close'):
            self.music.close()
        self.music = array('f')
        if self.outgoing is not None and hasattr(self.outgoing, 'close'):
            self.outgoing.close()
        self.outgoing = None

    def render(self):
        output = array('f', [0]) * (self.block_frames * 2)
        if self.music and not self.music_paused and self.state != 'paused':
            if hasattr(self.music, 'read'):
                block = self.music.read(len(output))
                count = len(block)
                output[:count] = block
                exhausted = self.music.exhausted
            else:
                count = min(len(output), len(self.music) - self.music_cursor)
                output[:count] = self.music[self.music_cursor:self.music_cursor + count]
                exhausted = self.music_cursor + count == len(self.music)
            self.music_cursor += count
            # Per-track leveling (measured loudness) on top of the scene/source gain.
            level = self.music_source_gain * getattr(self.music, 'normalization_gain', 1.0)
            for index in range(count):
                output[index] *= level
            if self.outgoing is not None:
                old = self.outgoing.read(count) if count else array('f')
                outgoing_level = self.outgoing_gain * getattr(self.outgoing, 'normalization_gain', 1.0)
                # Linear complementary gains preserve unity headroom, including
                # identical correlated sources. Advance only with incoming PCM.
                for index in range(count):
                    gain = min(1.0, (self.fade_cursor + index // 2 * 2) / self.fade_samples)
                    output[index] = output[index] * gain + (old[index] if index < len(old) else 0) * outgoing_level * (1 - gain)
                self.fade_cursor += count
                if self.fade_cursor >= self.fade_samples or self.outgoing.exhausted:
                    self.outgoing.close()
                    self.outgoing = None
            if exhausted:
                self.music_error = getattr(self.music, 'error', None)
                self._release_music()
                self.state = 'idle'
        elif self.state == 'playing' and self.effect:
            count = min(len(output), len(self.effect) - self.effect_cursor)
            output[:count] = self.effect[self.effect_cursor:self.effect_cursor + count]
            self.effect_cursor += count
            if self.effect_cursor == len(self.effect):
                self.effect = array('f')
                self.state = 'idle'
        # Mix independent buses, then apply a linked stereo peak gain. This
        # block limiter scales both channels equally without hard clipping.
        gains = []
        for frame in range(self.block_frames):
            if self.mix_remaining:
                for key in self.mix:
                    self.mix_current[key] += (self.mix[key] - self.mix_current[key]) / self.mix_remaining
                self.mix_remaining -= 1
            gains.append(dict(self.mix_current))
            for channel in range(2):
                output[frame * 2 + channel] *= self.mix_current['music_gain']
        for identifier, layer in list(self.layers.items()):
            block = layer['stream'].read(len(output))
            self._add_bus(output, block, layer, [gain['ambience_gain'] for gain in gains])
            if layer['stop'] == 0 or layer['stream'].exhausted:
                if getattr(layer['stream'], 'error', None):
                    self.mix_error = layer['stream'].error
                layer['stream'].close()
                del self.layers[identifier]
        for layer in list(self.outgoing_layers):
            block = layer['stream'].read(len(output))
            self._add_bus(output, block, layer, [gain['ambience_gain'] for gain in gains])
            if layer['stop'] == 0 or layer['stream'].exhausted:
                layer['stream'].close()
                self.outgoing_layers.remove(layer)
        for effect in list(self.effects):
            cursor = effect['cursor']
            block = effect['samples'][cursor:cursor + len(output)]
            self._add_bus(output, block, effect, [gain['effects_gain'] for gain in gains])
            effect['cursor'] += len(block)
            if effect['cursor'] == len(effect['samples']) or effect['stop'] == 0:
                self.effects.remove(effect)
        for frame in range(self.block_frames):
            gain = gains[frame]['master_gain']
            if self.session_stop_remaining is not None:
                gain *= self.session_stop_remaining / self.session_stop_total
                self.session_stop_remaining = max(0, self.session_stop_remaining - 1)
            output[frame * 2] *= gain
            output[frame * 2 + 1] *= gain
        self.mix_peak = max((abs(value) for value in output), default=0.)
        if self.mix_peak > 1:
            for index in range(len(output)):
                output[index] /= self.mix_peak
        if self.session_stop_remaining == 0:
            self.stop_session()
        return output

    @staticmethod
    def _add_bus(output, block, voice, bus_gain):
        for frame in range(len(output) // 2):
            gain = voice['gain'] * bus_gain[frame]
            if voice.get('start', 0):
                gain *= 1 - voice['start'] / voice['start_total']
                voice['start'] = max(0, voice['start'] - 1)
            if voice['stop'] is not None:
                gain *= voice['stop'] / voice['total']
                voice['stop'] = max(0, voice['stop'] - 1)
            if frame * 2 + 1 < len(block):
                output[frame * 2] += block[frame * 2] * gain
                output[frame * 2 + 1] += block[frame * 2 + 1] * gain

    def tick(self):
        if self.closed:
            return False
        now = self.clock()
        # A recovered service call cannot erase an already-expired outage.
        if self.state != 'paused' and self.failure_since is not None and now - self.failure_since >= self.grace_seconds:
            self.state = 'paused'
            self._release_music()
            self.stop_effects()
            for identifier in list(self.layers):
                self.stop_ambience(identifier)
            for layer in self.outgoing_layers:
                layer['stream'].close()
            self.outgoing_layers.clear()
            self.effect = array('f')
            self.effect_cursor = 0
            self.sink.discard()
        self.sink.service()
        if self.sink.status != 'ready':
            if self.failure_since is None:
                self.failure_since = now
            if self.state != 'paused' and now - self.failure_since >= self.grace_seconds:
                self.state = 'paused'
                self._release_music()
                self.stop_effects()
                for identifier in list(self.layers):
                    self.stop_ambience(identifier)
                for layer in self.outgoing_layers:
                    layer['stream'].close()
                self.outgoing_layers.clear()
                self.effect = array('f')
                self.effect_cursor = 0
                self.sink.discard()
        elif self.state != 'paused':
            self.failure_since = None
        if self.next_deadline is not None and now < self.next_deadline:
            return False
        # Preserve the sample clock through ordinary wake-up jitter. Rebasing
        # every block on `now` accumulates that jitter and underfeeds the FIFO.
        # After a full missed block, rebase instead of bursting stale audio.
        period = self.block_frames / FORMAT.sample_rate
        following_deadline = self.next_deadline + period if self.next_deadline is not None else now + period
        self.next_deadline = following_deadline if following_deadline > now else now + period
        if self.state == 'paused':
            samples = array('f', [0]) * (self.block_frames * 2)
        else:
            samples = self.render()
            self.sample_position += self.block_frames
        self.sink.submit(self.output_position, samples)
        self.output_position += self.block_frames
        return True

    def close(self):
        if not self.closed:
            self.stop_session()
            self.closed = True
            self._release_music()
            self.effect = array('f')
            self.sink.close()


def test_signal(frames=4800, frequency=440, amplitude=0.2):
    """Generate a bounded stereo tone with a 5 ms edge envelope."""
    if type(frames) is not int or not 1 <= frames <= 48000:
        raise ValueError('frames must be 1 through 48000')
    if not math.isfinite(frequency) or not 0 < frequency < 24000:
        raise ValueError('invalid_frequency')
    if not math.isfinite(amplitude) or not 0 <= amplitude <= 1:
        raise ValueError('invalid_amplitude')
    samples = array('f')
    for index in range(frames):
        envelope = min(1, index / 240, (frames - 1 - index) / 240)
        value = amplitude * envelope * math.sin(2 * math.pi * frequency * index / 48000)
        samples.extend((value, value))
    return samples
