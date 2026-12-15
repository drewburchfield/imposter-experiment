#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$APP_DIR"

if [ $# -eq 0 ]; then
  exec op run --env-file=.env.op -- ./venv/bin/uvicorn src.api.main:app --host 0.0.0.0 --port 8080
else
  exec op run --env-file=.env.op -- "$@"
fi
