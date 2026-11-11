# SoundHub implementation backlog

Baseline plan: 2026-11-10. This file records the original task scope; current implemented software and verified checks are recorded in [implementation status](implementation-status.md). Hardware gates remain separate.

Read IMPLEMENTATION_GUIDE.md first; it resolves earlier specification conflicts. All code, comments, tests, logs and developer documentation are English; interface text is Italian. Core audio is local and uses one shared stereo mix with independent receiver volume/mute. Only Raspberry Pi 4 is confirmed; target configuration, Android phones are available, while models/client/output and dedicated speakers remain unverified. WLED and Twinkly are future candidates.

## Execution rules

Each stable SH ID maps to one GitHub issue. Sol owns contracts, integration and risky state/audio work. Luna implements bounded work against frozen contracts. The coordinator delegates implementation; owner labels are suggestions, not actual GitHub assignees. Do not implement the whole application in one change. Combined future issues should use separate reviewable increments.

SH-003 freezes shared contracts. Dependent work can start against reviewed fixtures when its producing owner confirms the contract; integration acceptance still waits for listed dependencies. Contract changes require coordinated fixture/consumer updates. Scope is limited to each issue; do not redesign unrelated modules. Every completion report states changed behavior, verification commands/results, limitations and contract changes. SH-001 establishes actual test commands; later work documents commands actually used rather than inventing them now.

Hardware gates SH-007, SH-016 and SH-020 cannot close with mocks. Independent software interface development and layout polish may continue while hardware is unavailable. Hardware-dependent responsiveness and final audible interaction acceptance wait for SH-007 feedback; software tests cannot establish physical latency or playback quality. A software task can finish when its separately tracked physical checks remain blocked. SH-021 through SH-025 are outside MVP and do not block release. Show the concrete installation plan before changing Raspberry services; no purchases or mandatory cloud audio services.

## First ready tasks and parallel work

Start SH-001 (Luna) and SH-002 (Sol) independently. Then Sol freezes SH-003; SH-004 (Sol) and SH-008 (Luna) can proceed independently. Later Luna UI/docs work uses published fixtures while Sol develops audio/integrations. SH-002 script/checklist can progress without target access, with target evidence explicitly blocked.

## Dependency map

```mermaid
flowchart TD
  A[SH-001 scaffold] --> C[SH-003 contracts]
  B[SH-002 preflight] --> G[SH-007 one-output gate]
  C --> D[SH-004 engine]
  D --> E[SH-005 PCM and FIFO]
  E --> F[SH-006 Snapcast]
  F --> G
  C --> H[SH-008 persistence]
  H --> I[SH-009 imports]
  I --> J[SH-010 music]
  E --> J
  D --> K[SH-011 browser sync and auth]
  H --> K
  J --> L[SH-012 player UI]
  K --> L
  J --> M[SH-013 mixer]
  L --> N[SH-014 soundboard]
  M --> N
  M --> O[SH-015 scenes]
  K --> O
  G --> P[SH-016 target benchmark]
  O --> P
  I --> P
  N --> Q[SH-017 scene UI]
  O --> Q
  F --> R[SH-018 zones]
  K --> R
  R --> S[SH-019 operations]
  B --> S
  P --> T[SH-020 release gate]
  Q --> T
  R --> T
  S --> T
  T --> U[SH-021 scheduling and exchange]
  T --> V[SH-022 optional controls and backup]
  T --> W[SH-023 independent mixes and hardware]
  T --> X[SH-024 WLED and Twinkly]
  X --> Y[SH-025 reactive lighting]
```

Per-task dependency lists are authoritative; diagram omits some edges for readability.

## Tasks

### SH-001 — Establish repository scaffolding and development checks

- **Stage:** 0
- **Owner:** Luna
- **Depends on:** None
- **Hardware:** None

**Scope:** Create minimal FastAPI and React/TypeScript/Vite projects, validated configuration, .env.example, data/build/secret exclusions, README and reproducible development/check commands. Provide truthful API health and an Italian application shell. Record actually tested dependency versions; avoid unused modules.

