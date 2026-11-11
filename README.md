# SoundHub

SoundHub is a local web controller for a shared home audio atmosphere. The current playback slice indexes an existing music folder without copying or changing its files, and connects a persistent library and Italian Play/Pause/Resume/Stop controls to a separate PCM engine and replaceable output port. Snapcast is the first distribution adapter; the user reported one smooth audible hardware trial, with broader hardware acceptance still open.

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

For actual file playback, follow [first playback: local file to Android](docs/first-play.md), including FFmpeg/ffprobe, the PCM-enabled engine launch, shared data and media-root paths and a same-user Snapserver FIFO reader. Starting only the API/frontend does not start an audio engine or Snapserver. Configure `SOUNDHUB_MEDIA_ROOT` as the existing music folder on the playback host (default `~/Music/SoundHub`), then refresh the library from the UI. Browser upload is disabled. Existing managed imports remain available; folder sources have no upload-size or managed-library quota. Music uses bounded progressive decoding without copying the whole track into PCM. Saved playlists, queue navigation, seeking, repeat, shuffle and overlap crossfade are available in the player. Scenes and broader hardware acceptance remain outside this slice.

## Checks and production frontend build

```sh
.venv-dev/bin/python -m pytest backend/tests
.venv-dev/bin/python scripts/check-contracts.py
```

```sh
cd frontend
npm run check
npm run build
```

The API health endpoint is `GET /api/v1/health`. Optional engine and receiver integrations are configured in `.env` with `SOUNDHUB_ENGINE_SOCKET_PATH` and `SOUNDHUB_SNAPCAST_JSONRPC_URL`. The Snapcast control URL must be loopback-only (for example `http://127.0.0.1:1780/jsonrpc`). The browser talks only to the SoundHub API. The unauthenticated control API is intended for same-origin loopback development; keep `SOUNDHUB_HOST=127.0.0.1` and do not expose it to a LAN or public network.

If frontend port 5173 is occupied, start the API with `SOUNDHUB_FRONTEND_ORIGIN=http://127.0.0.1:5174` and the frontend with `npm run dev -- --port 5174 --strictPort`, then open `http://127.0.0.1:5174`. The setting accepts one exact loopback HTTP origin, without a trailing slash; it replaces the default port-5173 allowance. Same-origin API requests remain allowed. Leave it unset or empty to preserve the default frontend on port 5173 with the API's hostname. For a Mac frontend connected to a Pi API, set this variable on the Pi API process.

`POST /api/v1/commands` uses the v1 coordinator command envelope, extended with `play_asset` for one ready library asset. Effect triggers remain unavailable. `applied` means a state change at an engine block boundary, never confirmed audible output. Receiver control readiness is separate from PCM transport readiness. A sustained transport failure discards stale playback; reconnect requires a fresh Play. Engine restart is idle; library metadata survives.

## Local data and configuration

Runtime media, databases, caches, local `.env` settings, and build output are excluded from Git. Keep secrets in `.env`; do not commit credentials, audio files, or generated data. `.env.example` contains development defaults only.

Dependency ranges in `backend/pyproject.toml` and `frontend/package.json` describe the scaffold's supported install range. The user's dependency installation succeeded; [implementation status](docs/implementation-status.md) records the tested versions, verification results and remaining integration gates. `frontend/package-lock.json` records the resolved frontend dependencies and should be retained; subsequent installs can use `npm ci`. Backend dependencies currently use ranges rather than a complete lock file.
