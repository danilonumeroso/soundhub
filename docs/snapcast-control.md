# Snapcast control adapter

SH-006 uses a separate provider-neutral receiver-control port in `integrations/receivers.py`. The existing PCM sink remains independent. Receiver IDs are deterministic UUIDs scoped to the configured adapter instance; native receiver/group IDs and addresses remain private to the adapter. Changing adapter instance identity changes these IDs. Zones remain application membership, never Snapcast groups. Persistent membership and configured controls belong to SH-008/SH-018; this adapter retains control intent only for its lifetime.

The explicitly configured local HTTP endpoint is `http://127.0.0.1:1780/jsonrpc`. It is disabled by default in the application. There is no arbitrary RPC proxy, network discovery, redirect following, environment proxy use, group mutation or stream routing endpoint. Restrict Snapserver control listeners to loopback as well; the adapter's outbound restriction does not configure the server's listeners. HTTP response size defaults to 256 KiB, each operation to three seconds, and retained receivers to 64. Serial polling is bounded and never runs in the audio loop. `snapshots(interval)` provides full snapshots at an explicit interval (minimum 100 ms); HTTP does not deliver notifications. Each reconnect starts with `Server.GetStatus`; malformed or failed responses invalidate observations atomically, retaining known devices offline with null volume/mute. New snapshots reconcile client and group changes without exposing group identity. Retention is bounded: oldest missing identities may be dropped when new receivers fill the configured limit.

Only complete, correctly typed volume/mute observations advertise those controls. `Client.SetVolume` sends the complete pair and validates the acknowledgment. Unsupported controls fail before provider IO. A lost acknowledgment is `receiver_control_uncertain`, never blindly replayed as an audio action. Supported volume/mute intent can be reconciled after a later authoritative refresh; this is an idempotent control operation. Offline control intent is retained in memory and its immediate result is failure until refresh confirms application. Capability loss preserves intent but reports `unsupported_capability`. Grouping, synchronization, sample formats and latency reporting are conservatively unavailable; neither server connectivity nor control application establishes audible output, synchronization or click latency.

## PCM server configuration candidate

The SH-005 adapter creates an owned private runtime directory and a mode-0600 `audio.pcm` FIFO. A Snapserver configured to read it must run under an account with access to that directory/FIFO. Configure exactly one shared PCM input, replacing the path with the actual adapter runtime directory:

```ini
[stream]
source = pipe:///absolute/runtime/directory/audio.pcm?name=SoundHub&sampleformat=48000:16:2&codec=flac&mode=read
```

This is a documented candidate, not an installed configuration. Run the existing PCM probe and validate the installed server's configuration parsing, stream status and restart handling on the deployment host before recording any supported version. This increment does not install a service, edit server configuration, add streams dynamically or claim ARM image support. Physical playback and timing remain SH-007 gates. The current protocol engine still reports `asset_not_ready` for triggers; a browser command acknowledgment must display that outcome rather than claim sound.

Protocol and configuration semantics were checked on 2026-11-10 against the upstream [Snapcast control API](https://github.com/snapcast/snapcast/blob/master/doc/json_rpc_api/control.md) and [configuration documentation](https://github.com/snapcast/snapcast/blob/master/doc/configuration.md). No installed server version has been validated. The integration tests use the real HTTP transport with an in-memory HTTP JSON-RPC fake server, covering failures without requiring socket permissions.