**Acceptance:**

- Clean development setup starts API and UI; health accurately reports unavailable integrations.
- Backend/frontend checks and production frontend build run through documented commands; no secrets or media enter Git.

### SH-002 — Prepare read-only Raspberry preflight and installation decision

- **Stage:** 0
- **Owner:** Sol
- **Depends on:** None
- **Hardware:** Script/checklist unblocked; target evidence requires Raspberry access

**Scope:** Provide non-destructive inspection script and evidence template for OS, architecture, RAM, storage, network, services, runtimes and receiver availability. Verify actual Snapserver package/build compatibility when target is accessible. Record native systemd preference and concrete installation plan before service changes. Do not assume development computer is Raspberry or purchase hardware.

**Acceptance:**

- Script is syntax-checked and contains no installation or destructive actions.
- Target evidence distinguishes unknown from measured values and identifies a receiver test path. Plan names accounts, paths, ports, permissions, verified versions and rollback; target verification stays blocked until access exists.

### SH-003 — Freeze domain, API and engine protocol contracts

- **Stage:** 0
- **Owner:** Sol
- **Depends on:** SH-001
- **Hardware:** None

**Scope:** Define versioned schemas, OpenAPI examples and shared fixtures for assets, ordered duplicate playlist entries, scenes/layers/bindings, sessions, devices, zones and imports. Specify saved/runtime separation, one coordinating backend, shared stereo mix, receiver volume controls, command status/order/deduplication and bounded queues. Limits remain configurable pending measurements. Freeze provider-neutral PCM distribution and receiver discovery/control ports, stable core IDs, explicit capabilities and unsupported-operation behavior; Snapcast-specific identities/FIFO remain adapter-private. Android phones are available but unverified.

**Acceptance:**

- Contracts cover accepted/applied/rejected/failed and uncertain effect outcomes, engine instance/revision snapshots, retry safety and scene supersession.
- Sol reviews freeze before dependent Luna work; later changes update fixtures and consumers together. Files/modules and ownership are documented.

### SH-004 — Build separate engine process and bounded command channel

- **Stage:** 1
- **Owner:** Sol
- **Depends on:** SH-003
- **Hardware:** None for software tests

**Scope:** Implement runnable engine and Unix-domain newline-delimited JSON command/event protocol. Keep asynchronous readers/writers outside mix loop; validate versions, bound queues and recent command IDs, serialize admission and emit snapshots. Backend reconnects without resetting engine; engine restart is idle.

**Acceptance:**

- Integration tests cover saturation, malformed messages, duplicate IDs, ordering, shutdown, backend reconnect and engine restart.
- Unacknowledged effects are never blindly replayed; engine state reports uncertain outcomes. No SQLite or remote APIs enter critical mix loop.

### SH-005 — Implement PCM prototype and fault-tolerant FIFO transport

- **Stage:** 1
- **Owner:** Sol
- **Depends on:** SH-004
- **Hardware:** Local FIFO tests unblocked; target performance unverified

**Scope:** Implement test signal/prepared effect, 48 kHz stereo float32 mixing and s16le output, sample counter, monotonic pacing and idle silence. Assign FIFO ownership/restrictive permissions; bound transport memory. Handle missing/slow reader, partial writes, broken pipe and shutdown. Sustained failure freezes session after configured grace, drops stale output/effects and requires explicit resume. Keep the engine PCM sink provider-neutral; Snapcast-specific s16le conversion/FIFO lifecycle belongs to its distribution adapter.

**Acceptance:**

- Numerical tests verify output format/sample progression.
- Fault tests cover startup without reader, slow/partial writes, disconnection, restart and shutdown with bounded memory; recovery emits no backlog or autoplay.

### SH-006 — Implement Snapcast adapter and minimal trigger interface

