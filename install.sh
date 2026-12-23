#!/usr/bin/env bash
# chand-em installer — termux / linux
# one-liner: curl -fsSL https://raw.githubusercontent.com/Anonymousyasin/chand-em/main/install.sh | bash
set -uo pipefail

REPO="https://github.com/Anonymousyasin/chand-em"
DIR="${CHAND_HOME:-$HOME/.chand-em}"

say() { printf '[chand-em] %s\n' "$*"; }

if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 is missing. run:  pkg install python git   (termux)  /  apt install python3 git"
  exit 1
fi
if ! command -v git >/dev/null 2>&1; then
  echo "git is missing. run:  pkg install git   (termux)  /  apt install git"
  exit 1
fi

python3 -m pip install --quiet --disable-pip-version-check --upgrade telethon >/dev/null 2>&1 || true

# running from a checkout: set the target to the script's own directory
if [ -n "${BASH_SOURCE[0]:-}" ]; then
  SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  if [ -f "$SELF_DIR/setup.sh" ]; then
    bash "$SELF_DIR/setup.sh"
    exit 0
  fi
fi

if [ -d "$DIR/.git" ]; then
  git -C "$DIR" pull --ff-only --quiet
else
  git clone --depth 1 --quiet "$REPO" "$DIR"
fi

# auto setup: config, uid_scan build, login steps
if [ -f "$DIR/setup.sh" ]; then
  bash "$DIR/setup.sh"
else
  say "setup.sh missing from $DIR (repo is stale; re-run install)"
fi
