#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$APP_DIR"

SA_TOKEN_FILE="${OP_API_KEYS_SA_TOKEN_FILE:-$HOME/.config/api-keys-ro/op-sa-token}"
if [ -z "${OP_SERVICE_ACCOUNT_TOKEN:-}" ] && [ -r "$SA_TOKEN_FILE" ]; then
  OP_SERVICE_ACCOUNT_TOKEN="$(cat "$SA_TOKEN_FILE")"
  export OP_SERVICE_ACCOUNT_TOKEN
fi

if [ $# -eq 0 ]; then
  exec op run --env-file=.env.op -- ./venv/bin/uvicorn src.api.main:app --host 0.0.0.0 --port 8080
else
  exec op run --env-file=.env.op -- "$@"
fi