- **Stage:** 1
- **Owner:** Sol
- **Depends on:** SH-003, SH-005
- **Hardware:** Fake-server tests unblocked; installed Snapserver needed for real configuration

**Scope:** Implement JSON-RPC connectivity/status/reconnect and PCM stream configuration, with minimal Italian trigger/status page. Restrict control exposure. Distinguish engine-applied command from audible output. Record supported server version only after installation validation; no invented ARM image support. Implement Snapcast behind the frozen distribution and receiver-control ports; keep native identities/grouping private, advertise verified capabilities and reject unsupported controls.

**Acceptance:**

- Fake-server tests cover unavailable server, reconnect, malformed responses and client/group changes; browser command reaches engine.
- Installed Snapserver configuration is validated before compatibility claims; real playback remains SH-007 gate.

### SH-007 — Validate one-receiver audio path and responsiveness

- **Stage:** 1 hardware gate
- **Owner:** Sol
- **Depends on:** SH-002, SH-006
- **Hardware:** Blocked until Raspberry, compatible receiver and audible output are available

**Scope:** Execute concrete installation plan and smallest physical signal/effect pipeline. Record receiver/software/network/output connection, versions and buffer settings. Measure physical click-to-audible median/p95 and limitations; test shutdown and Snapserver recovery. Reassess transport before investing in full interface if responsiveness fails. Android smartphones are available as initial candidate receivers; models, Android/client versions and actual output require verification.

**Acceptance:**

- Publish measured audible output/recovery evidence, CPU/RAM observations and user listening feedback.
- Approximately 100–150 ms is only preliminary target, not guaranteed requirement. Mocks cannot close gate; unacceptable latency produces a concrete revised decision.

### SH-008 — Implement SQLite persistence and reference-safe CRUD

- **Stage:** 2
- **Owner:** Luna
- **Depends on:** SH-003
- **Hardware:** None

**Scope:** Implement SQLAlchemy/Alembic definitions and services for assets, ordered playlists, scenes/layers/bindings, zones/devices and import jobs. Preserve original metadata/languages; runtime cursors stay in memory. Enforce references and transaction safety; expose agreed CRUD endpoints without redesigning engine behavior.

**Acceptance:**

- Fresh/upgrade migrations and persistence restart tests pass; duplicate playlist entries/order round-trip.
- Referenced asset deletion returns useful conflicts; failed transactions roll back. Sol reviews migrations with data-loss risk.

### SH-009 — Build bounded media import and evictable cache pipeline

- **Stage:** 2
- **Owner:** Sol
- **Depends on:** SH-008
- **Hardware:** Software fixtures unblocked; target load in SH-016

**Scope:** Preserve uploads using generated filenames; bound upload/content/path validation and ffprobe/FFmpeg time/resources. Run one bounded background worker, persist jobs, atomically publish variants and recover interrupted work. Bound regenerable cache and preserve in-use entries/original uploads. Avoid expanding whole library into PCM.

**Acceptance:**

- MP3/WAV/OGG fixtures import; traversal, invalid media, interrupted upload/job, timeout and storage exhaustion fail safely.
- Use subprocess argument arrays; ready/failed jobs survive restart and emit status. Cache eviction protects active resources and originals.

### SH-010 — Implement bounded music sources and playlist playback

- **Stage:** 2
- **Owner:** Sol
- **Depends on:** SH-005, SH-009
- **Hardware:** None for deterministic tests

**Scope:** Add bounded decoder/read-ahead workers, music play/pause/seek/next, loop/shuffle and two music voices for crossfade. Engine owns completion; browser never advances playlist. Surface decoder failures and underruns without blocking mix loop or unbounded buffers.

**Acceptance:**

- Three-track playlist loops; deterministic tests check shuffle, seek, end, pause and crossfade against sample positions.
- Closing browser preserves playback. Missing/failed media surfaces explicit state; pause_music leaves other groups active once implemented.

### SH-011 — Implement synchronized browser state and authenticated local control

