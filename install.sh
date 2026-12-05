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

port=${BROWSER_PORT:-9222}

listening() { curl -s --max-time 2 "http://127.0.0.1:$port/json/version" >/dev/null 2>&1; }

find_app() {
  for name in Helium "Google Chrome" Chromium "Google Chrome Canary" "Brave Browser" "Microsoft Edge"; do
    if [ -d "/Applications/$name.app" ]; then echo "$name"; return; fi
    if [ -d "$HOME/Applications/$name.app" ]; then echo "$name"; return; fi
  done
}

app=$(find_app)
if listening; then
  echo "browser: already listening on port $port"
elif [ "$(uname)" = "Darwin" ] && [ -n "$app" ]; then
  if pgrep -x "$app" >/dev/null 2>&1; then
    echo "browser: $app is already open without a debug port."
    echo "         quit it, then run this script again, or start it with --remote-debugging-port=$port"
  else
    echo "browser: starting $app with a debug port on $port"
    open -a "$app" --args --remote-debugging-port="$port" >/dev/null 2>&1 || true
    for _ in 1 2 3 4 5 6 7 8 9 10; do listening && break; sleep 1; done
    listening && echo "browser: connected" || echo "browser: did not come up; open it with --remote-debugging-port=$port"
  fi
else
  echo "browser: nothing found on port $port."
  echo "         start Chrome, Helium, Chromium, Brave or Edge with --remote-debugging-port=$port"
fi

if ! grep -q '^BROWSER_CDP_URL=' .env 2>/dev/null; then
  echo "" >> .env
  echo "BROWSER_CDP_URL=http://127.0.0.1:$port" >> .env
fi

echo ""
./.venv/bin/jev-bridge doctor || true
echo ""
echo "next:"
echo "  1. fill TYPESAFE_API_KEY, TEXT_MODEL_API_KEY and SUPERVISOR_API_KEY in .env"
echo "  2. ./.venv/bin/jev-bridge run --url https://example.com --goal 'what to do'"
