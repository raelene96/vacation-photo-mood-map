#!/usr/bin/env bash
# Waits for the site to answer. The first start downloads about 650 MB of photo models.
for _ in $(seq 1 180); do
  if curl -fsS --max-time 3 http://127.0.0.1:8000/api/health >/dev/null 2>&1; then
    echo "The site is running at http://127.0.0.1:8000"
    exit 0
  fi
  sleep 5
done
echo "The site didn't start. See why with: journalctl -u moodmap -n 50"
exit 1
