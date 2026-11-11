# SoundHub — Architecture and Implementation Guide

Status: implementation baseline; one user-reported smooth audible trial, with broader hardware and audio performance acceptance still open.
Date: 2026-11-09.
Audience: implementation agents, including Sol and Luna, and human maintainers.

## 1. Purpose and precedence

Build SoundHub as a local, self-hosted atmosphere controller running on a Raspberry Pi 4. It combines music, looping ambience, and sound effects into a shared audio mix, with independent output volume per zone. Lighting integrations come later.

Read this guide before implementing a task. It consolidates `SoundHub_SPEC_Codex.md`, `soundhub_followup.txt`, and subsequent user decisions. Where these sources disagree, use this guide for the decisions explicitly updated here. Preserve compatible requirements from the original specification. Later explicit user instructions take precedence over this guide.

The embedded implementation prompt in the original specification is background material, not an instruction to implement every phase in one task. Work only on the assigned increment and its prerequisites.

### Language rules

- All source code must be written in English: identifiers, module and file names, types, functions, variables, database fields, API fields, and event names.
- All code comments, docstrings, developer documentation, test names, technical logs, and internal error messages must be in English.
- User-facing interface text must be in Italian. Keep display text separate from domain logic; use stable English error codes mapped to Italian messages by the UI.
- User-created titles, tags, scene names, and imported metadata retain their original language.
- Do not translate or rename existing source documents merely to satisfy these rules.

## 2. Confirmed scope and constraints

| Topic | Decision |
| --- | --- |
| Product model | One general atmosphere application. Christmas and D&D are content collections/tags, not separate application modes. |
| Initial scope | Audio only. No lighting implementation is required for the MVP. |
| Playback | One shared atmosphere and one shared stereo mix across all zones. |
| Zone control | Independent receiver volume and mute. No independent per-room scenes or content routing in the MVP. |
| Hardware confirmed | Raspberry Pi 4 only. RAM, storage, OS release, and available peripherals must be inspected. |
| Other hardware | Android smartphones are confirmed available as initial candidate receivers. Models, Android versions, client installation, output connections and target access remain unverified; dedicated speakers are not confirmed. |
| Interaction | Sound effects should feel reasonably immediate. End-to-end latency must be measured. |
| Lighting candidates | Both WLED and Twinkly are under consideration. No provider has been selected. |
| External services | No mandatory cloud service for core audio operation. |
| Access | Local network; browser-based control; no router port forwarding. |
| Output language | Italian UI, English implementation and technical documentation. |

The original future audio hardware budget of EUR 50 total remains a planning constraint until the user changes it. Do not assume that it can purchase two suitable complete endpoints. Do not include future lighting purchases in this amount without clarification. Do not make purchases as part of implementation.

## 3. Architecture

Use one repository and a modular backend, with a separately supervised audio process. Avoid introducing distributed infrastructure for a single Raspberry Pi.

```text
Browser: React + TypeScript
    | HTTP commands and queries; WebSocket state updates
    v
Application backend: FastAPI
    +-- Library, playlists, scenes, sessions, zones
    +-- SQLite persistence and migrations
    +-- Bounded background import worker using FFmpeg/ffprobe
    +-- Receiver discovery/control port --> first adapter: Snapcast
    +-- Future lighting adapters --> WLED / Twinkly / other providers
    |
    | Local versioned command/event protocol
    v
Audio engine: dedicated process
    +-- Music playback and crossfade
    +-- Looping ambience layers
    +-- Preloaded sound effects
    +-- Gain, fades, master processing
    |
    | Bounded PCM sink port --> distribution adapter (Snapcast first; owns FIFO)
    v
Snapserver
    +--> Receiver A --> speaker A
    +--> Receiver B --> speaker B
```

The browser is a controller, not the audio source or clock. Closing a browser must not stop playback. Uploading a file, reconnecting a browser, or encountering a lighting error must not interrupt the audio loop.

### Technology baseline

