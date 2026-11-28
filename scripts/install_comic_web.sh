#!/usr/bin/env bash
# Run the comic web server now and after every reboot, as a systemd user service.
#   bash scripts/install_comic_web.sh      (safe to run again; run it as your own user, not root)
# It runs the project's existing .venv directly, so starting it never installs or removes packages
# (a plain `uv sync` on a display Pi can remove hand-installed screen libraries).
set -euo pipefail
[ "$(id -u)" -ne 0 ] || { echo "Run this as your own user, not root." >&2; exit 1; }
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
python="$repo/.venv/bin/python"
[ -x "$python" ] || { echo "No $python. Set up the project's Python environment first." >&2; exit 1; }
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
unit="$HOME/.config/systemd/user/comic_web.service"

mkdir -p "$(dirname "$unit")"
cat > "$unit" <<UNIT
[Unit]
Description=MLB Display Comic Web Server
# keep retrying: a slow or failed start must not leave the server off until the next reboot
StartLimitIntervalSec=0

[Service]
Type=simple
WorkingDirectory=$repo
ExecStart="$python" src/comic_web.py
Restart=always
RestartSec=10

[Install]
WantedBy=default.target
UNIT

systemctl --user daemon-reload
systemctl --user enable comic_web
systemctl --user restart comic_web

# lingering starts user services at boot, without anyone logging in
user="$(id -un)"
if [ "$(loginctl show-user "$user" -p Linger --value 2>/dev/null)" != "yes" ]; then
    loginctl enable-linger "$user" 2>/dev/null || sudo loginctl enable-linger "$user"
fi
echo "comic_web: $(systemctl --user is-enabled comic_web), linger: $(loginctl show-user "$user" -p Linger --value)"
echo "It listens on comic_server_port from config/config.yaml (8081 by default)."