- **Stage:** 2
- **Owner:** Sol
- **Depends on:** SH-003, SH-004, SH-008
- **Hardware:** None

**Scope:** Implement HTTP orchestration, bounded WebSocket events, subscription snapshots, revision/instance gap detection and polling fallback. Add authenticated local sessions, credentials, same-origin UI/API, WebSocket origin checks and mutation protection. Keep secrets out of bundles/logs; document acknowledgments/import/scene failures in OpenAPI.

**Acceptance:**

- Two browsers share ordered state; reconnect/gaps/restarts recover snapshots. Pending/applied/failed/uncertain outcomes differ.
- Tests cover unauthorized mutation, rejected origins, expired sessions and connection loss. Telemetry is bounded/aggregated, not every block.

### SH-012 — Build library, playlist and shared player interface

- **Stage:** 2
- **Owner:** Luna
- **Depends on:** SH-009, SH-010, SH-011
- **Hardware:** None; audible playback separately gated

**Scope:** Implement Italian upload/search/kind filters, import progress/failures, playlist ordering/loop/shuffle and player progress/seek/next/music pause/master gain/session stop. Follow published API types with pending/disconnected states; retain user metadata language. Progress interpolation is display-only.

**Acceptance:**

- Focused UI tests cover import failure, playlist editing and reconnect; two browsers show consistent three-track playlist state.
- Touch/keyboard controls work; browser does not determine track completion or claim audible success from acknowledgment.

### SH-013 — Implement ambience, overlapping effects and peak protection

- **Stage:** 3
- **Owner:** Sol
- **Depends on:** SH-010
- **Hardware:** Numeric tests unblocked; listening/load in SH-016

**Scope:** Add independently looping ambience, preloaded effects, per-source gain, fades, click-resistant loop boundaries, finite voice/preload limits and deliberate peak protection. No FFmpeg per ready-effect trigger. Reject excess effects visibly without stopping music/ambience. Define distinct pause_music, stop_effects and stop_session behavior.

**Acceptance:**

- Numerical tests check summation, gains, peak protection, fades, loop boundaries and admission.
- Five concurrent effect voices run alongside music/ambience; distinct clicks get distinct IDs. Stop effects preserves music/ambience; pause preserves effects/ambience; session stop fades all.

### SH-014 — Build soundboard, ambience controls and licensed demo content

- **Stage:** 3
- **Owner:** Luna
- **Depends on:** SH-012, SH-013
- **Hardware:** None for interface/assets

**Scope:** Add Italian responsive effect grid, labels/order/gain/retrigger bindings, active/rejected feedback, ambience controls and distinct stop controls. Supply five redistributable or user-provided effects with provenance/license documentation. Organize sample content with general tags, not special product modes.

**Acceptance:**

- UI tests cover unready effects, overlapping triggers, voice-limit rejection and disconnection; touch targets/focus remain usable.
- Five demo effects have permission/attribution, or a documented user-asset setup path; no unlicensed bundled media.

### SH-015 — Implement prepared scene transitions and session overrides

- **Stage:** 4
- **Owner:** Sol
- **Depends on:** SH-008, SH-011, SH-013
- **Hardware:** None for state-machine tests

**Scope:** Implement scene music/playlist, ambience, bindings, tags, fades and optional receiver-volume overrides. Prepare required assets before block-boundary transition; latest pending request supersedes earlier ones. Fade old effects by default. Keep live dirty state separate from saved scene and require explicit save.

**Acceptance:**

- Two scenes switch music/ambience coherently; missing/unready assets preserve current session; rapid requests never apply stale transitions.
- Runtime edits do not overwrite saved definition; backend reconnect restores actual snapshot; engine restart stays idle. Zone overrides never change shared routing.

### SH-016 — Benchmark full mixer on Raspberry and select measured limits

- **Stage:** 3/4 hardware gate
- **Owner:** Sol
- **Depends on:** SH-007, SH-009, SH-013, SH-015
- **Hardware:** Blocked on actual Raspberry and one receiver/output