| Area | Baseline |
| --- | --- |
| Frontend | React, TypeScript, Vite; static production build |
| Backend | Python, FastAPI, Pydantic |
| Storage | SQLite, SQLAlchemy, Alembic migrations |
| Audio preparation | FFmpeg and ffprobe |
| Mixer prototype | Dedicated Python process with NumPy; retain only if measured performance is acceptable |
| Distribution | Snapserver and compatible receivers; validate installed versions and hardware |
| Tests | pytest; frontend tests with Vitest where relevant |
| Initial deployment | Native systemd services on the Raspberry Pi, subject to preflight |

Pin dependencies after checking compatibility with the actual environment. Do not invent supported versions, image names, ARM64 availability, or successful installation results.

Native services are the initial deployment preference because they simplify inspection of processes and the shared FIFO. Docker is not an MVP requirement. If the target environment favors containers, document the decision, permissions, mounts, and tested restart behavior before switching.

## 4. Module boundaries and ownership

### Application backend

Owns persistent configuration, library metadata, playlists, saved scenes, zone membership, authentication, command admission, and browser subscriptions. It serializes playback-changing requests into a defined order.

Run a single coordinating backend instance initially. Multiple independent web workers must not each create an audio engine, scheduler, or conflicting playback coordinator.

### Audio engine

Owns the actual playback timeline, active voices, sample position, transitions, and audio execution state. It must not access SQLite or call remote APIs from the critical mix loop.

### Import worker

Validates and prepares assets outside the audio loop. Begin with one bounded worker to avoid competing with playback for CPU and disk. Jobs and outcomes must survive backend restart or be safely marked for retry.

### Audio distribution and receiver adapters

The engine produces a provider-neutral bounded PCM stream. A narrow distribution sink port owns lifecycle, format negotiation/conversion, backpressure, status and cleanup; the first Snapcast adapter owns Snapserver connectivity and FIFO transport. A separate receiver discovery/control port exposes stable SoundHub device IDs, observed state and explicit capabilities for volume, mute, grouping, synchronization, sample formats and latency evidence. Native receiver IDs, addresses, credentials and client/group/stream concepts stay private to the adapter. Unsupported operations fail visibly before provider IO. Zones remain logical membership and do not imply native groups.

Replacing Android/Snapcast receivers with another speaker protocol must not change mixing, scene definitions or zone IDs. Keep these interfaces narrow; no speculative plugin framework. Bound discovery and reconnect work outside the audio loop. A slow output cannot grow memory or replay stale effects. Each adapter implements degraded/freeze/discard/explicit-resume recovery. Capability claims do not establish audible output, latency or synchronization, especially across heterogeneous protocols; measure each combination on hardware.

### Frontend

Displays server state and pending commands. It may interpolate the progress display between updates, but it must not determine track completion or autonomously advance playlists.

## 5. Domain model

Use stable IDs. Keep saved configuration separate from live runtime state.

| Entity | Responsibility |
| --- | --- |
| Asset | Imported audio, original path, checksum, metadata, kind, processing status, and prepared variants |
| Playlist | Ordered asset entries, including repeated references to the same asset, loop and shuffle settings |
| Scene | Saved music/playlist choice, ambience layers, soundboard bindings, transition settings, tags, and optional zone volume overrides |
| Scene layer | Asset, role, gain, loop behavior, and fade settings |
| Soundboard binding | Asset, display label, ordering, gain, and retrigger behavior |
| Session | Current live atmosphere, selected scene, runtime overrides, and playback status |
| Zone | Logical room/area with a name and device membership |
| Device | Stable SoundHub identity, adapter instance, explicit capabilities, zone membership and connection state; native identities stay adapter-private |
| Import job | Pending/running/ready/failed processing with a meaningful error code |

For the MVP, devices are audio receivers. The model may later support lighting devices without redefining zones. Do not build an extensive plugin framework in advance.

Editing the active session must not silently overwrite its saved scene. Provide an explicit save action. Track whether the session differs from the saved scene.

Store persistent definitions and user preferences in SQLite. Keep voice cursors, instantaneous peaks, and frequent playback position updates in memory. Do not write playback progress to disk every audio block.

## 6. Audio behavior and resource limits

### Format and timeline

