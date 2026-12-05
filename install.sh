#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if ! command -v uv >/dev/null 2>&1; then
  echo "uv is required: https://docs.astral.sh/uv/getting-started/installation/"
  exit 1
fi

uv venv --python 3.12
uv pip install -e .

if [ ! -f .env ]; then
  cp .env.example .env
  echo "created .env; fill in the keys, then run doctor again"
fi

echo ""
echo "next:"
echo "  1. put TYPESAFE_API_KEY, TEXT_MODEL_API_KEY and SUPERVISOR_API_KEY in .env"
echo "  2. start a Chromium with a debug port, or let browser-harness find one"
echo "  3. ./.venv/bin/jev-bridge doctor"
echo "  4. ./.venv/bin/jev-bridge run --url https://example.com --goal 'what to do'"
