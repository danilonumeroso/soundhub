# SoundHub

SoundHub is a local web controller for home audio. Its Italian interface lets you build playlists, mix music with looping backgrounds and short effects, and save the setup as a scene. A separate audio engine renders the mix and sends it to receivers through Snapcast.

## Playback and scenes

- **Music** — Play saved playlists, navigate the queue, seek, repeat, shuffle and crossfade between tracks.
- **Sottofondi** — Layer up to two looping backgrounds under the music. Pausing the music keeps the backgrounds and effects playing.
- **Effects** — Trigger short sounds from the soundboard. The mixer supports up to eight overlapping effect voices, with a ten-second limit per effect.
- **Scenes** — Save music, backgrounds, soundboard bindings and mix levels together. Switch scenes with a configurable fade. Live adjustments affect the running mix. You can explicitly save it as a new scene.

One hardware trial produced smooth audible playback according to the user. Raspberry Pi capacity, latency under load and scene transitions still need physical validation. See the [Raspberry listening checklist](docs/raspberry-demo.md#saved-scene-listening-checklist).

## Music-reactive WLED lights

Enable Audio Reactive on the WLED controller and configure its audio input (for example, a microphone near the speaker). Save a preset with an audio-reactive effect. Set `SOUNDHUB_WLED_URL=http://wled.local` and `SOUNDHUB_WLED_MUSIC_PRESET=1` in the API host’s environment or project `.env`, replacing the address and preset number with yours. Restart the API. Under **Scene → Luci WLED**, activate the preset or switch off the lights. WLED analyzes its own audio input and keeps running after the browser closes. The microphone also picks up other sounds in the room.

## Requirements

- Python 3.10 or newer; Python 3.12 is recommended for local development
- Node.js 20 or newer and npm

## Local development

Run setup from the repository root with an explicit supported interpreter. `python3` may resolve to macOS Python 3.9, which cannot run this backend. With pyenv, select an installed Python 3.12 first (for example, `PYENV_VERSION=3.12.12 python3.12`), or use its absolute executable path.

```sh
python3.12 -m venv .venv-dev &&
.venv-dev/bin/python -m pip install --upgrade pip setuptools wheel &&
.venv-dev/bin/python -m pip install -r contracts/requirements.txt -e './backend[dev]' &&
(cd frontend && npm install)
```

Upgrade packaging tools before the editable install: older pip versions cannot install this `pyproject.toml` project in editable mode. Dependency installation requires access to the Python and npm registries. The root `.venv-dev` leaves any existing `.venv` untouched. If `.venv-dev` already exists, check `.venv-dev/bin/python --version` before reusing it; it must use Python 3.10 or newer.

Copy `.env.example` to `.env` and adjust settings if needed. Start each process from the repository root in a separate terminal:

```sh
.venv-dev/bin/python -m soundhub_api
```

```sh
cd frontend
npm run dev
```

Open the Vite URL shown in the terminal. The development server forwards `/api` requests to the API at `127.0.0.1:8000`.

See [docs/setup-raspberry.md](docs/setup-raspberry.md) for the non-destructive Raspberry preflight and deployment decision notes.

For actual file playback, follow [first playback: local file to Android](docs/first-play.md), including FFmpeg/ffprobe, the PCM-enabled engine launch, shared data and media-root paths and a same-user Snapserver FIFO reader. Starting only the API/frontend does not start an audio engine or Snapserver. Configure `SOUNDHUB_MEDIA_ROOT` as the existing music folder on the playback host (default `~/Music/SoundHub`), then refresh the library from the UI. Browser upload is disabled. Existing managed imports remain available; folder sources have no upload-size or managed-library quota. Music uses bounded progressive decoding without copying the whole track into PCM.

## Checks and production frontend build

```sh
.venv-dev/bin/python -m pytest backend/tests scripts/tests
.venv-dev/bin/python scripts/check-contracts.py
```

```sh
cd frontend
npm run check
npm run build
```

The API health endpoint is `GET /api/v1/health`. Optional engine and receiver integrations are configured in `.env` with `SOUNDHUB_ENGINE_SOCKET_PATH` and `SOUNDHUB_SNAPCAST_JSONRPC_URL`. The Snapcast control URL must be loopback-only (for example `http://127.0.0.1:1780/jsonrpc`). The browser talks only to the SoundHub API. The unauthenticated control API is intended for same-origin loopback development; keep `SOUNDHUB_HOST=127.0.0.1` and do not expose it to a LAN or public network.

If frontend port 5173 is occupied, start the API with `SOUNDHUB_FRONTEND_ORIGIN=http://127.0.0.1:5174` and the frontend with `npm run dev -- --port 5174 --strictPort`, then open `http://127.0.0.1:5174`. The setting accepts one exact loopback HTTP origin, without a trailing slash; it replaces the default port-5173 allowance. Same-origin API requests remain allowed. Leave it unset or empty to preserve the default frontend on port 5173 with the API's hostname. For a Mac frontend connected to a Pi API, set this variable on the Pi API process.

`POST /api/v1/commands` accepts v1 coordinator commands for playback, effect triggers and mix changes. An `applied` result records the state change at an engine block boundary. Confirm audible output at the receiver. Receiver control readiness is separate from PCM transport readiness. A sustained transport failure discards stale playback; reconnect requires a fresh Play. Engine restart is idle; library metadata survives.

## Local data and configuration

Runtime media, databases, caches, local `.env` settings, and build output are excluded from Git. Keep secrets in `.env`; do not commit credentials, audio files, or generated data. `.env.example` contains development defaults only.

Dependency ranges in `backend/pyproject.toml` and `frontend/package.json` describe the scaffold's supported install range. The user's dependency installation succeeded; [implementation status](docs/implementation-status.md) records the tested versions, verification results and remaining integration gates. `frontend/package-lock.json` records the resolved frontend dependencies and should be retained; subsequent installs can use `npm ci`. Backend dependencies currently use ranges rather than a complete lock file.