- Internal processing: stereo, 48,000 Hz, float32.
- First distribution adapter (Snapcast) input: signed 16-bit little-endian PCM, stereo, 48,000 Hz; adapter-owned conversion from the engine PCM sink format.
- Start with fixed blocks in the 10–20 ms range; select the actual size through measurement.
- Use sample counters for the audio timeline and a monotonic clock for pacing and elapsed-time measurement. Wall-clock adjustments must not affect playback.
- Produce silence while idle when the configured transport requires continuous PCM.
- Use bounded buffers and preallocated working memory where practical. Avoid blocking disk/network work and unbounded allocation in the critical loop.

### Source groups

1. Music: one logical track/playlist player; allow two concurrent music voices during crossfade.
2. Ambience: multiple independently controlled continuous layers.
3. Effects: overlapping one-shot voices with individual gain.

Configure finite limits for voices, preloaded bytes, queued commands, decoder buffers, and cache size. Select defaults after inspecting RAM and benchmarking. When an effect voice limit is reached, reject the new trigger with a visible reason initially; do not silently terminate music or ambience.

Preload the active soundboard's short effects within the memory budget. A ready effect must not spawn an FFmpeg process on every click. Use bounded decoder/read-ahead workers for long music and ambience assets. A long-running decoder per active long source is acceptable if benchmarked.

Apply gains and fades before master output conversion. Implement peak protection deliberately; hard clipping alone must not be described as a limiter. Verify the processing numerically and listen for artifacts. Support looping with explicit boundary behavior and fades where needed to avoid clicks.

### Command semantics

- `pause_music`: pause music while leaving ambience and effects active.
- `stop_effects`: stop one-shot effects with a short fade; preserve music and ambience.
- `stop_session`: stop all audio layers with a defined fade.
- `activate_scene`: prepare required assets, then transition music and ambience together at an audio block boundary; replace soundboard bindings.
- Scene activation clears existing one-shot effects with a short fade by default. If configurable carry-over is added later, make it explicit.
- Zone volume changes apply at the receiver; master gain changes apply to the shared mix. They are different controls.

Label controls clearly in Italian so users can distinguish music pause from stopping the whole atmosphere.

Prepare a scene before replacing the active one. Missing or unready required audio must produce a clear failure while preserving the current session. During preparation, a newer scene request supersedes an older pending request; never apply an obsolete scene after a newer one.

## 7. Library and import pipeline

Current user decision (2026-11-11): use an existing folder on the Raspberry as the music library. Index and play originals in place, without copying, moving, renaming, modifying tags or deleting files. Browser upload is disabled in both UI and API for this increment; preserve the managed-import implementation and existing assets for possible future restoration. The configured server-side media root is not browser-selectable. Scans run explicitly in a bounded background worker, support cancellation, reject symlink escapes and retain catalog identity and user metadata across refreshes. An unavailable root must not be treated as a successful empty scan. Missing files retain catalog records and references while playback rejects unavailable or changed sources. The former 100 MB upload limit and 1 GB managed-storage quota do not apply to external folder sources.

Preserve original uploads already in managed storage. Do not eagerly expand the entire library into PCM: one hour of stereo 48 kHz 16-bit PCM consumes approximately 691 MB in decimal units, before container overhead.

The retained upload pipeline, currently disabled, is:

1. Accept a bounded upload into a temporary managed location.
2. Validate size, content, paths, and decoder acceptance using ffprobe with resource/time limits.
3. Create the asset and import job records.
4. Prepare metadata and any required cached variant in the background.
5. Publish prepared files atomically and mark the asset ready.
6. Emit completion or failure to connected browsers.

Use generated storage filenames rather than trusting uploaded names. Invoke subprocesses with argument arrays, not shell interpolation. Handle interrupted uploads, invalid media, insufficient storage, and process timeouts explicitly.

Cache entries must be regenerable and evictable under a size limit. Do not evict resources in active use. Deleting an asset referenced by a scene or playlist must fail with useful reference information unless the user explicitly resolves those references.

## 8. Commands, events, and consistency

Start with a Unix domain socket between backend and engine using versioned, newline-delimited JSON messages. Use asynchronous or dedicated reader/writer handling; socket operations must not block the mix loop. Audio samples do not travel through this JSON channel.

