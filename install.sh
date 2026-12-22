#!/usr/bin/env bash
# chand-em installer · termux / linux
# never touches apt from inside a piped script: a package prompt would
# swallow the rest of the script on stdin.
set -euo pipefail

REPO="https://github.com/Anonymousyasin/chand-em"
DIR="$HOME/.chand-em"

if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 is missing. run:  pkg install python git   (termux)  /  apt install python3 git"
  exit 1
fi
if ! command -v git >/dev/null 2>&1; then
  echo "git is missing. run:  pkg install git   (termux)  /  apt install git"
  exit 1
fi

python3 -m pip install --quiet --disable-pip-version-check --upgrade telethon

if [ -d "$DIR/.git" ]; then
  git -C "$DIR" pull --ff-only --quiet
else
  git clone --depth 1 --quiet "$REPO" "$DIR"
fi
[ -f "$DIR/config.json" ] || cp "$DIR/config.example.json" "$DIR/config.json"

echo
echo "installed in $DIR"
echo "  1. edit $DIR/config.json (api_id, api_hash, phone)"
echo "  2. cd $DIR && python3 login_step1.py"
echo "  3. cd $DIR && python3 login_step2.py <code>"
echo "  4. cd $DIR && python3 chand_em.py"
