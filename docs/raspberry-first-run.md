# First Raspberry playback from the current Mac checkout

This is a foreground development test: API, engine and Snapserver run on the Pi; the UI runs on the Mac and reaches the Pi through SSH. It is not a complete self-hosted installation or automatic startup setup. No target installation or audible playback has been verified here.

## 1. Mac: inspect the target without changing it

```bash
cd /Users/danilo/Workspace/personal/soundhub
ssh pi@raspberrypi.local 'hostname; uname -a; cat /etc/os-release; python3 --version; df -h "$HOME"; free -h; systemctl status snapserver --no-pager; ss -ltn'
ssh pi@raspberrypi.local python3 - --storage-path / < scripts/raspberry-preflight.py
```

Confirm this is the intended Pi. If `.local` cannot resolve, replace `raspberrypi.local` in every command with the Pi's LAN IP. A missing Snapserver service is expected before installation. Review existing listeners and services before continuing.

Installation plan: use the distribution's Python/FFmpeg/Snapserver packages, a private virtual environment in `~/soundhub`, and foreground processes under `pi`. Preserve existing data/configuration. Only a newly installed Snapserver package's default service will be stopped and disabled, so it does not compete with the foreground test. An existing service is never stopped by these commands. This is the concrete first-test plan, separate from the eventual systemd deployment proposed in [setup-raspberry.md](setup-raspberry.md).

## 2. Mac: copy current files, including uncommitted changes

Stop any previous SoundHub test before syncing an existing checkout. Review the dry run, then run the second command. No destination deletion is requested. This copies source files over files with matching names; it preserves destination-only files, so an old divergent checkout may need a separate fresh directory instead.

```bash
cd /Users/danilo/Workspace/personal/soundhub
ssh pi@raspberrypi.local 'mkdir -p "$HOME/soundhub"'
rsync -avni --exclude='.git/' --exclude='.agents/' --exclude='.codex/' --exclude='.aws/' --exclude='.venv*/' --exclude='venv/' --exclude='node_modules/' --exclude='dist/' --exclude='coverage/' --exclude='data/' --exclude='.env' --exclude='.env.*' --exclude='*.pem' --exclude='*.key' --exclude='__pycache__/' --exclude='.*cache/' --exclude='*.egg-info/' --exclude='*.tsbuildinfo' --exclude='*.sqlite*' --exclude='*.db' --exclude='*.sock' --exclude='*.fifo' --exclude='*.log' ./ pi@raspberrypi.local:soundhub/
rsync -av --exclude='.git/' --exclude='.agents/' --exclude='.codex/' --exclude='.aws/' --exclude='.venv*/' --exclude='venv/' --exclude='node_modules/' --exclude='dist/' --exclude='coverage/' --exclude='data/' --exclude='.env' --exclude='.env.*' --exclude='*.pem' --exclude='*.key' --exclude='__pycache__/' --exclude='.*cache/' --exclude='*.egg-info/' --exclude='*.tsbuildinfo' --exclude='*.sqlite*' --exclude='*.db' --exclude='*.sock' --exclude='*.fifo' --exclude='*.log' ./ pi@raspberrypi.local:soundhub/
ssh pi@raspberrypi.local
```

## 3. Pi: install after reviewing preflight

The following block runs in a subshell: failures stop the block without closing your SSH session. It requires a Debian-family system with apt, Python >=3.10 and a native Snapserver candidate. It deliberately stops if those conditions are unmet; it does not choose an unverified third-party repository or source build.

```bash
(
set -eu
cd "$HOME/soundhub"
command -v apt-get >/dev/null
python3 -c 'import sys; assert sys.version_info >= (3,10), "Python >=3.10 required"'
dpkg --print-architecture
sudo apt-get update
apt-cache policy python3 python3-venv ffmpeg snapserver
for pkg in python3-venv ffmpeg snapserver; do
  candidate=$(LC_ALL=C apt-cache policy "$pkg" | awk '/Candidate:/ {print $2; exit}')
  test -n "$candidate" && test "$candidate" != '(none)' || { echo "No native candidate for $pkg; stop here"; exit 1; }
done
new_snapserver=1
if dpkg-query -W -f='${Status}' snapserver 2>/dev/null | grep -q 'install ok installed'; then
  new_snapserver=0
fi
sudo apt-get install --no-install-recommends python3-venv ffmpeg snapserver
if test "$new_snapserver" = 1; then
  sudo systemctl stop snapserver
  sudo systemctl disable snapserver
fi
ffmpeg -version
ffprobe -version
snapserver --version
snapserver --help
test ! -e .venv-pi || .venv-pi/bin/python -c 'import sys; assert sys.version_info >= (3,10)'
test -e .venv-pi || python3 -m venv .venv-pi
.venv-pi/bin/python -m pip install --upgrade pip setuptools wheel
.venv-pi/bin/python -m pip install -e ./backend
.venv-pi/bin/python -m soundhub_api.engine --help
)
```

