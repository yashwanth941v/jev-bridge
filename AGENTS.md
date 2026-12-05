# Instructions for an AI agent installing this project

You are setting up jev-bridge for a person. Do the whole setup yourself, in this
order. Ask only for things you cannot obtain, and never invent a key.

## 1. Check the machine

- macOS or Linux.
- Python 3.12 (uv installs it if missing).
- A Chromium browser: Chrome, Helium, Chromium, Brave or Edge.

## 2. Install

    ./install.sh

If uv is missing, install it first:

    curl -LsSf https://astral.sh/uv/install.sh | sh

The script creates .venv, installs the project, and pulls browser-harness
automatically through jev-ultrafast. Do not install browser-harness separately.

## 3. Keys

Ask the person for three keys and write them into .env only:

- TYPESAFE_API_KEY: the fast driver. Required.
- TEXT_MODEL_API_KEY: only used when a field must be typed.
- SUPERVISOR_API_KEY: the independent verifier and fallback model.

Set SUPERVISOR_BASE_URL and SUPERVISOR_MODEL to any OpenAI-compatible endpoint.
Keep .env out of git; it is already ignored.

## 4. Browser

A browser must listen on http://127.0.0.1:9222. Two ways:

- Let install.sh start one for you.
- If the person's browser is already open without a debug port, ask them to quit
  it, then start it with:  --remote-debugging-port=9222

On macOS: open -a Helium --args --remote-debugging-port=9222
Use whichever browser is installed.

## 5. Verify

    ./.venv/bin/jev-bridge doctor
    ./.venv/bin/python -m pytest -q
    ./.venv/bin/jev-bridge run --url "https://example.com" \
      --goal "Open the More information link and stop when the IANA page is visible."

The last command must exit 0 and print "passed": true. If not, read the newest
file in artifacts/ before changing anything.

## 6. Common failures

- "uv is required": install uv, re-run install.sh.
- "daemon default didn't come up": nothing is listening on 9222. Start a browser.
- "Operation not permitted ... DevToolsActivePort": macOS privacy blocked the
  profile read. Start the browser with an explicit --remote-debugging-port.
- Model HTTP 401/403: wrong key, or a free model that only works inside its own
  client. Use a paid model or a different provider.
- Model HTTP 400 with reasoning errors: set SUPERVISOR_THINKING=disabled.

## Rules

- Never commit .env or print keys back to the person.
- Do not trust a run's "done" without the verifier's "passed": true.
- If a task is slow, prefer raising --budget over lowering the safety checks.

## 7. Register it as a tool (recommended)

So the person never runs commands, register the MCP server in their OpenCode
config under mcp.servers:

    "jev-bridge": {
      "type": "local",
      "command": ["<project>/.venv/bin/python", "-m", "jev_bridge.mcp_server"],
      "cwd": "<project>",
      "enabled": true,
      "timeout": 600000
    }

The 600000 ms timeout is required; the default is 5 seconds and kills real tasks.
Restart the app after editing. Then use complete_web_task and check_setup instead
of the CLI, and do not drive the browser yourself.

## 8. If the browser is already open

The tool starts a Chromium when none is listening, but it cannot add a debug
port to an already running browser. When it reports that, ask the user for
permission, quit the browser (macOS: osascript -e 'quit app "Helium"'), then call
complete_web_task again. It will relaunch with the port.
