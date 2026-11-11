import importlib.util
from pathlib import Path
import socket
import subprocess
import sys
import threading
import unittest
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location('demo', Path(__file__).parents[1] / 'run-raspberry-demo.py')
demo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(demo)


class DemoTests(unittest.TestCase):
    def test_media_root_forwarded_as_one_remote_argument(self):
        commands = []
        def launched(args, processes, **kwargs):
            child = Mock()
            child.poll.return_value = None
            processes.append(child)
            commands.append(args)
            return child
        media_root = "/srv/music collection/it's $(not-a-command)"
        with patch.object(demo.Path, 'exists', return_value=True), patch.object(demo, 'free_ports'), patch.object(demo.subprocess, 'run'), patch.object(demo, 'launch', side_effect=launched), patch.object(demo, 'stop_owned'), patch.object(demo.time, 'sleep', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                demo.local(5174, media_root)
        arguments = demo.shlex.split(commands[0][-1].split(' && exec ', 1)[1])
        self.assertEqual(arguments[-2:], ['--media-root', media_root])

    def test_disconnect_cancels_startup(self):
        disconnected = threading.Event()
        disconnected.set()
        with self.assertRaisesRegex(demo.DemoError, 'SSH input closed'):
            demo.wait_ready(lambda: False, [], 'engine', disconnected)

    def test_occupied_port_is_left_alone(self):
        # The sandbox forbids listening sockets; inject the same bind failure.
        with patch.object(demo.socket, 'socket') as constructor:
            constructor.return_value.__enter__.return_value.bind.side_effect = OSError('occupied')
            with self.assertRaises(demo.DemoError):
                demo.free_ports([8000])
            constructor.return_value.__enter__.return_value.bind.assert_called_once_with(('0.0.0.0', 8000))

    def test_shutdown_only_owned_group(self):
        unrelated = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
        owned = []
        try:
            child = demo.launch([sys.executable, '-c', 'import time; time.sleep(30)'], owned)
            demo.stop_owned(owned)
            self.assertIsNotNone(child.poll())
            self.assertIsNone(unrelated.poll())
        finally:
            unrelated.terminate()
            unrelated.wait()

    def test_unsafe_target_rejected_before_launch(self):
        with patch.dict('os.environ', {'SOUNDHUB_DEMO_TARGET': 'pi@host; touch /tmp/nope'}):
            with self.assertRaises(demo.DemoError):
                demo.local(5174)

    def test_unsafe_directory_rejected_before_launch(self):
        with patch.dict('os.environ', {'SOUNDHUB_DEMO_DIRECTORY': '$(whoami)'}):
            with self.assertRaises(demo.DemoError):
                demo.local(5174)

    def test_terminal_authentication_precedes_detached_session_and_cleanup(self):
        children = []
        def launched(args, processes, **kwargs):
            child = Mock()
            child.poll.return_value = None
            processes.append(child)
            children.append((args, kwargs, child))
            return child

        with patch.object(demo.Path, 'exists', return_value=True), \
                patch.object(demo, 'free_ports'), \
                patch.object(demo.subprocess, 'run') as run, \
                patch.object(demo, 'launch', side_effect=launched), \
                patch.object(demo, 'stop_owned') as stop, \
                patch.object(demo.time, 'sleep', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                demo.local(5174)
        authentication = run.call_args_list[0]
        self.assertIn('-M', authentication.args[0])
        self.assertIn('-f', authentication.args[0])
        # run inherits stdin and the terminal; only the later launch detaches.
        self.assertEqual(authentication.kwargs, {'check': True})
        session, options, child = children[0]
        self.assertIn('BatchMode=yes', session)
        self.assertIn(authentication.args[0][2], session)
        self.assertEqual(options['stdin'], subprocess.PIPE)
        child.stdin.close.assert_called_once()
        child.wait.assert_called_once_with(timeout=10)
        stop.assert_called_once()
        self.assertEqual(run.call_args_list[-1].args[0][-3:-1], ['-O', 'exit'])
        socket_path = authentication.args[0][2].split('=', 1)[1]
        self.assertFalse(Path(socket_path).parent.exists())

    def test_authentication_failure_starts_no_demo_and_cleans_connection(self):
        failure = subprocess.CalledProcessError(255, 'ssh')
        with patch.object(demo.Path, 'exists', return_value=True), \
                patch.object(demo, 'free_ports'), \
                patch.object(demo.subprocess, 'run', side_effect=[failure, Mock()]) as run, \
                patch.object(demo, 'launch') as launch:
            with self.assertRaises(subprocess.CalledProcessError):
                demo.local(5174)
        launch.assert_not_called()
        self.assertEqual(run.call_args_list[-1].args[0][-3:-1], ['-O', 'exit'])
