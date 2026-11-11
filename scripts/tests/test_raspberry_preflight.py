"""Verify safety boundaries without requiring target hardware."""

import importlib.util
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location('preflight', Path(__file__).parents[1] / 'raspberry-preflight.py')
preflight = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(preflight)


class PreflightTests(unittest.TestCase):
    def test_non_linux_never_runs_target_probes(self):
        with patch.object(preflight.platform, 'system', return_value='Darwin'), patch.object(preflight, 'probe') as probe:
            report = preflight.collect('/')
        probe.assert_not_called()
        self.assertEqual(report['status'], 'unsupported_host')
        self.assertEqual(report['verification']['raspberry_target'], 'unverified')

    def test_missing_command_is_explicit(self):
        with patch.object(preflight.shutil, 'which', return_value=None), patch.object(preflight.subprocess, 'run') as run:
            result = preflight.probe(['snapserver', '--version'])
        run.assert_not_called()
        self.assertEqual(result['status'], 'unavailable')

    def test_timeout_does_not_abort_report(self):
        with patch.object(preflight.shutil, 'which', return_value='/usr/bin/example'), patch.object(
            preflight.subprocess, 'run', side_effect=subprocess.TimeoutExpired(['example'], 10)
        ):
            result = preflight.probe(['example'])
        self.assertEqual(result['status'], 'unavailable')

    def test_linux_does_not_claim_target_or_audio_success(self):
        with patch.object(preflight.platform, 'system', return_value='Linux'), patch.object(
            preflight, 'probe', return_value={'status': 'unavailable'}
        ), patch.object(preflight, 'read_text', return_value='fixture'):
            report = preflight.collect('/')
        self.assertEqual(report['status'], 'inspection_only')
        self.assertEqual(report['verification']['physical_audio'], 'not tested')
        self.assertEqual(report['verification']['raspberry_target'], 'unverified')


if __name__ == '__main__':
    unittest.main()
