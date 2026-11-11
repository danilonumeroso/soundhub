#!/usr/bin/env python3
"""Run the already installed Raspberry demo from one Mac terminal."""
import argparse
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time


class DemoError(RuntimeError):
    pass


def free_ports(ports):
    for port in ports:
        with socket.socket() as probe:
            try:
                probe.bind(('0.0.0.0', port))
            except OSError as exc:
                raise DemoError(f'TCP {port} occupied. Stop old SoundHub sessions with Ctrl-C or inspect the owner. No existing process was stopped.') from exc


def stop_owned(processes):
    # Only new sessions launched by this invocation; never read stale PID files.
    for process in reversed(processes):
        if process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
    deadline = time.monotonic() + 5
    for process in reversed(processes):
        try:
            process.wait(timeout=max(.01, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()


def launch(args, processes, **kwargs):
    process = subprocess.Popen(args, start_new_session=True, **kwargs)
    processes.append(process)
    return process


def listening(port):
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=.2):
            return True
    except OSError:
        return False


def wait_ready(check, processes, label, disconnected=None):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if disconnected is not None and disconnected.is_set():
            raise DemoError('SSH input closed during startup; stopping the demo.')
        if any(p.poll() is not None for p in processes):
            raise DemoError(f'A demo process exited before {label}; inspect the printed logs.')
        if check():
            return
        time.sleep(.1)
    raise DemoError(f'Timed out waiting for {label}; inspect the printed logs.')


def remote(ui_port, media_root=None):
    root = Path.cwd()
    python = root / '.venv-pi/bin/python'
    if not python.is_file() or not (root / 'contracts/v1/schema.json').is_file():
        raise DemoError('Pi checkout or .venv-pi missing. Complete installation first.')
    for name in ('snapserver', 'ffmpeg', 'ffprobe'):
        if not shutil.which(name):
            raise DemoError(f'{name} missing on Pi. Complete installation first.')
    subprocess.run([str(python), '-c', 'from soundhub_api.config import Settings; assert {"frontend_origin", "media_root"} <= Settings.model_fields.keys(), "Sync updated backend first"'], check=True)
    free_ports((8000, 1704, 1780))
    logs = root / 'data/demo-logs'
    logs.mkdir(parents=True, exist_ok=True)
    logdir = Path(tempfile.mkdtemp(prefix=time.strftime('%Y%m%d-%H%M%S-'), dir=logs))
    runtime = Path(tempfile.mkdtemp(prefix='soundhub-demo-'))
    processes, handles = [], []
    disconnected = threading.Event()
    def watch_stdin():
        while os.read(sys.stdin.fileno(), 1024):
            pass
        disconnected.set()
    threading.Thread(target=watch_stdin, daemon=True).start()
    def start(name, args, env):
        handle = open(logdir / f'{name}.log', 'ab', buffering=0)
        handles.append(handle)
        return launch(args, processes, stdout=handle, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env)
    print(f'Pi logs: {logdir}\nTemporary runtime: {runtime}', flush=True)
    try:
        env = dict(os.environ, PYTHONPATH=str(root / 'backend'))
        if media_root is not None:
            env['SOUNDHUB_MEDIA_ROOT'] = media_root
        media_args = ['--media-root', media_root] if media_root is not None else []
        start('engine', [str(python), '-m', 'soundhub_api.engine', '--socket', str(runtime / 'engine.sock'), '--schema', 'contracts/v1/schema.json', '--data-dir', str(root / 'data'), '--runtime-directory', str(runtime)] + media_args, env)
        wait_ready(lambda: (runtime / 'audio.pcm').is_fifo() and (runtime / 'engine.sock').is_socket(), processes, 'engine FIFO/socket', disconnected)
        config = runtime / 'snapserver.conf'
        config.write_text(f'[http]\nenabled = true\nbind_to_address = 127.0.0.1\nport = 1780\n[tcp-control]\nenabled = false\n[stream]\nsource = pipe://{runtime}/audio.pcm?name=SoundHub&mode=read&sampleformat=48000:16:2\n')
        start('snapserver', ['snapserver', '--config', str(config)], env)
        wait_ready(lambda: listening(1780) and listening(1704), processes, 'Snapserver listeners', disconnected)
        env.update(SOUNDHUB_ENVIRONMENT='production', SOUNDHUB_HOST='127.0.0.1', SOUNDHUB_PORT='8000', SOUNDHUB_FRONTEND_ORIGIN=f'http://127.0.0.1:{ui_port}', SOUNDHUB_ENGINE_SOCKET_PATH=str(runtime / 'engine.sock'), SOUNDHUB_DATA_DIR=str(root / 'data'), SOUNDHUB_SNAPCAST_JSONRPC_URL='http://127.0.0.1:1780/jsonrpc')
        start('api', [str(python), '-m', 'soundhub_api'], env)
        wait_ready(lambda: listening(8000), processes, 'Pi API', disconnected)
        print('Pi playback stack ready.', flush=True)
        while not disconnected.wait(.3):
            if any(p.poll() is not None for p in processes):
                raise DemoError('A Pi demo process exited; inspect the printed logs.')
    finally:
        stop_owned(processes)
        for handle in handles:
            handle.close()
        shutil.rmtree(runtime)
        print(f'Pi demo stopped. Data/logs preserved: {logdir}', flush=True)


def local(ui_port, media_root=None):
    target = os.environ.get('SOUNDHUB_DEMO_TARGET', 'pi@raspberrypi.local')
    directory = os.environ.get('SOUNDHUB_DEMO_DIRECTORY', 'soundhub')
    if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*@[A-Za-z0-9_][A-Za-z0-9_.-]*', target):
        raise DemoError('SOUNDHUB_DEMO_TARGET must be user@hostname or user@IPv4.')
    if not re.fullmatch(r'[A-Za-z0-9_./-]+', directory) or '..' in directory.split('/') or directory.startswith('-'):
        raise DemoError('Remote directory must be a simple absolute path or home-relative path, without spaces or ..')
    root = Path(__file__).resolve().parent.parent
    if not (root / 'frontend/node_modules/.bin/vite').exists():
        raise DemoError('Run npm ci in frontend first.')
    free_ports((8000, ui_port))
    processes = []
    # Keep the Unix socket path short enough for macOS as well as Linux.
    control = tempfile.TemporaryDirectory(prefix='soundhub-ssh-', dir='/tmp')
    connection = ['ssh', '-o', f'ControlPath={control.name}/connection']
    command = f'cd {shlex.quote(directory)} && exec python3 scripts/run-raspberry-demo.py --remote --ui-port {ui_port}'
    if media_root is not None:
        command += ' --media-root ' + shlex.quote(media_root)
    try:
        # Authenticate on the original terminal before detaching the supervised
        # session. Its stdin must remain a pipe so EOF can stop the Pi stack.
        print(f'Connecting to {target} (SSH may request your password or key passphrase)...', flush=True)
        subprocess.run(connection + ['-M', '-N', '-f', '-o', 'ControlPersist=no', '-o', 'ServerAliveInterval=10', '-o', 'ServerAliveCountMax=3', target], check=True)
        launch(connection + ['-T', '-o', 'ControlMaster=no', '-o', 'BatchMode=yes', '-o', 'ExitOnForwardFailure=yes', '-L', '127.0.0.1:8000:127.0.0.1:8000', target, command], processes, stdin=subprocess.PIPE)
        launch(['npm', 'run', 'dev', '--', '--host', '127.0.0.1', '--port', str(ui_port), '--strictPort'], processes, cwd=root / 'frontend')
        print(f'Open http://127.0.0.1:{ui_port} after Pi playback stack ready. Ctrl-C stops this demo.', flush=True)
        while all(p.poll() is None for p in processes):
            time.sleep(.3)
        raise DemoError('A demo process exited; see output above.')
    finally:
        # Closing stdin sends EOF so the Pi reaps its children before SSH exits.
        if processes and processes[0].stdin:
            processes[0].stdin.close()
            try:
                processes[0].wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        stop_owned(processes)
        try:
            subprocess.run(connection + ['-O', 'exit', target], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass
        finally:
            control.cleanup()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--remote', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--ui-port', type=int, default=os.environ.get('SOUNDHUB_DEMO_UI_PORT', '5174'))
    parser.add_argument('--media-root', help='Existing music folder on the Pi (default: Pi configuration or ~/Music/SoundHub)')
    args = parser.parse_args()
    if not 1024 <= args.ui_port <= 65535 or args.ui_port == 8000:
        parser.error('UI port must be 1024–65535 and different from 8000')
    def interrupted(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupted)
    if hasattr(signal, 'SIGHUP'):
        signal.signal(signal.SIGHUP, interrupted)
    try:
        (remote if args.remote else local)(args.ui_port, args.media_root)
    except KeyboardInterrupt:
        return 0
    except (DemoError, OSError, subprocess.CalledProcessError) as exc:
        print(f'Demo stopped: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
