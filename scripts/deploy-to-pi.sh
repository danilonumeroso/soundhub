#!/usr/bin/env bash
# Build the frontend on the Mac and copy code to the Pi. Services are not touched.
# Usage: scripts/deploy-to-pi.sh [user@host]      (default pi@raspberrypi.local)
# Then on the Pi:  sudo ~/soundhub/scripts/install-pi-services.sh      (first time)
#                  sudo systemctl restart soundhub-engine              (after later updates)
set -euo pipefail

TARGET="${1:-pi@raspberrypi.local}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

(cd frontend && npm run build)

ssh "$TARGET" 'mkdir -p "$HOME/soundhub"'
# No --delete: nothing on the Pi is removed, and data/, .env and virtualenvs are never overwritten.
rsync -av \
  --exclude='.git/' --exclude='.agents/' --exclude='.codex/' --exclude='.aws/' --exclude='.venv*/' --exclude='venv/' \
  --exclude='node_modules/' --exclude='coverage/' --exclude='data/' --exclude='.env' --exclude='.env.*' \
  --exclude='*.pem' --exclude='*.key' --exclude='__pycache__/' --exclude='.*cache/' --exclude='*.egg-info/' \
  --exclude='*.tsbuildinfo' --exclude='*.sqlite*' --exclude='*.db' --exclude='*.sock' --exclude='*.fifo' --exclude='*.log' \
  --exclude='.design-tmp/' --exclude='sounds/' \
  ./ "$TARGET":soundhub/
echo "Deployed to $TARGET:soundhub (frontend/dist included)."
