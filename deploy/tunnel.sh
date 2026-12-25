#!/usr/bin/env bash
# Connects this computer to Cloudflare: bash deploy/tunnel.sh travelmoodmap.com
# Add the domain to your Cloudflare account and install cloudflared first (docs/DEPLOY.md).
set -euo pipefail
host="${1:?Add the domain, like: bash deploy/tunnel.sh travelmoodmap.com}"
name=moodmap
folder="$HOME/.cloudflared"
if [ ! -f "$folder/cert.pem" ]; then
  echo "Open the link below in your browser, sign in to Cloudflare and pick $host."
  cloudflared tunnel login
fi
find_id() {
  cloudflared tunnel list --name "$name" --output json |
    python3 -c 'import json, sys; print(next((t["id"] for t in json.load(sys.stdin) or []), ""))'
}
id="$(find_id)"
if [ -z "$id" ]; then
  cloudflared tunnel create "$name"
  id="$(find_id)"
fi
[ -f "$folder/$id.json" ] || { echo "The key for tunnel $name isn't on this computer. Delete that tunnel in Cloudflare, then run this again."; exit 1; }
cat > "$folder/config.yml" <<YML
tunnel: $id
credentials-file: $folder/$id.json
ingress:
  - hostname: $host
    service: http://127.0.0.1:8000
  - service: http_status:404
YML
cloudflared --config "$folder/config.yml" tunnel ingress validate
# If this stops because a record already exists, delete the old A or CNAME record for the
# domain under DNS in Cloudflare, then run this again.
cloudflared tunnel route dns "$id" "$host"
if [ -f /etc/systemd/system/cloudflared.service ]; then
  sudo install -m 600 "$folder/config.yml" /etc/cloudflared/config.yml
else
  sudo cloudflared --config "$folder/config.yml" service install
fi
sudo systemctl enable cloudflared
sudo systemctl restart cloudflared
echo "Connected. Open https://$host"