**Scope:** Run music, ambience, five effects and simultaneous imports; measure latency, underruns, CPU/RAM/temperature, queues and storage. Listen for clipping/fade/loop artifacts. Choose block size, decoder strategy and voice/preload/cache/transport limits from evidence; replace NumPy prototype if unsuitable.

**Acceptance:**

- Publish reproducible procedure, actual measurements/settings and limitations in docs/audio-measurements.md, including unloaded/loaded median/p95 and listening feedback.
- Resource defaults and retain/replace decision are explicit; no mock-only success claims.

### SH-017 — Build scene dashboard and complete accessible Italian interface

- **Stage:** 4
- **Owner:** Luna
- **Depends on:** SH-014, SH-015
- **Hardware:** None for interface checks

**Scope:** Add general atmosphere dashboard, scene CRUD/tags/activation, live overrides/save and preparation/superseded/failure feedback. Complete dark mobile/desktop navigation, keyboard/focus behavior, meaningful Italian errors and empty states. Christmas and D&D are content tags, not separate modes.

**Acceptance:**

- Browser checks cover two scenes, failed preparation, rapid requests, dirty/save, small screens, keyboard and two-browser reconnect.
- Interface-owned text is Italian; implementation/docs remain English; user titles/tags retain their language. Layout/software acceptance is independent of hardware; audible responsiveness acceptance remains in SH-007 and SH-020.

### SH-018 — Implement logical zones, device membership and receiver controls

- **Stage:** 5
- **Owner:** Sol
- **Depends on:** SH-006, SH-008, SH-011
- **Hardware:** Fake-server tests unblocked; physical two-zone checks SH-020

**Scope:** Persist zones/membership and reconcile Snapcast identities/groups/streams without assuming one zone equals one group. Add independent receiver volume/mute and Italian online/offline UI, reconnect reconciliation and visible failures. Every zone receives same shared stereo mix; receiver loss cannot stop remaining outputs. Keep device/zone models and UI protocol-neutral; use adapter capabilities and stable SoundHub identities, with no synchronization guarantee across heterogeneous protocols.

**Acceptance:**

- Tests cover grouping, offline/stale devices, volume errors and reconnect configured volume.
- Membership survives restart; UI distinguishes receiver volume from master gain; no independent room routing.

### SH-019 — Package native deployment, diagnostics and maintenance

- **Stage:** 5
- **Owner:** Luna
- **Depends on:** SH-002, SH-011, SH-018
- **Hardware:** Templates/docs unblocked; installation/reboot needs Raspberry

**Scope:** Provide systemd units, idempotent setup/update, dedicated accounts, runtime paths/FIFO access and ordering. Serve compiled UI/API together; rotate structured logs and separate API/engine/import/FIFO/Snapserver health. Document consistent SQLite/media/config backup/restore, updates/rollback and troubleshooting. Android setup is optional and version compatibility must be verified. Show concrete target plan before service changes.

**Acceptance:**

- Local configuration/script checks and isolated consistent backup/restore test pass; privileges reviewed by Sol.
- Docs distinguish executed results from target-unverified steps; target installation/reboot stays open in SH-020. No unsupported ARM, Docker or receiver claims.

### SH-020 — Validate two zones, four-hour operation and release readiness

- **Stage:** 5 release hardware gate
- **Owner:** Sol
- **Depends on:** SH-016, SH-017, SH-018, SH-019
- **Hardware:** Blocked until Raspberry and two compatible receivers/audible outputs exist

**Scope:** Measure physical click-to-audible latency and inter-output offset/drift; test independent volume/mute, receiver/network loss/reconnect, backend/engine/Snapserver restart and reboot idle. Test Bluetooth/Android standby/roaming only if used. Run four-hour mixed session with effects/imports. Document phone-free hardware options against EUR 50 total budget, no purchases.

**Acceptance:**

