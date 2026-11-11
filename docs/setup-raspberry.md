# Raspberry Pi preflight and deployment gate

SH-002: https://github.com/danilonumeroso/soundhub/issues/3

Status: software inspection tooling available; target verification blocked because Raspberry access has not been provided. Android phones are available for initial tests, but their models, OS versions, client installation/access and working audio output remain unverified. No target installation or physical audio test has occurred.

## Collect evidence

Run `python3 scripts/raspberry-preflight.py --storage-path /` **on the deployment Raspberry**, without sudo. Redirect stdout to a private report if desired: `python3 scripts/raspberry-preflight.py > preflight.json`. Redirection is an explicit operator file write; the script itself only reads system information and prints JSON. It makes no network requests, changes no configuration, and installs or starts nothing. It uses Python's standard library and bounds each external command to ten seconds.

Inspect a future media filesystem using its existing mount path instead of `/`. Run the script again for each filesystem of interest. Reports include local addresses, service names, and account paths; review them before sharing. Do not commit raw reports with private host information.

Exit 0 means inspection finished, **not** that hardware is compatible. Exit 2 means a non-Linux host: no Linux probes ran. Missing tools and denied queries are recorded as unavailable; unsuccessful commands include their exit code. A Linux host is never automatically declared a Raspberry target. Confirm the model and target identity manually. Package candidates come from the current local apt cache; they do not prove repository freshness, installability, or successful ARM execution. Snapserver probes inspect the initial provider candidate; absence is reported as evidence, not a core application requirement or automatic failure.

## Evidence worksheet

Copy this table into a dated private target report and attach sanitized evidence to SH-002. Replace unknown values only with observations.

| Item | Current evidence / required observation |
| --- | --- |
| Target identity and Pi model | Unknown; record operator-confirmed hostname and `/proc/device-tree/model` |
| OS, kernel, architecture | Unknown; attach report and confirm supported architecture |
| RAM and available memory | Unknown; record MemTotal and MemAvailable in KiB |
| Storage | Unknown; record mount, free bytes, media location and expected library size |
| Network | Unknown; record intended LAN interface, stable address plan and port conflicts |
| Existing services/accounts | Unknown; inspect conflicts before adding units or users |
| Python, FFmpeg/ffprobe, systemd | Unknown; record actual versions and compatibility checks |
| Snapserver installed/candidate | Unknown; record package version, architecture and repository source |
| Package/build validation | Pending; verify package dependencies and target executable before approval; a candidate is insufficient |
| Receiver and speaker | Android phones available for initial tests; record model, OS/client version, access, output and speaker availability |
| Physical test path | First implementation: prepared PCM → engine transport → Snapcast provider/FIFO → Snapserver → compatible Android Snapclient → phone output; client/output verification pending |
| Click-to-audible latency / listening feedback | Not tested; measure median/p95 and record method and limitations |
| Temperature and load | Not measured on target; report thermal raw values in millidegrees Celsius |

Phone availability does not establish protocol compatibility. Confirm an actual compatible Snapcast client and working output on at least one available Android phone before the one-output gate. No purchases are authorized by this plan.

Snapcast is the first speaker protocol implementation behind the replaceable output-provider abstraction. The package, FIFO and port details below belong to that provider, rather than a mandatory global product dependency. A future provider requires its own capability checks, permissions, deployment plan and physical latency/synchronization measurements; replaceability does not imply equivalent timing or behavior.

## Proposed installation plan — not executed

Native systemd remains the preferred deployment. This is a reviewable layout proposal, not an installer or completed service implementation. After preflight, replace all version and hardware unknowns with evidence and present the resulting plan before changing Raspberry services, as required by `IMPLEMENTATION_GUIDE.md` section 11. Do not run deployment commands from this development Mac.

| Concern | Proposed decision to confirm on target |
| --- | --- |
| Packages | Record exact verified Python, FFmpeg, Snapserver and dependency versions; availability currently unknown. Use native packages only after OS/architecture and dependency verification; stop and document a build decision if no suitable package exists. |
| Application account | Dedicated `soundhub` system account, no interactive login; never run application as root |
| Snapserver account | Retain distribution package account when suitable; inspect actual unit/account first |
| Code and environment | Versioned releases in `/opt/soundhub/releases/<revision>`, `/opt/soundhub/current` pointer, per-release Python virtual environment; root-owned code, service read/execute only |
| Configuration | `/etc/soundhub/`, root-owned, service-readable config, secrets mode 0640; no browser-bundled credentials |
| Persistent data | `/var/lib/soundhub/` owned by soundhub; separate originals, database and bounded regenerable cache; directories 0750 |
| Runtime | `/run/soundhub/` managed by systemd; proposed shared `soundhub-audio` group for the Snapcast distribution adapter and Snapserver; directory 0770, FIFO/socket 0660; verify package sandbox access |
| FIFO ownership | Snapcast distribution adapter creates/removes its FIFO in the shared runtime directory; Snapserver only reads. The adapter may execute alongside the engine but owns transport lifecycle. Runtime cleanup/restart policy must be implemented and tested before use. |
| Processes | One coordinating API instance; separately supervised engine; package Snapserver service; API reconnects to engine without restarting playback |
| HTTP/API | Proposed TCP 8000, one origin for static UI/API; bind to intended LAN address only after authentication/origin protections exist |
| Snapcast | Proposed stream TCP 1704 to receivers only; JSON-RPC TCP 1705 loopback only; disable unused HTTP/control listeners, including 1780 if present; verify exact installed configuration before applying |
| Exposure | No router forwarding; restrict LAN access/firewall rules to intended clients; socket protocol local only |
| Startup | Services may restart on failure/reboot; engine begins idle without autoplay |
| Logs | Journald with bounded retention; no secrets; separate API/engine/transport/Snapserver health |

Do not enable services until the actual executable commands, installed Snapserver configuration syntax, paths and permissions are reviewed. This task does not provide runnable unit files for unimplemented processes. Record any deviations, including container mounts and restart behavior if native deployment proves unsuitable.

## Backup, update and rollback procedure

Before installation, inventory any existing Snapserver unit/configuration and make operator-managed backups. Before updates, create a consistent SQLite backup through SQLite's backup API (or stop all writers before copying); preserve original media and configuration separately. Exclude regenerable cache and transient runtime files. Restrict backup permissions and test restore to a separate location.

Build and validate a new release separately, back up data, review migration compatibility, then switch the release pointer and restart only the affected services during an agreed maintenance window. Keep the previous release and exact dependency set. Never assume migrations are reversible: restore the compatible pre-migration database/config backup before starting an older release when necessary. Preserve newly uploaded originals and reconcile their metadata when restoring older state.

For first-install rollback, stop only newly introduced SoundHub services, restore pre-existing Snapserver configuration/unit overrides, and reload/restart only the affected services after review. Preserve data and evidence; do not delete users, files, or packages automatically. Validate idle startup, engine/API reconnects, FIFO permissions, Snapserver restart recovery and one physical receiver before considering deployment accepted.

## Local verification

`python3 -m unittest discover -s scripts/tests -p 'test_raspberry_preflight.py'`

These tests verify inspection boundaries and failure reporting. They do not verify target packages, audio, memory requirements, thermal behavior or deployment acceptance.
