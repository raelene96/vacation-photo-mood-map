#!/usr/bin/env bash
# First-time setup on Ubuntu: bash deploy/install.sh https://travelmoodmap.com
# Safe to run again. It keeps your database, photos and secret key.
set -euo pipefail
url="${1:?Add the site address, like: bash deploy/install.sh https://travelmoodmap.com}"
[[ "$url" == https://* ]] || { echo "The address must start with https://"; exit 1; }
[ "$(id -u)" -ne 0 ] || { echo "Run this as your normal user, without sudo."; exit 1; }
[ "$(ps -p 1 -o comm=)" = systemd ] || { echo "Turn on systemd first. See docs/DEPLOY.md, step 1."; exit 1; }
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"

touch backend/.env
chmod 600 backend/.env
python3 - "$url" <<'PY'
import pathlib, re, secrets, sys

path = pathlib.Path("backend/.env")
text = path.read_text()
url = sys.argv[1].rstrip("/")


def put(name, value):
    global text
    line = f"{name}={value}"
    pattern = re.compile(rf"^{name}=.*$", re.M)
    text = pattern.sub(lambda _: line, text) if pattern.search(text) else text.rstrip("\n") + f"\n{line}\n"


key = re.search(r"^SECRET_KEY=(.*)$", text, re.M)
if len((key.group(1) if key else "").strip().strip("\"'")) < 32:
    put("SECRET_KEY", secrets.token_hex(32))
put("APP_URL", url)
put("ALLOWED_ORIGINS", url)
put("BEHIND_CLOUDFLARE", "true")
path.write_text(text.lstrip("\n"))
PY

bash deploy/build.sh
for unit in moodmap.service moodmap-backup.service moodmap-backup.timer; do
  sed -e "s|@USER@|$(id -un)|g" -e "s|@DIR@|$root|g" "deploy/$unit" | sudo tee "/etc/systemd/system/$unit" >/dev/null
done
sudo systemctl daemon-reload
sudo systemctl enable moodmap.service
sudo systemctl enable --now moodmap-backup.timer
sudo systemctl restart moodmap.service
bash deploy/wait.sh
