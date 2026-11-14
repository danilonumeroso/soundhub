# Running SoundHub as services on the Raspberry

Three systemd units run from the existing checkout in `~/soundhub` as the user that owns it (`pi`): `soundhub-engine` (audio engine and PCM FIFO), `soundhub-snapserver` (its own Snapserver, reading the FIFO) and `soundhub-api` (API plus the built web interface on one origin). They start at boot, restart on failure and log to journald. This is the pragmatic first deployment; the dedicated-account, versioned-release layout in [setup-raspberry.md](setup-raspberry.md) is still the later target.

## Install or update

1. On the Mac, build and copy the code. Nothing on the Pi is deleted and services are not touched:

   ```bash
   scripts/deploy-to-pi.sh            # or: scripts/deploy-to-pi.sh user@host
   ```

2. First time only, on the Pi (needs sudo). Stop any foreground demo first (Ctrl-C), because the ports are shared:

   ```bash
   ssh pi@raspberrypi.local
   sudo ~/soundhub/scripts/install-pi-services.sh
   ```

   The script copies the unit files and `/etc/soundhub/snapserver.conf`, creates `/etc/soundhub/soundhub.env` only if missing (check `SOUNDHUB_MEDIA_ROOT`), disables the distribution `snapserver.service`, then enables and starts the three units.

3. Later updates: run step 1, then `sudo systemctl restart soundhub-engine` (this also restarts Snapserver and the API).

## Use it

Open **http://raspberrypi.local:8000** from any device on the home network. Connect the Android Snapclient to the Pi on TCP 1704 as before.

**There is no authentication yet.** `/etc/soundhub/soundhub.env` sets `SOUNDHUB_HOST=0.0.0.0` and `SOUNDHUB_ALLOW_LAN=1`, so anyone who can reach the Pi (guests on the Wi-Fi included) can control playback. Cross-site browser requests are still rejected by the same-origin check. Never forward port 8000 on the router. For loopback-only access set `SOUNDHUB_HOST=127.0.0.1` and `SOUNDHUB_ALLOW_LAN=0`, run `sudo systemctl restart soundhub-api`, and use an SSH tunnel (`ssh -N -L 8000:127.0.0.1:8000 pi@raspberrypi.local`, then browse `http://127.0.0.1:8000`). An existing `/etc/soundhub/soundhub.env` is never overwritten, so add these two lines to it by hand if it was created earlier.

## Operate

```bash
systemctl status soundhub-engine soundhub-snapserver soundhub-api
journalctl -u soundhub-api -u soundhub-engine -u soundhub-snapserver -f
sudo systemctl restart soundhub-engine
```

Client volumes are kept by Snapserver in the service user's `~/.config/snapserver`.

## Optional: Spotify Connect (needs Spotify Premium)

Snapserver can expose the Pi as a Spotify Connect device through `librespot`, as a second stream next to SoundHub. Each group of receivers listens to one stream at a time, so Spotify is not mixed with the soundboard, and leveling and crossfade do not apply to it. Play and pause stay in the Spotify app.

1. Install a `librespot` binary on the Pi. It is not in the Debian 13 archive; the [Raspotify](https://github.com/dtcooper/raspotify) release `.deb` for arm64 ships `/usr/bin/librespot`. Download it from the releases page, inspect it, then `sudo apt install ./raspotify_*_arm64.deb` and `sudo systemctl disable --now raspotify` (only the binary is needed; Snapserver starts it).
2. Re-run `sudo ~/soundhub/scripts/install-pi-services.sh`. It appends the `librespot` source to `/etc/soundhub/snapserver.conf` when the binary exists, then restarts the services.
3. In the Spotify app choose the device **SoundHub**, and select the Spotify stream for the receiver group in a Snapcast client. SoundHub does not switch streams yet.

To remove it, delete the `source = librespot://` line from `/etc/soundhub/snapserver.conf` and restart `soundhub-snapserver`. Unofficial and untested here: librespot reimplements the Spotify protocol.

## Roll back

```bash
sudo ~/soundhub/scripts/install-pi-services.sh --uninstall
sudo systemctl enable --now snapserver     # optional: restore the distribution service
```

Uninstall removes only the three unit files. Data, music, `/etc/soundhub` and packages are kept. Do not run the foreground demo launcher while the services are active.

## Not verified

The units and scripts are checked for syntax only, not executed on a Pi. Boot behavior, restart recovery, FIFO reopening after a Snapserver restart and the `output_not_ready` intermittency still need a test on the target.
