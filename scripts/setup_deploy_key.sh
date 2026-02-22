#!/usr/bin/env bash
# Helper: create a secure file for the git deploy key (DOES NOT store the key for you)
# Usage: run this on the server and paste your private key into the created file.

set -euo pipefail

DEST="$HOME/.ssh/downyouter_deploy_key"

mkdir -p "$HOME/.ssh"
if [ -e "$DEST" ]; then
  echo "File $DEST already exists. Please edit it and paste your private key, or move it aside." >&2
  exit 1
fi

cat > "$DEST" <<'KEY'
# Paste your private key here (BEGIN/END RSA PRIVATE KEY)
KEY

chmod 600 "$DEST"
echo "Created $DEST with restrictive permissions. Paste your private key into the file and add the public key to GitHub as a deploy key."