Check `snapserver --help` includes `--config`. Inspect the installed example with `dpkg -L snapserver` and compare its HTTP, TCP control and pipe source options with the configuration below. The [upstream example](https://github.com/badaix/snapcast/blob/master/server/etc/snapserver.conf) documents these options, but it does not prove compatibility with an older installed package. If syntax differs, stop and use that package's documentation.

## 4. Pi terminal A: start the engine

Each Pi terminal must be a separate SSH session logged in as `pi`. A new private temporary directory avoids stale FIFO/socket collisions. Keep the printed path for terminals B and C.

```bash
cd "$HOME/soundhub"
SOUNDHUB_RUN=$(mktemp -d /tmp/soundhub-first-play.XXXXXX)
printf 'Runtime directory: %s\n' "$SOUNDHUB_RUN"
.venv-pi/bin/python -m soundhub_api.engine --socket "$SOUNDHUB_RUN/engine.sock" --schema contracts/v1/schema.json --data-dir "$HOME/soundhub/data" --runtime-directory "$SOUNDHUB_RUN"
```

## 5. Pi terminal B: start Snapserver

Paste the directory printed by terminal A when prompted. The configuration is written only inside that new runtime directory. Run Snapserver as `pi`, without sudo: the engine's directory/FIFO are private to that account.

```bash
(
set -eu
cd "$HOME/soundhub"
read -r -p 'Runtime directory from terminal A: ' SOUNDHUB_RUN
test -p "$SOUNDHUB_RUN/audio.pcm" && test -S "$SOUNDHUB_RUN/engine.sock" || { echo 'Wrong directory or engine not ready'; exit 1; }
listeners=$(ss -H -ltn '( sport = :1704 or sport = :1780 )')
test -z "$listeners" || { printf 'Ports already occupied; stop and inspect:\n%s\n' "$listeners"; exit 1; }
cat > "$SOUNDHUB_RUN/snapserver.conf" <<EOF
[http]
enabled = true
bind_to_address = 127.0.0.1
port = 1780
[tcp-control]
enabled = false
[stream]
source = pipe://$SOUNDHUB_RUN/audio.pcm?name=SoundHub&mode=read&sampleformat=48000:16:2
EOF
snapserver --config "$SOUNDHUB_RUN/snapserver.conf"
)
```

If 1704 or 1780 is already listening, stop before launching and inspect the owner; do not stop an unrelated service. Snapserver's startup logs must confirm successful listeners and the SoundHub pipe source. Its default stream listener should be reachable on TCP 1704 from the phone on the private LAN; HTTP control remains loopback-only and TCP control is disabled.

## 6. Pi terminal C: start the API

```bash
cd "$HOME/soundhub"
read -r -p 'Runtime directory from terminal A: ' SOUNDHUB_RUN
SOUNDHUB_ENVIRONMENT=production SOUNDHUB_HOST=127.0.0.1 SOUNDHUB_PORT=8000 SOUNDHUB_ENGINE_SOCKET_PATH="$SOUNDHUB_RUN/engine.sock" SOUNDHUB_DATA_DIR="$HOME/soundhub/data" SOUNDHUB_SNAPCAST_JSONRPC_URL=http://127.0.0.1:1780/jsonrpc .venv-pi/bin/python -m soundhub_api
```

## 7. Mac: tunnel and frontend

Keep this SSH tunnel running in a separate Mac terminal. Port 8000 must be free on the Mac; stop any earlier local SoundHub API before opening it.

```bash
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:8000:127.0.0.1:8000 pi@raspberrypi.local
```

In another Mac terminal (Node >=20 and npm required):

```bash
cd /Users/danilo/Workspace/personal/soundhub/frontend
node --version
npm ci
npm run dev -- --port 5173 --strictPort
```

Open **http://127.0.0.1:5173** on the Mac. The UI's existing `/api` proxy reaches the Pi API through the tunnel. Do not use the Pi's LAN address for this unauthenticated controller. Optional Mac check: `curl --fail http://127.0.0.1:8000/api/v1/health`.

If Mac port 5173 belongs to another application, leave that application running. Use `npm run dev -- --port 5174 --strictPort` and open **http://127.0.0.1:5174**. On Pi terminal C, stop only the API with Ctrl-C and repeat step 6 with `SOUNDHUB_FRONTEND_ORIGIN=http://127.0.0.1:5174` added before `.venv-pi/bin/python`. Enter the same runtime directory still used by terminals A and B. Keep the engine, Snapserver and tunnel running. This exact origin replaces the default port-5173 allowance; it has no trailing slash. If updating existing Pi code for this setting, copy only `backend/soundhub_api/config.py` and `backend/soundhub_api/main.py` into the corresponding `~/soundhub/backend/soundhub_api/` directory before restarting the API; preserve `.env` and `data/`.

## 8. Android and shutdown

Connect a compatible Android Snapclient to the Pi LAN IP (`hostname -I` on the Pi), TCP 1704. Use the same private LAN; guest Wi-Fi isolation can block the connection. Do not configure router forwarding. Configure the same `SOUNDHUB_MEDIA_ROOT` folder on the Pi API and `--media-root` on the engine, or use the [one-terminal launcher](raspberry-demo.md) to pass both together. Start with low phone volume, select SoundHub, then press **Aggiorna libreria** in the Mac UI, wait for a ready track and press Play. Original music stays in place; browser upload is disabled. Folder sources have no upload-size or managed-storage quota. Pause, Resume, Stop and audible output remain separate hardware observations; scan/command success alone does not establish audible playback or synchronization.

To stop, press Ctrl-C in the frontend, tunnel, API, Snapserver and engine terminals. Keep `~/soundhub/data`. For a restart, create a new runtime directory and repeat steps 4–7. No SoundHub boot service is created. Before a later sync/update, stop these processes and preserve data/configuration; for SQLite backups, stop all writers first or use SQLite's backup API. Do not delete runtime paths while processes still use them.
