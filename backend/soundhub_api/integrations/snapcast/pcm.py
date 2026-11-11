"""Bounded nonblocking s16le FIFO; service runs outside the render operation."""
from collections import deque
import errno
import math
import os
from pathlib import Path
import stat
import struct

from ...engine.audio import FORMAT


def encode_s16le(samples):
    if samples.typecode != 'f' or len(samples) % 2 or any(not math.isfinite(x) for x in samples):
        raise ValueError('invalid_pcm')
    # Saturation protects conversion; it is not an audio limiter.
    return struct.pack('<' + 'h' * len(samples), *(max(-32768, min(32767, round(x * 32768))) for x in samples))


class FIFOSink:
    def __init__(self, runtime_directory, queue_blocks=4, block_frames=480):
        if type(queue_blocks) is not int or queue_blocks <= 0:
            raise ValueError('queue_blocks must be positive')
        if type(block_frames) is not int or not 480 <= block_frames <= 960:
            raise ValueError('block_frames must be 480 through 960')
        self.directory = Path(runtime_directory)
        self.path = self.directory / 'audio.pcm'
        self.queue_blocks, self.block_frames = queue_blocks, block_frames
        self.queue = deque()
        self.offset = 0
        self.fd = None
        self.status = 'unavailable'
        self.created = self.closed = False
        self.dropped_blocks = 0
        self.last_position = None

    @property
    def queued_bytes(self):
        return sum(len(chunk) for chunk in self.queue) - self.offset

    def start(self, format, block_frames=None):
        if format != FORMAT or (block_frames is not None and block_frames != self.block_frames):
            raise ValueError('unsupported_pcm_format')
        self.directory.mkdir(mode=0o700, parents=False, exist_ok=True)
        info = self.directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise PermissionError('runtime_directory_must_be_owned_private_directory')
        os.mkfifo(self.path, 0o600)
        self.created = True
        self.identity = self.path.lstat().st_ino
        self.service()

    def submit(self, position, samples):
        if self.closed or self.status != 'ready':
            self.dropped_blocks += 1
            return 'dropped'
        if type(position) is not int or position < 0 or len(samples) != self.block_frames * 2:
            raise ValueError('invalid_pcm_block')
        if self.last_position is not None and position < self.last_position + self.block_frames:
            raise ValueError('nonmonotonic_pcm_position')
        if len(self.queue) >= self.queue_blocks:
            self.status = 'degraded'
            self.dropped_blocks += 1
            return 'backpressure'
        self.queue.append(encode_s16le(samples))
        self.last_position = position
        return 'accepted'

    def discard(self):
        self.dropped_blocks += len(self.queue)
        self.queue.clear()
        self.offset = 0

    def service(self):
        if self.closed:
            return
        if self.fd is None:
            try:
                descriptor = os.open(self.path, os.O_WRONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
                info = os.fstat(descriptor)
                if not stat.S_ISFIFO(info.st_mode) or info.st_ino != self.identity or info.st_uid != os.getuid():
                    os.close(descriptor)
                    self.status = 'unavailable'
                    return
                self.fd = descriptor
            except OSError as error:
                if error.errno not in (errno.ENXIO, errno.ENOENT):
                    raise
                self.status = 'unavailable'
                return
            self.discard()
        self.status = 'ready'
        for _ in range(self.queue_blocks):
            if not self.queue:
                break
            try:
                written = os.write(self.fd, memoryview(self.queue[0])[self.offset:])
            except BlockingIOError:
                self.status = 'degraded'
                return
            except BrokenPipeError:
                os.close(self.fd)
                self.fd = None
                self.status = 'unavailable'
                self.discard()
                return
            if written <= 0:
                self.status = 'degraded'
                return
            self.offset += written
            if self.offset == len(self.queue[0]):
                self.queue.popleft()
                self.offset = 0

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.discard()
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
        self.status = 'unavailable'
        if self.created:
            try:
                info = self.path.lstat()
                if stat.S_ISFIFO(info.st_mode) and info.st_ino == self.identity:
                    self.path.unlink()
            except FileNotFoundError:
                pass
