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

The tool needs a Chromium it can debug. Test it with:

    ./.venv/bin/python -c "from jev_bridge.browser_boot import browser_reachable; from jev_bridge.config import Settings, load_env; load_env(); print(browser_reachable(Settings.from_env()))"

On macOS with Chrome 136 or newer, a person must enable it once by hand:

1. Open chrome://inspect/#remote-debugging in Chrome.
2. Tick "Enable remote debugging".
3. Nothing else. The tool reads the port Chrome writes to
   ~/Library/Application Support/Google/Chrome/DevToolsActivePort.

Do not pass --remote-debugging-port to the default Chrome profile: Chrome 136+
ignores it, and the browser will start without a debug port.

For Helium, Chromium, Brave or Edge, launching with
--remote-debugging-port=9222 does work, and the tool checks that port first.
install.sh tries this automatically.

## 5. Verify

    ./.venv/bin/jev-bridge doctor
    ./.venv/bin/python -m pytest -q
    ./.venv/bin/jev-bridge run --url "https://example.com" \
      --goal "Stop when the page title is Example Domain."

The last command must exit 0 and print "passed": true. If not, read the newest
file in artifacts/ before changing anything.

## 6. Register it as a tool (recommended)

So the person never runs commands, add this to their OpenCode config under
mcp.servers:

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

## 7. Common failures

- "uv is required": install uv, re-run install.sh.
- "daemon default didn't come up": no Chromium is debuggable. Do section 4.
- "Operation not permitted ... DevToolsActivePort": macOS privacy blocked the
  file read. Start the browser with an explicit --user-data-dir instead.
- Model HTTP 401/403: wrong key, or a free model only usable inside its own
  client. Use a paid model or another provider.
- Model HTTP 400 about reasoning: set SUPERVISOR_THINKING=disabled.
- A click seems to do nothing: the bridge now waits for load and retries twice;
  if it still fails, the page is genuinely not responding to that element.

## Rules

- Never commit .env or print keys back to the person.
- Do not trust a run's "done" without the verifier's "passed": true.
- Write goals as a finish line, never as a method. Do not tell it to scroll.
