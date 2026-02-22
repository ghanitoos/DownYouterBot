#!/usr/bin/env bash
set -euo pipefail

# Push local main branch to GitHub using a token stored in a secure file
# Usage: scripts/push_with_secure_token.sh [token-file] [remote-url]

TOKEN_FILE="${1:-$HOME/.config/downyouter/token}"
REMOTE_URL="${2:-https://github.com/ghanitoos/DownYouterBot.git}"

if [ ! -f "$TOKEN_FILE" ]; then
  echo "Token file not found: $TOKEN_FILE" >&2
  echo "Create it with: printf '%s' "<TOKEN>" > $TOKEN_FILE && chmod 600 $TOKEN_FILE" >&2
  exit 1
fi

TOKEN=$(cat "$TOKEN_FILE")

git branch -M main || true
git remote remove origin || true
git remote add origin "$REMOTE_URL"

echo "Pushing to $REMOTE_URL (force)..."
PUSH_URL="https://${TOKEN}@${REMOTE_URL#https://}"
git push --force "$PUSH_URL" main
