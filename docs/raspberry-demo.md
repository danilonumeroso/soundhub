# One-terminal Raspberry playback test

Complete dependency installation in [raspberry-first-run.md](raspberry-first-run.md) once. Stop the old manually started SoundHub engine, API, Snapserver and tunnel sessions with Ctrl-C once. Leave unrelated applications on port 5173 alone.

From the Mac checkout, sync the new launcher and updated backend code to the already installed Pi:

```bash
rsync -av --exclude '__pycache__' --exclude '*.pyc' --exclude '.pytest_cache' --relative scripts/run-raspberry-demo.py backend/ pi@raspberrypi.local:soundhub/
python3 scripts/run-raspberry-demo.py --media-root /home/pi/Music/SoundHub
```

For a fresh source copy use the full rsync instructions in the installation guide first. Install frontend dependencies once with `cd frontend && npm ci` if needed.

After `Pi playback stack ready`, open **http://127.0.0.1:5174**. Connect Android Snapclient to the Pi LAN address, TCP 1704. Press **Aggiorna libreria**, wait for the scan to finish, select a ready track and press Play. Press Ctrl-C in this single terminal to stop the demo. No sudo, installation, service changes or automatic synchronization occurs.

`--media-root` names a folder already on the Pi, not a Mac folder. Replace the example with its actual absolute path. SoundHub reads files in place and stores only its own catalog in `data`; it does not copy, rename, tag, move or delete original music. Web upload is disabled. With no option, the Pi's `SOUNDHUB_MEDIA_ROOT` configuration or default `~/Music/SoundHub` applies. The launcher forwards an explicit root to both engine and API; local Mac environment settings are not automatically inherited by SSH. A refresh is explicit, cancellable and runs outside playback. Existing imported assets remain in the catalog.

Defaults: SSH `pi@raspberrypi.local`, remote directory `soundhub` relative to remote home, local API tunnel 8000, frontend 5174. Customize with `SOUNDHUB_DEMO_TARGET=user@host`, `SOUNDHUB_DEMO_DIRECTORY=/absolute/path`, and `SOUNDHUB_DEMO_UI_PORT=5175`. UI binds only to Mac loopback. Port 8000 remains fixed because the frontend proxy uses it.

The launcher authenticates SSH in your terminal first, so password, key passphrase and host confirmation prompts remain interactive. It reuses that connection for the demo and closes it on shutdown. If authentication is rejected at this initial step, check `ssh pi@raspberrypi.local` with the same user and host. Passwords are never stored by the launcher.

Occupied ports cause a stop; existing listeners are never killed. Every child has its own process group and runs as the SSH user, including Snapserver. Logs remain under `~/soundhub/data/demo-logs/<run>/` on the Pi. Runtime FIFO/socket/config files are removed after its processes stop; catalog, existing imports and original music remain. Closing SSH sends EOF to the supervisor, which stops its children. A broken network may delay cleanup until SSH detects the disconnect. Hardware playback and installed Snapserver compatibility remain separate acceptance gates.

## Saved-scene listening checklist

After syncing the completed increment with the code-only command above, use the existing Pi media folder. Do not sync music into the checkout or add `rsync --delete`. Stop the demo before making a backup of its catalog if desired; check the configured database path rather than assuming a filename. The application applies additive migrations on startup.

Use two scenes with clearly distinguishable test tracks and ambience. Record Pi model/RAM, OS, Snapserver/client versions, output device and scene contents with the results.

1. Save both scenes, reload the browser and confirm their definitions and ordered references survive. Activate the first and listen for its music, ambience and soundboard.
2. Change live mix controls. Confirm the unsaved marker appears and the saved definition remains unchanged. Explicitly save the runtime as a new scene, reload and verify persistence.
3. Switch scenes with a nonzero transition. Listen for outgoing and incoming fades, clicks, silence gaps and overload. Repeat with two ambience layers on both scenes and while music is crossfading. An applied command establishes engine execution; listening checks the physical output separately.
4. Use a disposable test copy outside the original music folder to test unavailable media after refresh. Confirm a visible error and uninterrupted prior scene. Never move, rename or delete original music to create this case.
5. Request two scenes quickly. Confirm the last request wins and an earlier cold preparation never applies later. Start a cold activation and immediately stop the session; wait and confirm no delayed playback.
6. Verify music stop preserves ambience, effect stop preserves music/ambience, and session stop silences every group. Restart: definitions must remain and runtime playback must start idle.
7. During repeated transitions, observe CPU/RAM, decoder processes and temperature using read-only tools such as `top`, `ps` and `vcgencmd measure_temp` where installed. Record peak values and audible dropouts; software bounds do not establish Pi capacity.

This is an acceptance procedure, not evidence of tests already executed. Static checks and API acknowledgments do not close physical listening gates.
