# jev-bridge

Fast browser control with a safety net.

    Jev drives the browser        fast, cheap, most steps
          |
    your LLM verifies             independent, after every round
          |
    your agent takes over         same tab, only when Jev stalls
          |
    Jev resumes, or it is done    with evidence the goal is met

Jev is the fast driver. Your LLM is the supervisor and the fallback. It never
drives unless Jev fails, so the fast path stays fast. Any OpenAI-compatible
model works, and any agent CLI can take over.

## Setup

    cd ~/jev-bridge
    uv venv --python 3.12
    uv pip install -e .

    cp .env.example .env
    # fill TYPESAFE_API_KEY, TEXT_MODEL_API_KEY, SUPERVISOR_API_KEY

    jev-bridge doctor

The browser is your own Chrome, through browser-harness. If doctor says it is
not connected, run:

    browser-harness --doctor

and allow remote debugging in Chrome when it asks.

## Install with your agent

Paste this into Claude Code, Codex, Cursor or OpenCode:

    Clone https://github.com/yashwanth941v/jev-bridge.git, read AGENTS.md, and set
    the whole thing up for me: install the dependencies, ask me for the three API
    keys, start a Chromium with remote debugging, run the doctor and the example
    task, and fix anything that fails. Do not commit my keys.

Nothing else needs installing by hand. browser-harness, the piece that clicks
and types, is pulled in automatically as a dependency of jev-ultrafast. The only
external requirements are uv (the script tells the agent how to install it) and
a Chromium browser.

## Run

    jev-bridge run \
      --url "https://www.google.com/travel/flights?hl=en" \
      --goal "Find one-way flights from Zurich to London on September 20, 2026, for one adult in economy. Stop when matching options are visible."

It prints each fast step, each verification, any handover, and a final JSON
verdict. Exit code 0 means verified, 1 means not verified.

## Writing the goal

Name the finish line, never the method. This works:

    --goal "Select Space Black, the M6 chip, 32GB unified memory and 1TB storage.
            Stop when all four are visibly selected. Do not add to bag."

This does not:

    --goal "...the options are further down the page, scroll to reach them"

The second made the fast driver keep scrolling past a colour swatch that was
already on screen. Describe what must be true at the end, not where to look or
how to move.

## Hand it to your own agent

    jev-bridge run --url ... --goal ... \
      --takeover-cmd "my-agent --cdp $JEV_TARGET"

Your command gets:

    JEV_TARGET    the CDP target id of the tab
    JEV_SESSION   the CDP session id
    JEV_URL       the page it was on
    JEV_GOAL      the original goal
    JEV_MISSING   JSON list of what the verifier says is missing

Exit 0 means your agent thinks it finished. Jev then re-observes and the
verifier checks again. If your agent is not confident, exit non-zero.

Any agent that speaks CDP can attach to JEV_TARGET: browser-harness, agent-browser
with --cdp, Playwright over CDP, your own script.

## Use it as a library

    from jev_bridge import Bridge, ChatLLM, Verifier

    llm = ChatLLM("https://api.openai.com/v1", "sk-...", "gpt-4.1-mini")

    bridge = Bridge(
        "https://example.com",
        "Open the pricing page and tell me the enterprise price.",
        llm=llm,
        max_rounds=3,
        fast_budget=40,
    )
    result = bridge.run()
    print(result.passed, result.reason)

Add your own hard checks. They run before the model and are free:

    def has_price(observation):
        return ("per month" in observation.text, "price text is visible")

    bridge = Bridge(url, goal, llm=llm, checks=(("price", has_price),))

A check returns True/False, or (ok, note). If any check fails, the model is
not called and the fast driver is not trusted.

## What each part does

    jev_bridge/bridge.py     the loop and the resume logic
    jev_bridge/verify.py     checks first, then an independent model verdict
    jev_bridge/takeover.py   handover: an LLM, or any command/agent
    jev_bridge/observe.py    one normalized view of the page for any model
    jev_bridge/llm.py        one OpenAI-compatible client, no SDK
    jev_bridge/config.py     .env loading
    jev_bridge/cli.py        doctor and run

## Honest limits

- Jev needs a TYPESAFE_API_KEY. Without it nothing moves.
- Jev needs TEXT_MODEL_API_KEY whenever it has to type a value.
- Verification costs one model call per round. That is the price of not
  trusting DONE.
- Iframes, shadow roots, canvas, uploads and pop-up tabs stay outside Jev's
  reach. That is exactly what takeover is for.
- The handover reuses the same tab, so your agent inherits whatever state the
  fast driver left behind. Tell it to leave the page clean and observable.
- The fast driver is capped per round and across the whole run. Raise --budget
  or --rounds if a task legitimately needs more steps.


## Measured on this machine

Two real tasks against the local Helium browser, keys as configured:

    example.com -> IANA page       5.15 s   $0.00016   2 fast actions, verified
    Wikipedia search -> article    7.56 s   $0.00037   2 fast actions, verified

Timings from the run record: fast driver 4.9 s, verification 2.3 s, handover 0 s.
The first run of a session adds roughly 15 s while the browser daemon starts.

## What makes it fast, cheap and reliable

Fast:
- No screenshots in the decision loop. Jev reads structured state only.
- One decision per round trip; target heads are answered speculatively.
- Reasoning is disabled for the verifier and the text helper. That alone took
  the verifier from 5 to 10 seconds down to about 1 to 2 seconds.
