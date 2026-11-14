#!/usr/bin/env bash
# Install (or remove) the SoundHub systemd services on the Raspberry.
# Run ON THE PI from the synced checkout:  sudo scripts/install-pi-services.sh [--uninstall]
# Installs three units that run as the checkout owner; it never deletes data, music or packages.
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "Run with sudo: sudo $0 $*" >&2
  exit 1
fi

APPDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_USER="${SOUNDHUB_SERVICE_USER:-$(stat -c %U "$APPDIR")}"
UNITS=(soundhub-engine soundhub-snapserver soundhub-api)

if [ "${1:-}" = "--uninstall" ]; then
  for unit in "${UNITS[@]}"; do
    systemctl disable --now "$unit.service" 2>/dev/null || true
    rm -f "/etc/systemd/system/$unit.service"
  done
  systemctl daemon-reload
  echo "SoundHub services removed. Data, music, /etc/soundhub and the system snapserver state were left untouched."
  echo "To bring back the distribution Snapserver:  sudo systemctl enable --now snapserver"
  exit 0
fi

[ -x "$APPDIR/.venv-pi/bin/python" ] || { echo "Missing $APPDIR/.venv-pi; complete docs/raspberry-first-run.md first." >&2; exit 1; }
[ -f "$APPDIR/frontend/dist/index.html" ] || { echo "Missing $APPDIR/frontend/dist; run scripts/deploy-to-pi.sh from the Mac." >&2; exit 1; }
command -v snapserver >/dev/null || { echo "snapserver is not installed." >&2; exit 1; }

install -d -m 0755 /etc/soundhub
install -m 0644 "$APPDIR/deploy/snapserver.conf" /etc/soundhub/snapserver.conf
# Optional Spotify Connect stream, only when a librespot binary is installed (see docs/pi-services.md).
if LIBRESPOT="$(command -v librespot 2>/dev/null)"; then
  echo "source = librespot://$LIBRESPOT?name=Spotify&devicename=SoundHub" >> /etc/soundhub/snapserver.conf
  echo "Added the Spotify Connect stream (device name: SoundHub)."
fi
if [ ! -e /etc/soundhub/soundhub.env ]; then
  install -m 0644 "$APPDIR/deploy/soundhub.env.example" /etc/soundhub/soundhub.env
  echo "Created /etc/soundhub/soundhub.env: check SOUNDHUB_MEDIA_ROOT."
else
  echo "Kept existing /etc/soundhub/soundhub.env."
fi

# Free the distribution Snapserver's ports (TCP 1704) and stop it from starting at boot.
if systemctl list-unit-files snapserver.service >/dev/null 2>&1 && systemctl is-enabled --quiet snapserver 2>/dev/null; then
  systemctl disable --now snapserver
  echo "Disabled the distribution snapserver.service (re-enable with: sudo systemctl enable --now snapserver)."
fi

for unit in "${UNITS[@]}"; do
  sed -e "s#@USER@#$RUN_USER#g" -e "s#@APPDIR@#$APPDIR#g" "$APPDIR/deploy/systemd/$unit.service" > "/etc/systemd/system/$unit.service"
  chmod 0644 "/etc/systemd/system/$unit.service"
done
systemctl daemon-reload
systemctl enable soundhub-engine.service soundhub-snapserver.service soundhub-api.service
# Restarting the engine restarts Snapserver and the API through PartOf=.
systemctl restart soundhub-engine.service
systemctl start soundhub-snapserver.service soundhub-api.service

echo
systemctl --no-pager --lines=0 status soundhub-engine soundhub-snapserver soundhub-api || true
echo
echo "Open the UI from any device on the network:  http://$(hostname).local:8000"
echo "(no authentication yet; set SOUNDHUB_HOST=127.0.0.1 and SOUNDHUB_ALLOW_LAN=0 in /etc/soundhub/soundhub.env for loopback-only)"
echo "Logs: journalctl -u soundhub-api -u soundhub-engine -u soundhub-snapserver -f"