Each command includes a protocol version, unique command ID, command type, and validated payload. Each response identifies the command and reports accepted, applied, rejected, or failed status. Applied audio events include the corresponding sample position when useful.

Use a bounded recent command-ID cache to prevent duplicate execution after retries. Repeated user clicks intentionally generate distinct IDs. Never blindly replay unacknowledged one-shot triggers after reconnecting: report an uncertain outcome rather than risking duplicate effects.

On reconnect, obtain a full engine snapshot before presenting playback as current. Events include an engine instance ID and increasing revision so a process restart cannot be confused with an old timeline.

Use HTTP for browser commands and queries; use WebSocket for state/event delivery. Provide a full snapshot on subscription and after a detected revision gap. Polling can provide a fallback. Do not stream audio-block telemetry to browsers; publish aggregated diagnostics at a bounded rate.

Retain the original `/api/v1` API convention, but align endpoint names and semantics with this guide. Document command acknowledgments, scene activation failures, import status, and the distinction between music controls and session controls in OpenAPI.

## 9. Transport, latency, and recovery

### Separate acceptance measurements

Measure both:

- Click-to-audible latency: control action to sound at a receiver.
- Inter-receiver offset and drift: timing difference between outputs.

Synchronized outputs can still respond slowly to clicks. A preliminary engineering target is approximately 100–150 ms click-to-audible for a prepared effect. This is not a confirmed capability or a user-approved hard threshold. Record median, p95, test setup, and measurement limitations; obtain listening feedback before finalizing the acceptable target.

Do not treat an engine acknowledgment as proof that a speaker has emitted sound. Measure physical output where possible, using recorded input/output cues or another documented method.

### Output backpressure (FIFO in the Snapcast adapter)

- The Snapcast distribution adapter owns FIFO lifecycle; other adapters use their own transport. Assign lifecycle ownership explicitly and use a shared runtime directory with restrictive permissions.
- Handle opening without a reader, partial writes, broken pipes, reader restart, and graceful shutdown.
- Maintain a bounded output queue. Do not accumulate stale effects while Snapserver is unavailable.
- On sustained transport failure, enter a visible degraded state, stop advancing the session after a bounded grace period, discard queued stale output, and clear transient effects.
- On recovery, restore the transport and keep playback paused until an explicit resume. This is the initial conservative policy; test and document it.
- Receiver disconnection must not stop the server-side mix or other receivers. Surface the offline device and reconcile its configured volume on reconnect.

The exact grace period and queue limits are configuration decisions to record with the prototype results.

### Restart behavior

Services restart automatically after reboot, but music does not start automatically without an explicit future preference. An engine restart produces an idle session with saved definitions intact. A backend restart should reconnect to an already-running engine and recover its actual snapshot without unnecessarily restarting audio.

## 10. Lighting extension: WLED and Twinkly

Lighting is outside the audio MVP. Do not add a mandatory lighting dependency, device discovery traffic, or provider-specific requirements to the audio path.

Both WLED and Twinkly are candidates. Treat support as unverified until tested against the exact device model, firmware, and available interface. Do not assume that the providers offer equivalent local control, presets, authentication, effects, or timing behavior.

When lighting work begins:

1. Record the selected device models and firmware.
2. Verify official documentation and the terms/support status of any integration used.
3. Determine whether the required operations work locally and whether a cloud account or unofficial library is necessary.
4. Expose discovered capabilities rather than pretending every device supports every action.
5. Implement a narrow provider adapter and test disconnect/reconnect behavior on physical hardware.

Proposed provider-neutral operations include reading state, setting power/brightness/color, and activating a provider preset where supported. Provider-specific preset identifiers belong in provider configuration. Do not embed WLED or Twinkly protocol fields in the core audio scene model.

Initial lighting scope should be scene-triggered changes. Music-reactive lighting is a separate feature: it needs audio analysis, an output timing model, and compensation for measured playback delay. Do not claim synchronized light and sound from merely sending both commands at once.

If lighting partially fails during a scene change, preserve audio playback and report which devices failed. Do not promise an atomic transaction across physical devices.

