# First playback: local file to Android

This guide covers the bounded first library/player slice. Import success, engine command application, FIFO readiness and sound heard on a phone are separate observations. Physical playback, synchronization and Raspberry performance remain hardware gates.

## Prerequisites

Follow the Python/frontend installation in [README](../README.md). FFmpeg and ffprobe must be on the backend PATH. Install Snapserver on the playback host and a compatible Snapclient on Android. This development host has FFmpeg/ffprobe at `/opt/homebrew/bin`; it has no Snapserver executable or connected Android receiver. Do not infer an installed target version from these examples.

Keep the unauthenticated SoundHub API and Snapserver control RPC on loopback. Open the frontend on the playback host; remote Pi use requires a tunnel to its loopback frontend. Android connects to Snapserver streaming on the private LAN.

## Start the first-play engine

Use the repository root and the same data directory and existing music folder in API and engine. Replace `/absolute/path/to/music` below with the playback host's folder. Start each process in a separate terminal. Use a fresh runtime directory; the adapter refuses existing FIFO paths.

```sh
PYTHONPATH=backend .venv-dev/bin/python -m soundhub_api.engine --socket /tmp/soundhub-engine.sock --schema contracts/v1/schema.json --data-dir data --media-root /absolute/path/to/music --runtime-directory /tmp/soundhub-first-play
```

```sh
SOUNDHUB_MEDIA_ROOT=/absolute/path/to/music SOUNDHUB_ENGINE_SOCKET_PATH=/tmp/soundhub-engine.sock SOUNDHUB_DATA_DIR=data SOUNDHUB_SNAPCAST_JSONRPC_URL=http://127.0.0.1:1780/jsonrpc .venv-dev/bin/python -m soundhub_api
```

```sh
cd frontend
npm run dev
```

If port 5173 is occupied, add `SOUNDHUB_FRONTEND_ORIGIN=http://127.0.0.1:5174` to the API command and run `npm run dev -- --port 5174 --strictPort` instead. Open `http://127.0.0.1:5174`. The explicit origin replaces the default port-5173 allowance; restart only the API and frontend when changing it.

## Connect Snapserver and Android

Run the engine and foreground Snapserver as the same user for this test: the adapter creates a private mode-0700 directory and mode-0600 FIFO. An existing service account cannot read this path by default. Inspect the installed version before changing any existing service; no Raspberry service configuration has been changed.

The upstream [Snapserver configuration example](https://github.com/badaix/snapcast/blob/master/server/etc/snapserver.conf) documents a pipe source with `mode=read`. Use a separate configuration with the engine-owned FIFO and explicit input format:

```ini
[http]
bind_to_address = 127.0.0.1
port = 1780

[tcp-control]
enabled = false

[stream]
source = pipe:///tmp/soundhub-first-play/audio.pcm?name=SoundHub&mode=read&sampleformat=48000:16:2
```

Check the installed `snapserver --help` for its configuration option (commonly `snapserver --config /absolute/path/to/first-play.conf`) and launch it in the foreground after the engine creates the FIFO. The streaming listener must be reachable from the phone on the private LAN. Connect Android Snapclient to the host's LAN address and select the SoundHub stream if multiple streams exist. Start with low receiver volume.

## Refresh and play

Open the displayed Vite URL and press **Aggiorna libreria**. Wait for the scan to finish, then select a ready asset and use Play. The folder is read in place; SoundHub never copies or modifies originals. Upload is disabled. No 100 MB upload limit or 1 GB managed-storage quota applies to folder sources, and there is no fixed duration cutoff. Music decodes progressively into bounded read-ahead memory; the entire decoded track is not cached in RAM or on disk. Pause retains the current music cursor and bounded read-ahead; resume continues it. Stop clears playback. Scenes remain unfinished. A completed scan is not playback, and an applied command is not proof of sound at the phone.

Use **Nuova playlist**, then **Aggiungi** beside library tracks. Repeated tracks are allowed. The arrows and **Rimuovi** save entry order immediately; **Riproduci playlist** copies that order into the engine queue. Saved playlists survive restart. Editing or deleting a saved playlist leaves an already running queue independent. The player offers previous/next, a position slider, repeat off/track/playlist, shuffle and 0–10 second crossfade. Crossfade overlaps prepared tracks with linear complementary gains. Preparation can briefly show buffering; a failed source is reported and the player attempts the next eligible entry. Seek preserves pause. Runtime playback and options reset when the engine restarts.

Scans are explicit and cancellable; browser requests cannot select arbitrary filesystem paths. Missing files remain catalog entries, and existing managed imports remain available after migration. Symlinks are excluded. Metadata probing and decoding validation run outside the render loop; damage later in a file may end playback later. Decoder underruns emit silence and retain the source cursor until data is available. These software bounds do not establish target CPU capacity or long-duration stability.

Connect Snapserver before playing. A sustained output outage clears stale audio and leaves playback paused; recovery does not replay it. Use a fresh Play after transport recovery. Restarting the engine is idle while imported library definitions remain saved. Bytes already accepted by the kernel/Snapserver/client cannot be recalled.

## Hardware acceptance

When hardware testing becomes available, record host/OS, Snapserver version, Android model/version, client version, output connection, source file/duration, scan outcome, command outcome, receiver status and whether sound was heard. Exercise pause, resume, stop, engine restart and disconnect/reconnect. One audible phone does not establish multi-receiver synchronization, acceptable latency, long-duration stability or Raspberry capacity.
# Ambience and effects

Use audio you created or have permission to play. No third-party demo effects are bundled. To prepare a five-pad demonstration, place five short audio files (each no longer than ten seconds) and an optional ambience file under the configured media root, then refresh the library. The soundboard uses catalog asset IDs; the browser never supplies filesystem paths. Keep any attribution/license records with your source collection. Existing music files may also be used for ambience if permitted.

The first effect use prepares and caches bounded PCM outside rendering; this can take longer than later cached triggers. Music, ambience and effects have separate gain controls. `Pausa musica` retains music position; stopping music preserves ambience/effects. Stopping effects preserves the other groups. Stopping the atmosphere fades every group. Ambience repeats continuously until explicitly stopped.

At most eight effects and two ambience layers are active. A rejected extra trigger leaves existing sources running. Applied status reports engine execution; it does not verify speaker output. These controls have local software tests; no new listening trial or Raspberry performance result is implied.
