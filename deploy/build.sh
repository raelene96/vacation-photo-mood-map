#!/usr/bin/env bash
# Installs what the site needs and builds it. install.sh and update.sh both use this.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
[ -d backend/.venv ] || python3 -m venv backend/.venv
backend/.venv/bin/pip install --quiet -r backend/requirements.txt
npm ci --no-fund --no-audit
npm run build
