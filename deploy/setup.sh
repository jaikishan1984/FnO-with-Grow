#!/usr/bin/env bash
# One-time setup AND update for the Nifty Options Desk on a free Google Cloud e2-micro VM (Debian).
# Run it on the VM (SSH button in the Google Cloud console):
#   curl -fsSL https://raw.githubusercontent.com/jaikishan1984/FnO-with-Grow/main/deploy/setup.sh -o setup.sh && bash setup.sh
# Re-run the same command any time to update to the latest code. Your data and Groww login are kept.
set -euo pipefail
REPO=https://github.com/jaikishan1984/FnO-with-Grow.git
APP=/opt/desk            # code (from GitHub)
DATA=/opt/desk-data      # journal, reports, pulse samples, Groww token, desk password: never in GitHub

echo "== packages (Docker, Caddy for HTTPS, git)"
sudo apt-get update -qq
sudo apt-get install -y -qq docker.io caddy git curl >/dev/null

if ! swapon --show | grep -q /swapfile; then   # e2-micro has 1 GB RAM: add 1 GB swap for the image build
  echo "== swap"
  sudo fallocate -l 1G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile >/dev/null && sudo swapon /swapfile
  echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi

echo "== code"
if [ -d "$APP/.git" ]; then sudo git -C "$APP" pull -q; else sudo git clone -q "$REPO" "$APP"; fi
sudo mkdir -p "$DATA/data" "$DATA/secrets"

if [ ! -f "$DATA/env" ]; then
  echo "== desk password (you'll type it on your phone/laptop to open the desk; at least 10 characters)"
  while true; do
    read -rsp "New desk password: " P1; echo
    read -rsp "Same again: " P2; echo
    [ "$P1" = "$P2" ] && [ ${#P1} -ge 10 ] && break
    echo "They didn't match or it's shorter than 10 characters. Try again."
  done
  printf 'DESK_PASSWORD=%s\n' "$P1" | sudo tee "$DATA/env" >/dev/null
  sudo chmod 600 "$DATA/env"
fi

echo "== HTTPS address"
IP=$(curl -fs -H "Metadata-Flavor: Google" \
  http://metadata.google.internal/computeMetadata/v1/instance/network-interfaces/0/access-configs/0/external-ip \
  || curl -fs https://api.ipify.org)   # second one: any other cloud (e.g. Oracle)
HOST="${IP//./-}.sslip.io"     # free name that points at this VM, so Caddy can get a real HTTPS certificate
printf '%s {\n\tencode gzip\n\treverse_proxy 127.0.0.1:8000\n}\n' "$HOST" | sudo tee /etc/caddy/Caddyfile >/dev/null
sudo systemctl enable -q --now caddy && sudo systemctl reload caddy

echo "== build and start the desk"
sudo docker build -q -t desk "$APP" >/dev/null
sudo docker rm -f desk >/dev/null 2>&1 || true
sudo docker run -d --name desk --restart unless-stopped --network host --env-file "$DATA/env" \
  -v "$DATA/data:/app/data" -v "$DATA/secrets:/app/.secrets" desk >/dev/null

echo "== checking"
for i in $(seq 1 30); do curl -fs http://127.0.0.1:8000/healthz >/dev/null && break; sleep 2; done
curl -fs http://127.0.0.1:8000/healthz >/dev/null && echo "desk is running" || { echo "desk did not start:"; sudo docker logs --tail 40 desk; exit 1; }
curl -fs -o /dev/null https://mcp.groww.in/.well-known/oauth-protected-resource 2>/dev/null \
  && echo "Groww is reachable from this server" || echo "WARNING: could not reach mcp.groww.in from this server"
echo
echo "Open the desk:  https://$HOST"
echo "(first visit can take ~30 s while the HTTPS certificate is issued)"
