"""Bounded asynchronous decoding; render only consumes already prepared PCM."""
from array import array
import math
import os
import queue
import select
import subprocess
import sys
import threading

_DECODER_SLOTS = threading.BoundedSemaphore(3)  # Active fade pair plus scene staging.
_AMBIENCE_SLOTS = threading.BoundedSemaphore(4)  # Two active plus two scene staging.
_WORKERS = set()
_WORKERS_LOCK = threading.Lock()


def close_decoders():
    """Shutdown outside the render loop and wait for bounded worker cleanup."""
    with _WORKERS_LOCK:
        workers = list(_WORKERS)
    for worker in workers:
        worker.close()
    for worker in workers:
        worker.thread.join(3)


class MusicStream:
    block_frames = 480
    queue_blocks = 100  # One second of stereo float32, independent of duration.

    def __init__(self, path, raw=False, descriptor=None, position_seconds=0, loop=False, duration_seconds=None):
        self.slots = _AMBIENCE_SLOTS if loop else _DECODER_SLOTS
        self.loop = loop
        self.loop_frames = max(1, round(duration_seconds * 48000)) if duration_seconds else None
        if not self.slots.acquire(blocking=False):
            if descriptor is not None:
                os.close(descriptor)
            raise RuntimeError('decoder_capacity')
        self.descriptor = descriptor
        self.position_seconds = position_seconds
        self.source_signature = None if descriptor is None else os.fstat(descriptor)
        self.blocks = queue.Queue(self.queue_blocks)
        self.cancelled = threading.Event()
        self.ready = threading.Event()
        self.done = False
        self.error = None
        self.process = None
        self.pending = array('f')
        self.thread = threading.Thread(target=self._decode, args=(path, raw), daemon=True)
        with _WORKERS_LOCK:
            _WORKERS.add(self)
        try:
            self.thread.start()
        except BaseException:
            if descriptor is not None:
                os.close(descriptor)
            with _WORKERS_LOCK:
                _WORKERS.discard(self)
            self.slots.release()
            raise

    def _decode(self, path, raw):
        process = None
        try:
            args = ['ffmpeg', '-v', 'error', '-nostdin', '-protocol_whitelist', 'file,pipe']
            if self.loop:
                args += ['-stream_loop', '-1']
            if raw:
                args += ['-f', 'f32le', '-ar', '48000', '-ac', '2']
            else:
                args += ['-format_whitelist', 'wav,mp3,flac,ogg,mov,matroska,aac,asf,aiff']
            args += ['-ss', str(self.position_seconds), '-i', str(path), '-map', '0:a:0', '-vn', '-ac', '2', '-ar', '48000', '-f', 'f32le', 'pipe:1']
            if self.loop and self.loop_frames:
                # Five millisecond edge ramps avoid an abrupt waveform jump.
                phase = f'mod(n,{self.loop_frames})'
                envelope = f'min(1,min({phase}/240,({self.loop_frames}-1-{phase})/240))'
                args[-1:-1] = ['-af', f"aresample=48000,aformat=channel_layouts=stereo,aeval='val(0)*{envelope}|val(1)*{envelope}'"]
            process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                       pass_fds=() if self.descriptor is None else (self.descriptor,))
            self.process = process
            if self.cancelled.is_set():
                return
            pending = bytearray()
            eof = False
            while not self.cancelled.is_set():
                if self.descriptor is not None:
                    current = os.fstat(self.descriptor)
                    if (current.st_size, current.st_mtime_ns) != (self.source_signature.st_size, self.source_signature.st_mtime_ns):
                        raise ValueError('asset_changed')
                if not select.select([process.stdout], [], [], .05)[0]:
                    continue
                part = os.read(process.stdout.fileno(), self.block_frames * 8 - len(pending))
                eof = not part
                pending.extend(part)
                if not eof and len(pending) < self.block_frames * 8:
                    continue
                if not pending:
                    break
                samples = array('f')
                samples.frombytes(pending)
                pending.clear()
                if sys.byteorder != 'little':
                    samples.byteswap()
                if len(samples) % 2 or any(not math.isfinite(x) for x in samples):
                    raise ValueError('invalid_pcm')
                while not self.cancelled.is_set():
                    try:
                        self.blocks.put(samples, timeout=.05)
                        self.ready.set()
                        break
                    except queue.Full:
                        pass
                if eof:
                    break
            if not self.cancelled.is_set() and process.wait(timeout=1) != 0:
                raise ValueError('decoder_failed')
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            self.error = str(error)
        finally:
            if self.descriptor is not None:
                os.close(self.descriptor)
                self.descriptor = None
            if process is not None:
                if process.poll() is None:
                    try:
                        process.terminate()
                    except ProcessLookupError:
                        pass
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    try:
                        process.kill()
                    except ProcessLookupError:
                        pass
                    process.wait()
                process.stdout.close()
            self.done = True
            self.ready.set()
            with _WORKERS_LOCK:
                _WORKERS.discard(self)
            self.slots.release()

    def prepare(self, timeout=10):
        if not self.ready.wait(timeout) or (self.blocks.empty() and self.done):
            self.close()
            raise RuntimeError('asset_not_ready')
        return self

    def read(self, samples):
        """Never wait: underruns emit silence without advancing source position."""
        output = array('f')
        while len(output) < samples:
            if not self.pending:
                try:
                    self.pending = self.blocks.get_nowait()
                except queue.Empty:
                    break
            count = min(samples - len(output), len(self.pending))
            output.extend(self.pending[:count])
            del self.pending[:count]
        return output

    @property
    def exhausted(self):
        return self.done and self.blocks.empty() and not self.pending

    def close(self):
        # Signal only: subprocess IO and reaping belong to the worker.
        self.cancelled.set()
        process = self.process
        if process is not None and process.poll() is None:
            try:
                process.terminate()
            except ProcessLookupError:
                pass
