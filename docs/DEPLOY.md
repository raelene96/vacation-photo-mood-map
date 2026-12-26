# Put travelmoodmap.com online

The site runs on your Windows PC inside Ubuntu (WSL). Python serves the Angular site and the API together, and PostgreSQL stays where it is. Cloudflare Tunnel makes an outgoing connection, so you don't open any router ports.

The site is online only while the PC is on, awake and signed in.

## 1. Keep Ubuntu running

Services inside WSL [don't keep it open by themselves](https://learn.microsoft.com/en-us/windows/wsl/systemd). In PowerShell, opened as administrator:

```powershell
wsl --update
wsl -l -v
notepad "$env:USERPROFILE\.wslconfig"
```

Put this in the file and save it. The [idle setting](https://swaw.com/p/wsl-guide/) needs WSL 2.5.4 or newer.

```ini
[general]
instanceIdleTimeout=-1

[wsl2]
vmIdleTimeout=-1
```

Start Ubuntu whenever you sign in to Windows. Use the name that `wsl -l -v` showed if yours isn't `Ubuntu`:

```powershell
schtasks /Create /TN "Travel Mood Map" /SC ONLOGON /TR "wsl.exe -d Ubuntu --exec true"
wsl --shutdown
```

In Windows Settings, open **System > Power** and set sleep to **Never** while plugged in.

Open Ubuntu and run `ps -p 1 -o comm=`. It should print `systemd`. If it doesn't, add `[boot]` and `systemd=true` on two lines in `/etc/wsl.conf`, then run `wsl --shutdown` in PowerShell.

## 2. Install the site

In Ubuntu, after the pull request is merged. Stop any copy of the site that's still running in a terminal first.

```bash
cd ~/vacation-photo-mood-map
git switch main
git pull
bash deploy/install.sh https://travelmoodmap.com
```

This makes the secret key, builds the site and starts it with Ubuntu. Your photos and database are kept. It also saves a backup every night in `~/moodmap-backups`.

The site now sends people to its public address, so signing in at `localhost:8000` won't work. Use step 6 for local changes.

## 3. Create the admin account

```bash
cd ~/vacation-photo-mood-map/backend
.venv/bin/python -m app.set_admin raelenegon@gmail.com
```

Paste a password of at least 14 characters. Nothing shows while you paste. Press Enter without typing to have a random one made and shown once. Run it again any time to reset the password. There can only be one admin.

## 4. Connect Cloudflare

1. In Cloudflare, open **Domains > Onboard a domain** and enter `travelmoodmap.com`. If Cloudflare isn't already its nameserver, [turn off DNSSEC and copy the two nameservers](https://developers.cloudflare.com/dns/zone-setups/full-setup/setup/) to the company where you bought the domain. It can take up to 24 hours.
2. In Ubuntu, [install cloudflared](https://pkg.cloudflare.com/index.html):

   ```bash
   sudo mkdir -p --mode=0755 /usr/share/keyrings
   curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg | sudo tee /usr/share/keyrings/cloudflare-main.gpg >/dev/null
   echo 'deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main' | sudo tee /etc/apt/sources.list.d/cloudflared.list
   sudo apt-get update && sudo apt-get install cloudflared
   ```

3. Connect. It prints a link to open in your browser, where you sign in and pick the domain:

   ```bash
   cd ~/vacation-photo-mood-map
   bash deploy/tunnel.sh travelmoodmap.com
   ```

4. In Cloudflare, turn on **SSL/TLS > Edge Certificates > Always Use HTTPS**.
5. For `www`, add a proxied `A` record named `www` pointing to `192.0.2.0`. Then open **Rules > Overview > Templates** and choose [Redirect from WWW to root](https://developers.cloudflare.com/rules/url-forwarding/examples/redirect-www-to-root/).

Open https://travelmoodmap.com and sign in.

## 5. Email

**Receiving.** In Cloudflare, open **Compute > Email Service > Email Routing**, onboard the domain, confirm your Gmail address under Destination Addresses, and [add a routing rule](https://developers.cloudflare.com/email-service/get-started/route-emails/) such as `hello@travelmoodmap.com` to your Gmail.

**Sending.** Forwarding can't send. The site sends password resets and order notices through any mail service that offers SMTP. Pick one, verify the domain with it, and enter these in **Admin > Settings**:

| | Resend | Cloudflare Email Sending |
|---|---|---|
| Cost | [Free up to 3,000 a month, 100 a day](https://resend.com/pricing) | [Workers Paid plan to email anyone, 3,000 a month included](https://developers.cloudflare.com/email-service/platform/pricing/) |
| Server | [`smtp.resend.com`](https://resend.com/docs/send-with-smtp) | [`smtp.mx.cloudflare.net`](https://developers.cloudflare.com/email-service/api/send-emails/smtp/) |
| Port | `465` | `465` |
| User name | `resend` | `api_token` |
| Password | Your API key | An API token with **Email Sending: Edit** |
| From | `hello@travelmoodmap.com` | `hello@travelmoodmap.com` |

Press **Send me a test email**. Once it arrives, you can set **Ask new accounts to confirm their email** to on. It's off until then, so new accounts work straight away.

## 6. Update the site later

After a pull request is merged:

```bash
cd ~/vacation-photo-mood-map
bash deploy/update.sh
```

It backs up first, then gets the new version, rebuilds, restarts and checks that the site answers. If it doesn't, it prints the command to go back.

To work on changes, use a second copy of the project with its own `.env` and database, and port 8001 or a stopped public service.

## 7. When something is wrong

| What you see | What to run or check |
|---|---|
| Is the site running? | `systemctl status moodmap` |
| Site errors | `journalctl -u moodmap -n 50` |
| Cloudflare error 1033 | The tunnel is down: `systemctl status cloudflared` |
| Cloudflare error 502 | The tunnel is up but the site isn't: `sudo systemctl restart moodmap` |
| "A record already exists" | Delete the old record for the domain under DNS, then run `deploy/tunnel.sh` again |

## Restore a backup

```bash
cd ~/vacation-photo-mood-map/backend
sudo systemctl stop moodmap
backup=~/moodmap-backups/FOLDER
cp "$backup/settings.env" .env
pg_restore --clean --if-exists --no-owner --dbname postgresql://moodmap:moodmap@localhost:5432/moodmap "$backup/database.dump"
mkdir -p data/photos && tar -xzf "$backup/photos.tgz" -C data/photos
sudo systemctl start moodmap
```

Two messages saying `must be owner of extension vector` are harmless.

A backup holds the secret key and private photos. Copy it to a drive you trust, since a backup on the same PC doesn't survive a broken disk.