- Publish setup, limitations, median/p95 latency, offset/drift, user listening feedback and CPU/RAM/thermal trends.
- Four hours has no crash/unbounded memory; saved definitions survive; boot is idle; backend restart preserves engine audio. Report failures honestly; mocks cannot close release gate.

### SH-021 — Add scheduling and portable scene exchange

- **Stage:** Future, outside MVP
- **Owner:** Sol
- **Depends on:** SH-020
- **Hardware:** Software tests unblocked after MVP; audible execution needs target

**Scope:** Implement opt-in timers/schedules with Europe/Rome DST, missed-run/restart and duplicate policies. Add versioned validated scene JSON import/export without secrets/local paths/media. Resolve asset mappings explicitly; scheduling is unrelated to content tags. Deliver as separate reviewable increments.

**Acceptance:**

- Tests cover DST gaps/ambiguities, restart and duplicate prevention; Italian UI explains behavior.
- Invalid/unsupported files cause no partial mutation; unresolved media needs mapping; scheduling introduces no implicit autoplay preference.

### SH-022 — Add optional ducking, shortcuts, MIDI and automatic backups

- **Stage:** Future, outside MVP
- **Owner:** Sol
- **Depends on:** SH-020
- **Hardware:** MIDI physical validation requires selected device

**Scope:** Add optional effect-driven music ducking, configurable keyboard shortcuts, optional MIDI and automatic backups/retention as separate reviewable increments. Preserve defaults; choose concrete MIDI interface before integration. Do not trigger shortcuts while editing text.

**Acceptance:**

- Numeric tests verify overlapping ducking/recovery; UI checks focus/binding conflicts.
- Automatic backup restore and retention are verified. MIDI support is claimed only for tested devices and remains optional.

### SH-023 — Evaluate independent zone mixes and dedicated receiver hardware

- **Stage:** Future, outside MVP
- **Owner:** Sol
- **Depends on:** SH-020
- **Hardware:** Physical multi-stream/endpoint evaluation requires candidate hardware

**Scope:** Explore separate buses/routing only after shared-mix stability; benchmark resource use, cross-stream timing and failure isolation before architectural commitment. Research dated compatible phone-free endpoints within EUR 50 total including power/battery requirements. Wi-Fi multiroom labels do not prove arbitrary audio support. No purchases.

**Acceptance:**

- Produce evidence-backed feasibility/procurement decision; implement only explicitly scoped feasible routing.
- Tests prevent cross-zone leakage and verify isolation. If budget/timing cannot work, document tradeoffs and defer instead of inventing success.

### SH-024 — Verify WLED and Twinkly and implement narrow lighting adapters

- **Stage:** Future, outside MVP
- **Owner:** Sol
- **Depends on:** SH-020
- **Hardware:** Each provider requires exact physical model/firmware for support claims

**Scope:** Investigate both WLED and Twinkly via current official documentation/integration terms. Record local/cloud/auth and capabilities; define narrow provider-neutral power/brightness/color/preset operations with provider IDs in adapter config. Add scene-triggered changes and per-device failure reporting. Keep lighting dependencies/protocols out of core audio path.

**Acceptance:**

- Tests cover differing capabilities, unsupported operations and partial failure.
- Validate claimed commands/reconnect on each exact device/firmware; disclose unofficial/cloud dependencies. Audio survives lighting failure; assume no provider parity.

### SH-025 — Prototype reactive lighting with measured timing compensation

- **Stage:** Future, outside MVP
- **Owner:** Sol
- **Depends on:** SH-016, SH-024
- **Hardware:** Requires supported lighting devices and physical light/audio measurements

**Scope:** After scene lighting, prototype bounded analysis and provider-specific timing. Measure playback delay/light response; evaluate compensation/update-rate limits. Keep analysis/network outside critical mix loop and expose capabilities honestly.

**Acceptance:**

- Publish physical timing/resource measurements and limitations for each claimed setup; lighting load/disconnection cannot interrupt audio.
- Simultaneous commands alone are not synchronization evidence; promote prototype only after measured acceptance and user feedback.