- The page is re-read once per action, not once per question.

Cheap:
- A verified two-action task costs about $0.0004, of which the verifier is most.
- Deterministic checks run before the model and cost nothing.
- An unchanged page reuses the previous verdict instead of paying again.
- The fallback is capped at 4 steps and stops as soon as an action changes nothing.

Reliable:
- Jev saying DONE is a claim, never a result. The model checks it.
- When Jev claims DONE and the verifier disagrees, Jev is told exactly what is
  missing and continues. It escalates only if that correction fails.
- Stale pages are re-read, not acted on. Three consecutive stales stop the round.
- Every run writes artifacts/run-*.json with the goal, the final page, and the
  evidence, so a failure can be audited without replaying it.

## Knobs

    SUPERVISOR_THINKING=disabled   fast verdict; low or high spend reasoning
    TAKEOVER_THINKING=low          the fallback may reason about the next action
    SUPERVISOR_MAX_TOKENS=400      cap on the verifier's answer
    TEXT_MODEL_THINKING=disabled   cap on the field-value helper
    BROWSER_CDP_URL=...            attach to an explicit Chromium over CDP

    --budget 30                    fast actions per round
    --rounds 2                     verification rounds
    --corrections 1                "not done, here is what is missing" retries
    --min-confidence 0.45          escalate instead of acting when unsure

## Images

Jev accepts images, but they are labelled dreamer-ready by TypeSafe: the format
and accuracy can change. Use them as a fallback, never per step.

What they are good for, in order:
1. A Box question returns where something is in a screenshot, as fractions of
   the image. That is the only way to click inside a canvas or a custom widget
   that exposes no DOM element.
2. A visual check when the text state cannot settle a question, for example
   whether a chart or map shows the requested place.
3. User-supplied reference images: find this product, match this receipt.

What they cost: about 650 ms and 650 input tokens for one 400x300 image and a
Box answer, measured here. That is more than a whole Jev decision, so gate it.
Send the screenshot once in state and reference it, and keep images at or above
280 px and at or below 1568 px per side.

Three gated uses are implemented in jev_bridge/vision.py:

- Box fallback. When Jev's chosen element is rejected as covered three times,
  take a screenshot, ask Jev where that control is, and click the coordinates.
- Visual actor. When a page exposes fewer than five elements, the fallback sees
  a screenshot, names the control to click, and a Box question locates it.
- Visual verify. When the text verdict fails and the page looks visual (fewer
  than eight elements or under 400 characters), one screenshot can overrule it.

Verified on a page whose only button is painted on a canvas: Jev saw nothing,
the visual actor clicked it, the screenshot verdict passed. 11.9 s, $0.00036.

Disable either half with --no-vision or --no-visual-verify.


## Test it

    cd ~/jev-bridge
    .venv/bin/jev-bridge doctor
    .venv/bin/jev-bridge run --url "https://example.com" \
      --goal "Open the More information link and stop when the IANA page is visible."

Expected: a few fast steps, one verify line, then JSON with "passed": true.
Exit code 0 means verified. The full record lands in artifacts/.

Offline tests (no keys, no browser):

    .venv/bin/python -m pytest -q

## Share it with someone else

The repo is self-contained: code, tests, install.sh, .env.example, uv.lock.
uv.lock pins the exact jev-ultrafast commit, so two machines run the same thing.

    git clone https://github.com/yashwanth941v/jev-bridge.git jev-bridge
    cd jev-bridge
    ./install.sh

Then they fill their own .env with their own keys and point BROWSER_CDP_URL at
their browser. Keys are never shared, and .env is git-ignored.

To install it as a command instead of a checkout:

    uv tool install "git+https://github.com/yashwanth941v/jev-bridge.git"

## Updates

Nothing updates on its own. jev-ultrafast is pinned by commit in uv.lock, so a
plain install stays exactly where it is. To move deliberately:

    cd ~/jev-bridge
    uv lock --upgrade-package jev-ultrafast
    uv sync
    .venv/bin/python -m pytest -q

Note that the upstream Jev repo describes itself as the original experiment and
the idea now lives inside browser-use, so treat upstream changes as rare. If you
need a newer DOM reader or a new site fix, that is the moment to run the upgrade
and the tests.

## What it is called

jev-bridge. The directory is ~/jev-bridge, the import is jev_bridge, and the
command is jev-bridge. Nothing is installed globally; the venv holds it.

## Use it as a tool (no commands)

Register the MCP server once, then just ask your agent for the task. Add this to
your OpenCode config under mcp.servers (or let your agent add it):

    "jev-bridge": {
      "type": "local",
      "command": ["/absolute/path/to/jev-bridge/.venv/bin/python", "-m", "jev_bridge.mcp_server"],
      "cwd": "/absolute/path/to/jev-bridge",
      "enabled": true,
      "timeout": 600000
    }

Restart the app once. The agent then gets two tools: check_setup and
complete_web_task. Say "open X and do Y" and it calls them.

The timeout matters: the default MCP request timeout is 5 seconds, which kills
any real task. Set it to 600000 ms per server as above.

The tool returns passed, reason, evidence, cost and the artifact path, so the
agent can tell you honestly whether it worked.
