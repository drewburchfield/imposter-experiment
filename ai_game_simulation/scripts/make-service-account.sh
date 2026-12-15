#!/bin/sh
# Creates a read-only 1Password service account for the "API Keys" vault so agent jobs
# and local runs can read secrets via `op run` without Touch ID prompts.
# Matches ~/.config/bell-geo/make-service-account.sh: token is never printed; it goes
# straight to ~/.config/api-keys-ro/op-sa-token (mode 600) and a 1Password item in Private.
set -e
umask 077
mkdir -p "$HOME/.config/api-keys-ro"
op service-account create "API Keys agents (read-only)" --vault "6zkuwe44tkw2lxpri3q7l5xuie:read_items" --raw | python3 -c '
import sys, os, json, subprocess
tok = sys.stdin.read().strip()
if not tok.startswith("ops_"):
    sys.exit("No token came back; nothing was saved.")
p = os.path.expanduser("~/.config/api-keys-ro/op-sa-token")
fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
os.write(fd, tok.encode())
os.close(fd)
item = {
    "title": "Service Account Auth Token: API Keys agents (read-only)",
    "category": "API_CREDENTIAL",
    "fields": [
        {"id": "credential", "label": "credential", "type": "CONCEALED", "value": tok},
        {
            "id": "notesPlain",
            "label": "notesPlain",
            "type": "STRING",
            "purpose": "NOTES",
            "value": "Read-only access to the API Keys vault for unattended agent jobs. Token file ~/.config/api-keys-ro/op-sa-token (600).",
        },
    ],
}
r = subprocess.run(
    ["op", "item", "create", "--vault", "Private", "--format", "json"],
    input=json.dumps(item),
    capture_output=True,
    text=True,
)
print(
    "Token saved to ~/.config/api-keys-ro/op-sa-token."
    + (" 1Password item created." if r.returncode == 0 else " 1Password item NOT created: " + r.stderr[:200])
)
'
OP_SERVICE_ACCOUNT_TOKEN="$(cat "$HOME/.config/api-keys-ro/op-sa-token")" op vault list
