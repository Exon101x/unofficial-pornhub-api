#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"

# .env is optional; set API_KEY in it before exposing the service
# beyond localhost (see docs/DEPLOY.md and docs/CAUTION.md).
if [ -f .env ]; then
  set -a; . ./.env; set +a
fi

# Build the venv on first run so a fresh clone works.
if [ ! -x .venv/bin/uvicorn ]; then
  python3 -m venv .venv
  .venv/bin/pip install --quiet --upgrade pip
  .venv/bin/pip install --quiet -r requirements.txt
fi

exec .venv/bin/uvicorn pornhubdl.main:app --host "${HOST:-0.0.0.0}" --port "${PORT:-8000}" \
  --proxy-headers --forwarded-allow-ips '*'
