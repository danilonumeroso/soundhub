# SH-005 local PCM prototype

The current atmosphere increment adds independent music, ambience and effect buses to this same integrated pipeline. Its current limits and verification are recorded in [implementation status](implementation-status.md). The single-effect constraints below describe the historical standalone probe. Current effect triggers prepare at most ten seconds of PCM outside rendering, then reuse a bounded cache; ambience streams through separate bounded progressive decoders. Eight simultaneous effect voices and two ambience layers are provisional software limits. Music retains its existing two-worker reservation for crossfade.

Current master processing uses linked stereo block peak normalization after bus gains and fades. This bounds an overloaded output block while preserving its stereo ratio, rather than relying on the adapter's integer saturation. It is not a transparent look-ahead limiter: gain can change between blocks, and pumping/click artifacts require listening evaluation. Python allocations, scheduling and the full source count have not been benchmarked on the Raspberry.

Historical standalone prototype scope is described below. The subsequent progressive file/player integration is documented in [first playback](first-play.md), with current evidence in [implementation status](implementation-status.md). Music uses a bounded decoder queue independent of track duration; the render loop consumes ready blocks without waiting. Decoder underruns produce silence and hold the source cursor. Ordinary scheduler jitter preserves the sample deadline; missed blocks rebase without a catch-up burst. Pause retains read-ahead, while stop, replacement and sustained output failure cancel it. The provider-neutral PCM sink and separate receiver-control port remain unchanged.

This standalone software increment implements a prepared one-shot/test signal path against the still-candidate PCM port. It does not wire audio commands into the SH-004 IPC engine: that engine continues to reject unprepared audio commands truthfully. Scene, asset preparation, multi-voice mixing, backend/browser orchestration and receiver discovery/control are later tasks. No audible playback, Snapserver compatibility, Raspberry performance or latency acceptance has been established.

The engine module accepts bounded stereo 48 kHz `array('f')` samples and emits float32 blocks. The Snapcast distribution adapter alone converts to signed 16-bit little-endian PCM, owns its FIFO and performs nonblocking IO. Saturation during conversion is not a limiter. The prototype uses the Python standard library because NumPy is not installed; this does not establish the eventual mixer's performance suitability.

Provisional limits: 480-frame (10 ms) blocks by default, configurable 480–960; four output blocks (7,680 bytes at the default) plus one conversion block; one preloaded effect of at most 48,000 stereo frames (384,000 sample bytes); 250 ms failure grace. A new trigger while the one voice is occupied fails with `voice_limit`. Limits are software bounds, not measured deployment defaults. The OS pipe also has its own bounded kernel buffer, outside this queue accounting.

`AudioPipeline.tick()` services the sink outside rendering, schedules at most one block per monotonic deadline, and skips missed deadlines rather than bursting old audio. Its output counter advances for attempted blocks; its session counter freezes after sustained failure. During grace, source time can advance with dropped blocks. Sustained unavailable/degraded output clears the effect and queued bytes and enters `paused`. Reconnection continues silence; only explicit `resume()` permits session advancement and fresh triggers. Neither reconnect nor resume replays the old effect. Idle and paused output is silence. This Python prototype makes no hard real-time allocation or scheduling guarantee.

The adapter creates a new FIFO at `RUNTIME_DIRECTORY/audio.pcm` in an owned mode-0700 directory; FIFO mode is at most 0600. It refuses pre-existing paths, validates the opened FIFO's identity, bounds queue and service work, preserves partial-write offsets, discards pending bytes on broken pipe, and cleans up only its own FIFO. Closing is idempotent and never waits for a reader. Bytes already accepted by the kernel or a downstream server cannot be recalled; live restart and downstream buffering behavior remain integration gates.

## Runnable probe

From the repository root, run:

```sh
PYTHONPATH=backend .venv-dev/bin/python -m soundhub_api.integrations.snapcast --runtime-directory /tmp/soundhub-pcm-probe --seconds 10 --tone
```

The parent directory must exist. The probe creates its private runtime directory and FIFO, waits nonblockingly for a reader and closes after the bounded duration or SIGINT/SIGTERM. It does not start Snapserver or modify services. A compatible raw PCM reader may connect to the displayed FIFO path. `--tone` explicitly emits one 100 ms, 440 Hz signal at 20% amplitude only if the initial reader connects before the grace expires. A late reader receives silence because the pipeline is paused; the CLI intentionally provides no automatic resume. Use the Python `resume()` API during controlled recovery tests. This diagnostic CLI is separate from product playback controls.

## Verification

```sh
.venv-dev/bin/python -m pytest backend/tests/test_audio.py -q -rs
```

Tests exercise sample encoding/endian/saturation, stereo tone envelope, idle silence, progression, no catch-up, freeze/clear/explicit resume, voice limits, real local FIFO connection/transfer/disconnection/reconnection/cleanup, injected slow and partial writes, bounded memory, identity/path rejection and format negotiation. Real local FIFO tests are software evidence; physical receivers, installed Snapserver version, click-to-audible measurements, target CPU/memory and long-duration operation remain pending. SH-001 live integration and SH-003 contract freeze also remain pending.
