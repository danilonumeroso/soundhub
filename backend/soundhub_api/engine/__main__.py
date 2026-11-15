"""Run with python -m soundhub_api.engine --socket PATH --schema PATH."""
import argparse
import asyncio
import json
import logging
import signal
from pathlib import Path

from .core import Engine, Limits
from .protocol import Protocol
from .server import Server


async def run(args):
    limits = Limits(args.message_bytes, args.commands, args.events, args.recent_ids, args.retention_seconds)
    protocol = Protocol(json.loads(Path(args.schema).read_text()), limits.message_bytes)
    library = pipeline = None
    if args.runtime_directory:
        from ..media import MediaLibrary
        from .audio import AudioPipeline
        from ..integrations.snapcast.pcm import FIFOSink
        from ..config import get_settings
        library = MediaLibrary(args.data_dir, args.media_root, get_settings().loudness_target_lufs)
        library.initialize()
        pipeline = AudioPipeline(FIFOSink(args.runtime_directory))
    server = Server(Engine(limits, pipeline=pipeline), protocol, library)
    stopped = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, stopped.set)
    try:
        await server.start(args.socket)
        await stopped.wait()
    finally:
        await server.close()
        if library:
            library.close()


def main():
    from ..config import get_settings
    # Journald adds timestamps; keep the line format short.
    logging.basicConfig(level=get_settings().log_level.upper(), format='%(levelname)s %(name)s: %(message)s')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--socket', required=True)
    parser.add_argument('--schema', required=True)
    parser.add_argument('--data-dir', default='data')
    from ..config import get_settings
    parser.add_argument('--media-root', default=str(get_settings().media_root))
    parser.add_argument('--runtime-directory', help='Enable the Snapcast PCM adapter in this owned private directory')
    for name, default in [('message-bytes', 65536), ('commands', 32), ('events', 128), ('recent-ids', 1024)]:
        parser.add_argument('--' + name, type=int, default=default)
    parser.add_argument('--retention-seconds', type=float, default=300)
    asyncio.run(run(parser.parse_args()))


if __name__ == '__main__':
    main()
