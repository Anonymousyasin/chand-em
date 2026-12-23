#!/usr/bin/env bash
# chand-em auto setup — config, uid_scan build, telegram login.
# safe to re-run: config, builds and the login are all idempotent.
set -uo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
say() { printf '[chand-em] %s\n' "$*"; }

if [ -n "${PREFIX:-}" ] || [ -d "$HOME/.termux" ] || command -v termux-info >/dev/null 2>&1; then
  say "termux detected"
else
  say "linux detected"
fi

command -v python3 >/dev/null 2>&1 || { say "python3 is required (termux: pkg install python)"; exit 1; }

# config.json (telegram login tools)
if [ ! -f "$DIR/config.json" ] && [ -f "$DIR/config.example.json" ]; then
  cp "$DIR/config.example.json" "$DIR/config.json"
  say "created $DIR/config.json from config.example.json"
fi
# chand_config.json (chand_bypass / chand_numbers browser tools)
if [ ! -f "$DIR/chand_config.json" ] && [ -f "$DIR/chand_config.example.json" ]; then
  cp "$DIR/chand_config.example.json" "$DIR/chand_config.json"
  say "created $DIR/chand_config.json from chand_config.example.json"
fi
mkdir -p "$DIR/state" "$DIR/profiles" "$DIR/exports"

# fill api_id / api_hash / phone in config.json if missing
if [ -f "$DIR/config.json" ]; then
  python3 -c '
import json, sys
path = sys.argv[1]
try:
    cfg = json.load(open(path))
except Exception:
    sys.exit(0)
changed = False
for key in ("api_id", "api_hash", "phone"):
    if not cfg.get(key):
        try:
            value = input(f"{key}: ")
        except EOFError:
            break
        if not value:
            break
        cfg[key] = value
        changed = True
if changed:
    with open(path, "w") as handle:
        json.dump(cfg, handle, indent=2)
        handle.write("\n")
' "$DIR/config.json"
fi

config_ready() {
  python3 - "$DIR/config.json" <<'PY'
import json, sys
try:
    cfg = json.load(open(sys.argv[1]))
except Exception:
    sys.exit(1)
sys.exit(0 if cfg.get("api_id") and cfg.get("api_hash") and cfg.get("phone") else 1)
PY
}

# uid_scan C++ build (source-only ships; python uid_scan.py always works)
if [ -f "$DIR/uid_scan.cpp" ] && [ ! -f "$DIR/uid_scan" ]; then
  if command -v g++ >/dev/null 2>&1; then
    say "building uid_scan from uid_scan.cpp"
    if g++ -O3 -pthread -lssl -lcrypto -lz -o "$DIR/uid_scan" "$DIR/uid_scan.cpp"; then
      say "uid_scan built"
    else
      say "uid_scan build failed (needs g++, libssl-dev, zlib)"
    fi
  else
    say "g++ not found — uid_scan C++ not built; uid_scan.py still available"
  fi
fi

if config_ready; then
  say "config complete, running the telegram login"
  if ! login1_output="$(cd "$DIR" && python3 login_step1.py 2>&1)"; then
    say "login_step1 failed; check api_id/api_hash/phone in $DIR/config.json"
  elif printf '%s' "$login1_output" | grep -q "already authorized"; then
    say "already authorized, no code needed"
  else
    code="${CHAND_CODE:-}"
    if [ -z "$code" ]; then
      read -r -p "code: " code || true
    fi
    if [ -n "$code" ]; then
      (cd "$DIR" && python3 login_step2.py "$code") || say "login_step2 failed (bad code or 2FA password needed)"
    else
      say "no code given; run: cd $DIR && python3 login_step2.py <code>"
    fi
  fi
else
  say "config incomplete: set api_id, api_hash and phone in $DIR/config.json"
fi

say
say "auto setup done"
say "  1. edit $DIR/config.json if api_id/api_hash/phone were missing"
say "  2. cd $DIR && python3 chand_em.py      (vexnum driver + signup menu)"
say "     python3 chand_numbers.py           (numbers: auto vexnum / numbers file)"
say "     ./uid_scan                        (uid scanner, built if g++ was present)"
