#!/bin/bash
# Run once from the existing Dibble checkout on a systemd host.
set -euo pipefail
umask 077
test "$(id -u)" = 0 || { echo "Run with sudo bash deploy/install.sh"; exit 1; }
cd "$(dirname "$0")/.."
test -s .env && test -s compose.yaml || { echo "Missing .env or compose.yaml"; exit 1; }
command -v git >/dev/null
python=/usr/bin/python3
if ! test -x "$python"; then python=/usr/libexec/platform-python; fi
"$python" -c 'import sys; assert sys.version_info >= (3, 6)'
cid=$(docker compose -p dibble -f compose.yaml ps -q desk)
test -n "$cid" && test "$(docker inspect -f '{{.State.Health.Status}}' "$cid")" = healthy || {
    echo "Expected a healthy existing dibble desk container"; exit 1;
}
volume=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' "$cid")
test "$volume" = dibble_reviews || { echo "Unexpected data volume. Stopping."; exit 1; }
state=/var/lib/dibble-deploy
install -d -m 700 "$state"
install -m 600 deploy/update.py compose.yaml "$state/"
# Reuse the existing server-only environment, including later credential rotations.
ln -sfn "$PWD/.env" "$state/.env"
cat >/etc/systemd/system/dibble-deploy.service <<UNIT
[Unit]
Description=Deploy verified Dibble main
After=network-online.target docker.service
Requires=docker.service

[Service]
Type=oneshot
WorkingDirectory=$state
ExecStart=$python -I $state/update.py
TimeoutStartSec=45min
UMask=0077
PrivateTmp=true
Environment=GIT_TERMINAL_PROMPT=0
UNIT
cat >/etc/systemd/system/dibble-deploy.timer <<'UNIT'
[Unit]
Description=Check for verified Dibble releases

[Timer]
OnBootSec=90s
OnUnitInactiveSec=2min
AccuracySec=10s

[Install]
WantedBy=timers.target
UNIT
chmod 644 /etc/systemd/system/dibble-deploy.{service,timer}
systemctl daemon-reload
systemctl enable --now dibble-deploy.timer
systemctl start dibble-deploy.service
journalctl -u dibble-deploy.service -n 8 --no-pager