## 11. Security, deployment, and maintenance

- Run a non-destructive Raspberry preflight before installation: OS, architecture, RAM, free storage, existing services, network, and available runtime tools.
- Show the concrete installation plan before changing Raspberry services, as required by the original specification.
- Do not assume the development computer is the deployment Raspberry.
- Run services under dedicated unprivileged accounts where practical; use explicit access to audio assets and runtime sockets.
- Serve the compiled frontend and API from one origin. Use an authenticated local control session; validate WebSocket origins and protect mutating requests appropriately.
- Do not put admin secrets in frontend bundles or version control. Keep Snapserver control interfaces restricted to the intended local service/network scope.
- Rotate logs; expose separate health for API, engine, import processing, FIFO transport, and Snapserver.
- Record underruns, queue saturation, decoder errors, reconnect counts, CPU/RAM, and temperature during hardware tests.
- Provide backup and restore instructions for SQLite, original media, and configuration. Use a consistent database backup method; caches need not be backed up.
- Document update and rollback steps, including migration compatibility and backup requirements.

## 12. Suggested repository layout

```text
IMPLEMENTATION_GUIDE.md
SoundHub_SPEC_Codex.md
soundhub_followup.txt
README.md
.env.example
backend/
  pyproject.toml
  app/
    api/
    domain/
    services/
    persistence/
    integrations/
      snapcast/
    imports/
    audio/
      protocol.py
      engine.py
      mixer.py
      sources.py
      transport.py
  tests/
frontend/
  src/
    api/
    components/
    pages/
    locales/it/
deploy/systemd/
scripts/
docs/
  decisions/
  setup-raspberry.md
  audio-measurements.md
  hardware-options.md
  troubleshooting.md
data/
```

Ignore runtime data, secrets, caches, and generated builds in version control. Module names above are guidance, not a requirement to create empty scaffolding for unimplemented features.

## 13. Implementation sequence and acceptance gates

### Stage 0 — Inspect and establish constraints

Deliver a read-only preflight script, documented results when hardware is accessible, and a deployment decision. Record the availability of at least one test receiver. Do not choose purchases by assuming any Wi-Fi speaker supports arbitrary Raspberry-generated audio.

Acceptance: known environment and a concrete path to testing physical audio. If hardware is unavailable, label hardware verification blocked while continuing independent software work.

### Stage 1 — Prove the audio path

Build the smallest useful pipeline: a prepared effect or test signal, engine transport, Snapserver, and one receiver. A minimal trigger page is sufficient.

Acceptance: audible output, click-to-audible measurement, bounded buffering, clean shutdown, and recovery from Snapserver restart. Record actual configuration and results. Reassess the transport/receiver approach if responsiveness is unacceptable before investing in the full UI.

### Stage 2 — Library and shared playback state

Implement validated uploads, bounded import processing, persistence, playlists, music controls, and browser synchronization.

Acceptance: valid MP3/WAV/OGG examples import; invalid inputs fail safely; a three-track playlist loops; two browsers show consistent state; reconnect restores a snapshot.

### Stage 3 — Mixer and soundboard

Implement ambience layers, preloaded effects, gain, fades, peak protection, voice limits, and distinct stop controls.

Acceptance: at least five available demo effects with documented licenses or user-provided assets; at least five concurrent effect voices under test alongside music; numeric mix/fade checks; no audible interruption during ordinary triggers. Record resource use and latency under load.

### Stage 4 — Scenes and usable interface

Implement scene persistence, session overrides, explicit save, scene preparation and activation, tags, and responsive Italian UI.

Acceptance: switch between two scenes with fades; missing assets preserve the current session; rapid scene requests do not apply stale transitions; touch controls and pending/error states are usable.

### Stage 5 — Two-zone validation and operation

Connect two receivers, implement zone/device mapping and independent volume, then validate synchronization, reconnects, and long-duration operation.

Acceptance: document measured output offset and drift, user listening feedback, and a four-hour session with stable memory and no crash. Validate reboot startup without autoplay, receiver reconnect, and backend/engine restart policies.

