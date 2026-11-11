#!/usr/bin/env python3
"""Collect read-only target evidence without installing or changing services."""

import argparse
import datetime
import json
import platform
import shutil
import subprocess
from pathlib import Path


def read_text(path):
    try:
        return Path(path).read_text().replace('\x00', '').strip()
    except (OSError, UnicodeError) as error:
        return {'status': 'unavailable', 'reason': str(error)}


def probe(arguments):
    if shutil.which(arguments[0]) is None:
        return {'status': 'unavailable', 'reason': 'command not found', 'command': arguments}
    try:
        result = subprocess.run(arguments, capture_output=True, text=True, timeout=10, check=False)
        return {'status': 'observed' if result.returncode == 0 else 'failed',
                'command': arguments, 'exit_code': result.returncode,
                'stdout': result.stdout.strip(), 'stderr': result.stderr.strip()}
    except (OSError, subprocess.TimeoutExpired) as error:
        return {'status': 'unavailable', 'command': arguments, 'reason': str(error)}


def collect(storage_path):
    report = {
        'schema_version': 1,
        'observed_at_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'host': {'system': platform.system(), 'release': platform.release(),
                 'architecture': platform.machine()},
        'verification': {'raspberry_target': 'unverified', 'receiver_available': 'unknown',
                         'speaker_available': 'unknown', 'physical_audio': 'not tested',
                         'installation': 'not performed'},
    }
    if platform.system() != 'Linux':
        report['status'] = 'unsupported_host'
        report['reason'] = 'Run on the deployment Raspberry Pi; this host is not Linux.'
        return report
    report['status'] = 'inspection_only'
    report['model'] = read_text('/proc/device-tree/model')
    report['os_release'] = read_text('/etc/os-release')
    report['memory'] = read_text('/proc/meminfo')
    try:
        usage = shutil.disk_usage(storage_path)
        report['storage'] = {'path': str(Path(storage_path).resolve()), 'total_bytes': usage.total,
                             'used_bytes': usage.used, 'free_bytes': usage.free}
    except OSError as error:
        report['storage'] = {'status': 'unavailable', 'reason': str(error)}
    report['probes'] = {
        'network_addresses': probe(['ip', '-brief', 'address', 'show']),
        'network_routes': probe(['ip', 'route', 'show']),
        'listening_sockets': probe(['ss', '-lntu']),
        'services': probe(['systemctl', '--no-pager', '--plain', 'list-units', '--all', '--type=service']),
        'local_service_accounts': local_service_accounts(),
        # Snapserver is the initial provider candidate, not a core requirement.
        'installed_packages': probe(['dpkg-query', '-W', '-f=${Package}\t${Version}\t${Architecture}\n',
                                     'snapserver', 'ffmpeg', 'python3', 'python3-venv']),
        'package_candidates': probe(['apt-cache', 'policy', 'snapserver', 'ffmpeg', 'python3', 'python3-venv']),
        'python': probe(['python3', '--version']),
        'ffmpeg': probe(['ffmpeg', '-version']),
        'ffprobe': probe(['ffprobe', '-version']),
        'snapserver': probe(['snapserver', '--version']),
        'systemd': probe(['systemctl', '--version']),
        'temperature': read_text('/sys/class/thermal/thermal_zone0/temp'),
    }
    return report


def local_service_accounts():
    """Read local accounts without invoking remote NSS directory lookups."""
    contents = read_text('/etc/passwd')
    if not isinstance(contents, str):
        return contents
    return {'status': 'observed', 'accounts': [line for line in contents.splitlines()
            if line.split(':', 1)[0] in {'soundhub', 'snapserver'}],
            'scope': 'local passwd file only; directory accounts are not inspected'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--storage-path', default='/', help='Existing target filesystem path to inspect')
    arguments = parser.parse_args()
    report = collect(arguments.storage_path)
    print(json.dumps(report, indent=2))
    return 2 if report['status'] == 'unsupported_host' else 0


if __name__ == '__main__':
    raise SystemExit(main())
