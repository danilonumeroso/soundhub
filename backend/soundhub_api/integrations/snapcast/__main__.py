"""Explicit local PCM test probe; does not start or configure Snapserver."""
import argparse
import signal
import time

from ...engine.audio import AudioPipeline, test_signal
from .pcm import FIFOSink


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime-directory', required=True)
    parser.add_argument('--seconds', type=float, default=10)
    parser.add_argument('--tone', action='store_true', help='emit one 100 ms tone on initial reader connection')
    args = parser.parse_args()
    if not 0 < args.seconds <= 3600:
        parser.error('seconds must be positive and at most 3600')
    sink = FIFOSink(args.runtime_directory)
    pipeline = AudioPipeline(sink)
    print(f'fifo={sink.path}', flush=True)
    stopped = False
    def stop(*_):
        nonlocal stopped
        stopped = True
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, stop)
    end = time.monotonic() + args.seconds
    triggered = False
    try:
        while not stopped and time.monotonic() < end:
            pipeline.tick()
            if args.tone and not triggered and pipeline.state != 'paused' and sink.status == 'ready':
                pipeline.trigger(test_signal())
                triggered = True
            time.sleep(0.001)
    finally:
        pipeline.close()
    print(f'output_frames={pipeline.output_position} session_frames={pipeline.sample_position} state={pipeline.state} dropped_blocks={sink.dropped_blocks}')


if __name__ == '__main__':
    main()