Lighting, scheduling, MIDI, independent room mixes, and reactive lighting remain subsequent work. No multi-stream routing is required for this MVP.

## 14. Task allocation for implementation agents

The following is a suggested division of work, not permission to automatically spawn agents or a claim about model capabilities. Use the model assigned by the user or orchestrator. Keep tasks small enough for a single reviewable change.

| Task type | Suggested assignment | Required guardrail |
| --- | --- | --- |
| Architecture contracts, audio timeline, transport recovery, scene transitions, migrations with data risk | Sol or the designated integration owner | Define invariants and acceptance tests before changing cross-module behavior |
| Isolated CRUD, schema implementation against an agreed contract, small UI components, Italian display strings, documentation, test fixtures | Luna or another implementation agent | Follow an existing contract; escalate ambiguities rather than changing architecture |
| Cross-module integration and physical audio validation | Integration owner | Review combined behavior and report measured results, not only unit tests |

Each assigned task must specify:

1. Objective and stage.
2. Prerequisites and contracts to read.
3. Files/modules in scope and explicit exclusions.
4. Expected behavior and failure behavior.
5. Acceptance checks and commands where already defined.
6. Hardware-dependent checks that cannot be completed locally.

Example task brief:

```text
Read IMPLEMENTATION_GUIDE.md and the current import API contract.
Implement the library import-status component in the frontend.
Use existing API types and Italian UI strings.
Cover pending, processing, ready, failed, and disconnected states.
Do not change upload processing, database schemas, or audio code.
Run the relevant frontend checks and report results and limitations.
All code, identifiers, comments, and technical documentation must be English.
```

An agent completing a task must report changed behavior, verification performed, unresolved limitations, and any contract changes. Do not introduce placeholders that report successful hardware playback, device discovery, or lighting support.

## 15. Verification and definition of done

Use focused automated checks for meaningful behavior:

- Mix arithmetic, gain, clipping/peak protection, fades, looping, and voice limits.
- Command ordering, retry deduplication, stale scene cancellation, and restart snapshots.
- FIFO without a reader, slow reader, partial writes, broken pipe, bounded queue, and shutdown.
- Upload validation, traversal attempts, failed decoding, storage exhaustion, and referenced-asset deletion.
- Persistence migrations, scene/session separation, and interrupted import recovery.
- Authentication and consistent state across browser reconnects.

Use hardware tests for audible latency, synchronization, Bluetooth behavior if used, CPU/RAM/thermal behavior, and multi-hour stability. Mocks and generated PCM fixtures do not replace these checks.

A task is complete when its scoped behavior works, relevant checks pass, documentation matches the actual implementation, and limitations are stated. A hardware acceptance gate is complete only after it has been exercised on the real deployment setup.

## 16. Open decisions and evidence register

Maintain this list as implementation progresses:

| Decision | Current state | Evidence needed |
| --- | --- | --- |
| Raspberry OS, RAM, storage | Unknown | Read-only preflight on the Raspberry |
| Receiver and speaker choice | Android phones available; models/clients/output unverified; dedicated speakers open | Availability, compatibility, price, physical latency measurements |
| Snapserver version and installation | Unverified | Actual package/build availability and successful target installation |
| Acceptable effect latency | User wants reasonably immediate; preliminary target only | Measurements and user listening feedback |
| Python mixer suitability | Proposed | Load test with music, ambience, effects, and concurrent import |
| Buffer sizes, voice limits, cache quota | Open | RAM/storage inspection and measured behavior |
| WLED vs Twinkly | Deferred; both candidates | Exact models, firmware, integration capabilities, local/cloud requirements |

Reference starting points, not compatibility guarantees:

- Snapcast configuration: https://github.com/snapcast/snapcast/blob/master/doc/configuration.md
- Snapcast control API: https://github.com/snapcast/snapcast/blob/master/doc/json_rpc_api/control.md
- WLED JSON API: https://kno.wled.ge/interfaces/json-api/
- WLED audio-reactive documentation: https://kno.wled.ge/advanced/audio-reactive/

Twinkly compatibility has not been researched or verified for this project. Investigate it when lighting enters scope, rather than assuming parity with WLED or excluding it prematurely.
