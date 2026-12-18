# AI in the Loop

**An always-on agent harness for visual work. It watches your work and remembers how you work.**

Point a camera at your desk or share your screen, write a goal ("a landing page for our winter
blend", "a game from my doodles"), and keep working. The harness decides when something
meaningful changed, picks the source that serves the goal, and keeps a live, working output in
sync, shaped by a long-term memory of your own symbols, brand and corrections.

Built for the Agentic AI Hackathon 2.0 (Cognee + Entire) · **Track 2: Persistent Personal Agent**.

## Why

Agents answer requests; real work is continuous and visual. Putting an agent in that loop means
solving three problems chat interfaces never face:

| Problem | Subsystem |
|---|---|
| **When to look**: a live feed is mostly hands, shadows and half-finished strokes | **The gate** (`app/gate.py`) |
| **What to look at**: layout on paper, copy on screen | **Agent with source tools** (`app/agent.py`) |
| **Who it is for**: your symbols, brand and corrections, across sessions | **Cognee memory** (`app/memory.py`) |

## Architecture

```
Camera ─▶ Gate·camera ─┐
Screen ─▶ Gate·screen ─┼─▶ Job runner ─▶ Agent loop ──▶ Scene pipeline ─▶ Live output
Upload ────────────────┘   (1 worker,    look · recall      describe new      sandboxed preview
                            user queue)  history ·          recall            click a part to edit
                                         generate_image     build / edit
                                         edit_image
                                         computer (freefall)
                                         build_from
                     Session store (SQLite: sessions, events)   ·   Cognee memory (vocabulary, brand)
```

**The gate.** Each live source streams a small frame every 0.7 s. Frames are converted to
grayscale, resized to 160×120 and blurred; a pixel counts as changed above Δ30.
- *Motion* = difference from the previous frame (is a hand still moving?).
- *Change* = difference from the last frame the agent saw (is anything new?).
- It fires only when change ≥ the level's threshold **and** the scene has been still for the
  settle time: idle → changing → settling → fire.
- The changed region is boxed in red on the frame, so the model attends to the delta.
- While the agent is busy the reference is held, so the change fires as soon as it is free.

| Level | Change | Still for | For |
|---|---|---|---|
| Low | 0.5% | 1.0 s | small detail |
| Medium | 1.5% | 1.5 s | normal sketching |
| High | 4% | 2.5 s | whiteboards, shaky cameras |

**The agents: a lead and two specialists.** You talk to the **lead**. It reads what happened
(your message, a gate change, Run) and either answers you, or hands one concrete task to a
specialist and reports back:
- **camera agent**: outputs from the camera or uploads. A website, app or game from a doodle,
  generated and edited images, changes in words. Tools: `look`, `recall`, `history`,
  `generate_image`, `edit_image`, `build_from`, `edit_output`, `finish`.
- **screen agent**: reads the screen and acts on this Mac through freefall, including at a spot
  you pointed at with hand control. Tools: `look`, `recall`, `history`, `computer`, `finish`.

Tools are MCP-style (name, description, input schema), called one at a time with JSON. Each agent
only sees its own tools; a specialist is bounded to 7 steps and the lead to 4, with safe defaults,
and every thought and call is logged and shown live in the chat.

Real trace, with a sketch on the camera and notes on the screen:
`look(screen)` → `look(camera)` → `build_from(camera, notes: "Hero headline is 'Winter Blend is here', price is '$18 per bag'")`.

**Incremental output.**
- Outputs are wrapped in `<!-- section:id -->` markers. Later frames describe only what is new,
  and the model returns small `add / replace / remove` blocks that are applied deterministically.
- Clicking a part sends only that part to the model.
- A game, tool or app stays one unit and is rebuilt whole, instead of being sliced into sections.
- Edits and instructions queue while the agent is busy.

**Memory (Cognee).**
- Datasets: `vocabulary` (your sketch symbols) and `brand` (colours, type, voice).
- Recall returns raw passages, one query per dataset in parallel: about 1 s, against about 23 s
  with an LLM-written answer on our first model.
- **Teach** ("a spiral means a newsletter signup") stores a fact used on the next frame;
  **correct** stores it and runs `improve`; **forget** deletes one taught fact by id.
- The UI shows which memories shaped each output.
- Sessions add short-term memory: an ordered story of what you drew and said.

## Entire: the decision history

Every commit carries the Entire checkpoint of the agent session that produced it. The clearest
decision is the move from fixed-interval capture (v2, commit `2aa7aaf`) to the gate (v3,
commit `7e21f77`, checkpoint `01M9XYW8JTSFXQ6Z0M6VPRZ8PC`). v2 ran the agent on every frame,
mid-stroke, with runs queuing behind each other; the v2 commit message records those observations.

## Run it

```bash
uv sync
cp .env.example .env            # add AISA_API_TOKEN (memory embeddings, free image model)
.venv/bin/python cli.py load    # load the brand and vocabulary into Cognee (once)
.venv/bin/python -m uvicorn app.server:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000:
1. Write a goal and press **New session**.
2. Open **Sources** and start the camera or share a screen.
3. Keep working.

- **Models:** vision, the agent and builds use the **Claude Agent SDK** on your own Claude Code
  sign-in (no API key). `AI_BACKEND` switches the backend: `codex` (ChatGPT through the Codex
  CLI), `gemini` (Gemini CLI; run `gemini` once and sign in with Google first), `aisa` (the
  AIsa gateway) or `asi1` (ASI:One, Fetch.ai's model, with `ASI1_API_KEY`). `AGENT_BACKEND=asi1`
  lets ASI:One drive only the agent's tool choices while vision and builds keep `AI_BACKEND`;
  calls with an image never go to ASI:One. Each agent step in the session log names its backend.
- **Images:** `generate_image` makes new images with AIsa `flux-dev` (text-to-image, free).
  `edit_image` makes real photo edits (change one thing, keep everything else identical) with
  ChatGPT's image model through the Codex CLI; it needs `codex` installed and signed in.
- **One Cognee owner:** don't run `cli.py` while the server is running, because Cognee's graph
  database allows one process at a time.

### Controlling this Mac (freefall)

The `computer(task)` tool hands a task ("open Safari and search for winter blend coffee") to
[freefall](https://github.com/walidboulanouar/freefall), which watches the screen and plans mouse and
keyboard actions through its own safety gate. It runs on your ChatGPT plan through the Codex CLI
(no API key) from its own folder and venv:

```bash
git clone --depth 1 https://github.com/walidboulanouar/freefall ~/Downloads/vendor/freefall
cd ~/Downloads/vendor/freefall && make venv      # FREEFALL_DIR points elsewhere if you like
```

Grant Screen Recording, Accessibility and Input Monitoring to the app that starts the server
(Terminal or VS Code). Then pick a mode under **Sources → Control this Mac**; only you set it,
never the model:
- **Off:** the tool refuses.
- **Dry run** (default): freefall plans clicks on your real screen and injects nothing.
- **Live:** real mouse and keyboard, after a confirmation. Esc twice stops it. Live actions run
  only when you press Run, never from the gate (its own clicks would fire the gate again). Its
  input is closed, so anything freefall asks about first (sending, deleting, paying, passwords,
  quitting an app) is refused.

### Hand control

The camera can also be a pointer. The studio runs MediaPipe's hand tracker in the browser (21
landmarks, about 30 fps), reads the gesture and sends it over a local WebSocket; the server posts
macOS mouse and key events (Quartz).

| Gesture | Does |
|---|---|
| Index finger only | the cursor follows your fingertip |
| Pinch thumb + index | quick = click, twice quickly = double-click, pinch and move = drag; open to drop |
| Pinch thumb + middle | right-click |
| Index + middle up, move up or down | scroll |
| Point and hold still 1.2 s | marks that spot and listens: say what the agent should do there (or type it), and freefall does it at that point |
| Four fingers, quick slide left or right | next / previous desktop or full-screen app, like the trackpad (Ctrl+Left / Ctrl+Right); a dropdown switches it to next / previous app instead |
| Four fingers held very still 2.5 s | pause or resume hand control |

A click lands where you were pointing just before the pinch closed (closing a pinch pulls the
fingertip), and a pinch only becomes a drag after it really moves. Point and speak uses the
browser's speech recognition (on-device when Chrome offers it, otherwise the browser's own
service); untick "Listen after I point" to type instead.

**Works over every app.** Click **Pop out camera** to move the camera and hand outline into a
small always-on-top window (Chrome's Document Picture-in-Picture). Tracking then keeps running at
full speed while the studio is covered: the camera stays visible in the pop-out, and a tiny
worker drives the loop, since browsers slow down timers and animation frames of covered pages
but not a worker's. Close the pop-out to put the camera back.

Pick a mode under **Sources → Hand control**: **Off**, **Show only** (tracked in the studio, no
mouse) or **On** (real cursor, after a confirmation). The dashed box on the camera is the part
of the image that maps to the whole screen. While hand control is on, the camera's gate is
paused so moving your hand does not wake the agent. Losing the hand, or half a second without a
message, always releases a held button. The WebSocket accepts only this app's own origin, so no
other website can drive the mouse. Grant **Accessibility** to the app that starts the server.

### Internal API for agents

Our Fetch.ai agents (`agents/`) run in their own process and call the studio over 127.0.0.1.
Every `/api/*` route needs `Authorization: Bearer $AGENT_API_TOKEN` (set it in `.env`;
`openssl rand -hex 32`). Work runs on the studio's single worker thread, so it never
interleaves with studio jobs, and agent requests never touch the studio's current page.

| Route | Does |
|---|---|
| `POST /api/sketch2site` (image, goal) | builds a page in a new session, publishes it, returns `{"job"}` |
| `GET /api/jobs/{id}` | `queued / running / done / error` and the result (`page_id`, `url`, `elements`) |
| `POST /api/sketch2site/{page_id}/edit` | applies an instruction to that page and republishes |
| `POST /api/memory/teach / recall / forget`, `GET /api/memory/list` | per-caller memory: datasets named from a hash of the caller's address, never the studio's own |
| `POST /api/gate/compare` (before, after, level) | stateless change check with the box in the image's own pixels; `?marked=1` adds a marked JPEG |

**Publishing.** Built pages are copied to `published/<id>/` and served by a separate tiny server
that serves nothing else (no listings, no dotfiles, strict CSP):

```bash
uv run python scripts/serve_published.py            # 127.0.0.1:8100
cloudflared tunnel --url http://127.0.0.1:8100      # expose ONLY this port; set PUBLIC_BASE_URL to the tunnel URL
```

Never tunnel port 8000: the studio has your camera, screen and Mac controls.

## Fetch.ai agents (Agentverse, ASI:One)

Three agents built with uAgents (`agents/`, its own uv project on Python 3.12), speaking the
Agent Chat Protocol (AgentChatProtocol 0.3.0) and published with their manifests, so they can be
found and used from ASI:One. They run **locally with a mailbox** because they call this studio.

| Agent | Send it | Get back |
|---|---|---|
| **Sketch2Site** | a photo of a paper sketch + what it is for; later, changes in words | a live link to the built page; updated links |
| **Brand Memory** | `brand: <fact>`, a question, `list`, `forget <id>` | saved ids, recalled facts (private per sender) |
| **Change Gate** | two images, or one at a time; `low` / `medium` / `high` | changed yes/no, how much, and where |

Run them:

```bash
# 1. the studio (repo root) and the public page server
uv run uvicorn app.server:app --host 127.0.0.1 --port 8000
uv run python scripts/serve_published.py
cloudflared tunnel --url http://127.0.0.1:8100     # put the URL in PUBLIC_BASE_URL in .env

# 2. the agents (seeds in agents/.env, see agents/.env.example; AGENT_API_TOKEN comes from .env)
cd agents && uv sync && uv run python run.py
```

Then for each agent: open the inspector link it prints → **Connect** → **Mailbox**; on its
Agentverse page set the name and handle (the README comes from `agents/profiles/`), and click
**Chat with Agent** to try it from ASI:One. `uv run python print_addresses.py` prints the three
addresses; `agents/MARKETPLACE.md` has the listings. Tests: `cd agents && uv run --group dev pytest`.

## Measured

| Step | Time |
|---|---|
| Read a frame (Claude Agent SDK) | ~5 s (17–75 s on the free model we started with) |
| Memory recall | ~1 s |
| Generate an image | ~5 s |
| Edit a photo (Codex) | 33–83 s |
| Build a page or app | 27–42 s |
| OS task, dry run (freefall) | 20–60 s |
| Gate check | every 0.7 s per source |

## Security

- The server binds to `127.0.0.1` only.
- Uploads are size-limited and verified with Pillow, and saved under our own names.
- The preview is a sandboxed iframe (`allow-scripts`, no same-origin) and talks to the app over
  checked `postMessage`.
- The UI renders data with `textContent` only.
- One manifest (`pyproject.toml` + `uv.lock`).
- No secrets in prompts or logs.
- External CLIs (`codex`, `gemini`) run by their full resolved path, with argument lists and no
  shell; image downloads accept https links only and are size-capped and verified.

Scan results:
- **Snyk Open Source:** 17 issues across 174 dependencies, all in Cognee's transitive
  dependencies (orjson, litellm, httpx, pillow, gunicorn, loguru, pyyaml, setuptools). Every
  flagged package is already at its latest version or pinned by Cognee, so there is no upgrade
  to take yet. (Snyk Code is not enabled for the org yet.)
- **Bandit:** 0 high; 3 medium (fixed https URLs in `urlopen`) and 6 low (subprocess with
  argument lists, no shell), all reviewed.

## Status and next

**Works today:**
- paper sketch → website or interactive app;
- camera + screen fused into one output;
- teach, correct and forget;
- sessions with full logs;
- generated images and real photo edits;
- actions on this Mac through freefall (dry run and live);
- hand control: point, click, double-click, right-click, drag, scroll, pause, point-and-speak,
  four-finger desktop switch (like the trackpad).

**Next:**
- whiteboard → slides;
- exposing the tool layer as a real MCP server.

## Layout

```
app/gate.py      pixel-difference gate, levels, change box
app/agent.py     the lead and the camera / screen agents, and their tools
app/pipeline.py  describe → recall → build / section edits, session story
app/page.py      section markers and the edit protocol
app/memory.py    the only module that talks to Cognee
app/sessions.py  SQLite sessions and event log
app/vision.py    model calls (Claude Agent SDK default; Codex, Gemini, AIsa)
app/images.py    image generation (flux-dev) and photo edits (Codex)
app/computer.py  OS control through freefall (off, dry run, live)
app/hand.py      gestures → macOS pointer and key events (Quartz)
app/server.py    FastAPI app, job runner and queue, sources, local-only guard
app/api.py       internal API for the agents (Bearer token)
scripts/serve_published.py  serves only published/ (the one public port)
ui/              studio UI, hand tracker (hand.js), click-to-edit script for previews
agents/          the three Fetch.ai agents (own uv project)
data/            sample brand guide and sketch vocabulary (fictional)
```
