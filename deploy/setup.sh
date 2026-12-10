#!/usr/bin/env bash
# One-time setup AND update for the Nifty Options Desk on a Linux server (Ubuntu / Debian):
# Oracle Cloud Always Free (Mumbai, guide: deploy/ORACLE.md), Google Cloud e2-micro, or any VPS.
# Run it on the server over SSH:
#   curl -fsSL https://raw.githubusercontent.com/jaikishan1984/FnO-with-Grow/main/deploy/setup.sh -o setup.sh && bash setup.sh
# Re-run the same command any time to update to the latest code. Your data and Groww login are kept.
set -euo pipefail
REPO=https://github.com/jaikishan1984/FnO-with-Grow.git
APP=/opt/desk            # code (from GitHub)
DATA=/opt/desk-data      # journal, reports, pulse samples, Groww token, desk password: never in GitHub

echo "== packages (Docker, Caddy for HTTPS, git)"
sudo apt-get update -qq
sudo apt-get install -y -qq docker.io caddy git curl >/dev/null

MEM_MB=$(awk '/MemTotal/{print int($2/1024)}' /proc/meminfo)
if [ "$MEM_MB" -lt 2048 ] && ! swapon --show | grep -q /swapfile; then   # 1 GB machines: add 1 GB swap for the image build
  echo "== swap"
  sudo fallocate -l 1G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile >/dev/null && sudo swapon /swapfile
  echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi

echo "== code"
if [ -d "$APP/.git" ]; then sudo git -C "$APP" pull -q; else sudo git clone -q "$REPO" "$APP"; fi
sudo mkdir -p "$DATA/data" "$DATA/secrets"

if [ ! -f "$DATA/env" ]; then   # hosted mode on (gzip, copy-paste Groww login); logins are users (below)
  echo "DESK_HOSTED=1" | sudo tee "$DATA/env" >/dev/null
  sudo chmod 600 "$DATA/env"
fi

# Oracle's Ubuntu images block every incoming port except SSH in the server's own firewall (iptables), on top of the
# cloud firewall ("security list"). Open 80 (certificate check) and 443 (the desk) before the REJECT rule, and keep it.
if sudo iptables -S INPUT 2>/dev/null | grep -q -- "-j REJECT"; then
  echo "== opening ports 80 and 443 in the server firewall"
  for PORT in 443 80; do
    if ! sudo iptables -C INPUT -p tcp -m state --state NEW --dport "$PORT" -j ACCEPT 2>/dev/null; then
      LINE=$(sudo iptables -L INPUT --line-numbers -n | awk '/REJECT/{print $1; exit}')
      sudo iptables -I INPUT "$LINE" -p tcp -m state --state NEW --dport "$PORT" -j ACCEPT
    fi
  done
  if command -v netfilter-persistent >/dev/null; then sudo netfilter-persistent save >/dev/null 2>&1 || true
  else sudo sh -c 'iptables-save > /etc/iptables/rules.v4' 2>/dev/null || true; fi
fi

echo "== HTTPS address"
IP=$(curl -fs -H "Metadata-Flavor: Google" \
  http://metadata.google.internal/computeMetadata/v1/instance/network-interfaces/0/access-configs/0/external-ip \
  2>/dev/null || curl -fs https://api.ipify.org)   # second one: any other cloud (Oracle, AWS, DigitalOcean …)
HOST="${IP//./-}.sslip.io"     # free name that points at this VM, so Caddy can get a real HTTPS certificate
printf '%s {\n\tencode gzip\n\treverse_proxy 127.0.0.1:8000\n}\n' "$HOST" | sudo tee /etc/caddy/Caddyfile >/dev/null
sudo systemctl enable -q --now caddy && sudo systemctl reload caddy

echo "== build and start the desk"
sudo docker build -q -t desk "$APP" >/dev/null
sudo docker rm -f desk >/dev/null 2>&1 || true
sudo docker run -d --name desk --restart unless-stopped --network host --env-file "$DATA/env" \
  -v "$DATA/data:/app/data" -v "$DATA/secrets:/app/.secrets" desk >/dev/null

if [ ! -f "$DATA/secrets/users.json" ]; then
  echo "== your admin login (username + password; add up to 2 more users later on the Users page, each with their own Groww)"
  read -rp "Admin username: " ADMIN_USER
  sudo docker run --rm -it -v "$DATA/secrets:/app/.secrets" desk python -m app.users add "$ADMIN_USER" --admin
  sudo docker restart desk >/dev/null
fi

echo "== checking"
for i in $(seq 1 30); do curl -fs http://127.0.0.1:8000/healthz >/dev/null && break; sleep 2; done
curl -fs http://127.0.0.1:8000/healthz >/dev/null && echo "desk is running" || { echo "desk did not start:"; sudo docker logs --tail 40 desk; exit 1; }
curl -fs -o /dev/null https://mcp.groww.in/.well-known/oauth-protected-resource 2>/dev/null \
  && echo "Groww is reachable from this server" || echo "WARNING: could not reach mcp.groww.in from this server"
echo
echo "Open the desk:  https://$HOST"
echo "This server's public IP (register it on Groww's API Keys page for live orders later): $IP"
echo "(first visit can take ~30 s while the HTTPS certificate is issued)"
