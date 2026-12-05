#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if ! command -v uv >/dev/null 2>&1; then
  echo "uv is required; it manages Python and the virtual environment."
  echo "install it, then run this script again:"
  echo "  curl -LsSf https://astral.sh/uv/install.sh | sh"
  exit 1
fi

if [ -d .venv ]; then
  echo "python: reusing the existing environment"
else
  echo "python: creating the environment"
  uv venv --python 3.12
fi
uv pip install --python .venv/bin/python -e .

if [ ! -f .env ]; then
  cp .env.example .env
  echo "env: created .env from the example"
fi

reachable() {
  ./.venv/bin/python - <<'PY' >/dev/null 2>&1
from jev_bridge.browser_boot import browser_reachable
from jev_bridge.config import Settings, load_env
load_env()
raise SystemExit(0 if browser_reachable(Settings.from_env()).get("reachable") else 1)
PY
}

find_app() {
  for name in Helium "Google Chrome" Chromium "Google Chrome Canary" "Brave Browser" "Microsoft Edge"; do
    if [ -d "/Applications/$name.app" ]; then echo "$name"; return; fi
    if [ -d "$HOME/Applications/$name.app" ]; then echo "$name"; return; fi
  done
}

if reachable; then
  echo "browser: connected"
else
  app=$(find_app)
  if [ -n "$app" ]; then
    echo "browser: trying to start $app with a debug port"
    open -a "$app" --args --remote-debugging-port=9222 >/dev/null 2>&1 || true
    for _ in 1 2 3 4 5 6 7 8; do sleep 1; reachable && break; done
  fi
  if reachable; then
    echo "browser: connected"
  else
    echo "browser: not connected."
    echo "On Chrome 136 or newer, remote debugging is a one-time human switch:"
    echo "  1. open chrome://inspect/#remote-debugging"
    echo "  2. tick 'Enable remote debugging'"
    echo "Then run: ./.venv/bin/jev-bridge doctor"
    open "chrome://inspect/#remote-debugging" 2>/dev/null || true
  fi
fi

echo ""
./.venv/bin/jev-bridge doctor || true
echo ""
echo "next:"
echo "  1. fill TYPESAFE_API_KEY, TEXT_MODEL_API_KEY and SUPERVISOR_API_KEY in .env"
echo "  2. ./.venv/bin/jev-bridge run --url https://example.com --goal 'what to do'"
