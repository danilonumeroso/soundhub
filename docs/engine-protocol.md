# Protocol engine increment (SH-004)

Historical SH-004 scope is described below. The subsequent bounded file/player integration is documented in [first playback](first-play.md); use that launch command to enable the PCM path. Omitting its data/runtime arguments retains protocol-only mode.

This implementation targets the validated v1 candidate. SH-001 live integration and SH-003 freeze remain prerequisites for acceptance. It implements protocol admission, lifecycle and recovery only. There is no mixer, PCM, FIFO, decoding, database, receiver transport or HTTP coordinator. Every audio command is validated/admitted then rejected with `asset_not_ready`; a snapshot barrier completes `applied` with a null sample position. No audible output is claimed. Core state imports no provider code.

From the repository root, install the backend dependencies as described in README, then run the separate engine process:

```sh
.venv-dev/bin/python -m soundhub_api.engine --socket /tmp/soundhub-engine.sock --schema "$PWD/contracts/v1/schema.json"
```

Set `PYTHONPATH=backend` when the backend is not installed editable. The schema path is explicit, independent of the working directory; wheel distribution must supply the matching external v1 schema. The socket path must be absent, including after an unclean process death; startup refuses existing paths and never replaces another engine's socket. Use a private runtime directory in deployment. SIGINT/SIGTERM disconnect subscribers and clean up the socket created by this instance. A fresh process creates a new idle session and instance ID.

CLI options configure finite positive frame bytes, queued commands, subscriber events, recent IDs and retention seconds. Defaults are provisional software limits, not measured audio defaults. Connections are bounded by the command capacity. Diagnostics retain 32 codes; every stream IO operation on the coordinator and every server drain has a five-second timeout. Slow subscribers disconnect and require a fresh snapshot. No terminal event is silently dropped while keeping a subscriber connected. The protocol core exposes bounded admission and step separately, so saturation is testable without scheduling socket IO on a future mixer thread. The current server immediately steps admitted commands in its single event-loop owner.

`Coordinator(limits, schema)` uses one admission lock and the snapshot's authoritative `last_sequence`; independent simultaneous backend coordinators are unsupported. Reconnect obtains a fresh snapshot without resetting the engine. Lost acknowledgments become `uncertain`, and reconnect never resubmits them. Exact known retries return retained results; changed content fails with `command_id_conflict`. Coordinator outcomes remain bounded and fail closed with `queue_full` when capacity is reached, rather than evicting IDs and risking replay. Durable HTTP retry metadata, expired retry-ID rejection across backend process death and browser orchestration belong to SH-011; this module does not expose an HTTP admission API. A new coordinator must not be used to reissue old pending IDs. Terminal outcomes retain their original instance ID after engine replacement.

Verification: run `.venv-dev/bin/python -m pytest backend/tests -q` from the root. In-memory stream tests cover malformed messages, ordering, bounded admission/subscribers, deduplication, uncertain outcomes, backend sequence recovery, reconnect and engine replacement. The real Unix socket lifecycle test skips only actual EPERM/EACCES restrictions; the current managed sandbox denies Unix bind, so separate-process live IPC and socket cleanup/conflict behavior remain integration gates on a permitted host. No hardware measurements are established.
