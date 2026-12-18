"""The agent: given the session goal, it reasons about which source to use and acts through tools.

Tools are described MCP-style (name, description, input schema) and called by the model one
at a time with JSON. Every step (thought, tool, args, result) goes into the session log.
Sources are whatever the user has live: the camera, the screen, uploads.
"""

import json
from pathlib import Path
import time

import asyncio

from app import computer, images, memory, pipeline, sessions, vision

MAX_STEPS = 7
MAX_IMAGES = 3
_images = []  # images generated in the current run: (file, what it shows)
_trigger = {}  # what started the current run

TOOLS = [
    {"name": "look", "description": "Describe what one source shows right now (a vision call, "
     "about 5 s). Only for a source you will NOT build from, to read context (text, a "
     "reference design) from it. Never look at the source you build from: build_from looks "
     "at it itself.", "input_schema": {"source": "camera | screen | upload"}},
    {"name": "recall", "description": "Ask the user's long-term memory (Cognee: their sketch "
     "vocabulary, brand, past corrections).", "input_schema": {"question": "text"}},
    {"name": "history", "description": "The last events of this session (what was already "
     "built or changed).", "input_schema": {}},
    {"name": "generate_image", "description": "Create a real image for the output (a hero photo, "
     "product shot, illustration) instead of a grey placeholder, about 5 s each, at most 3 per run. "
     "Describe exactly what it shows. Call it before build_from; the build will use it.",
     "input_schema": {"prompt": "what the image shows, style and lighting", "name": "short-id like hero"}},
    {"name": "edit_image", "description": "Edit a real photo while keeping everything else identical "
     "(remove or replace an object, recolour, change the background). The input is a live source's "
     "latest frame or an earlier generated asset. Slow: about 1-2 minutes. Then call build_from.",
     "input_schema": {"source": "camera | screen | upload | assets/<file>", "instruction": "the change",
                      "name": "short-id like edited-photo"}},
    {"name": "computer", "description": "Do something on this Mac (open an app, click, type, "
     "fill a form) when the goal asks for an action on the computer rather than built output. "
     "Runs freefall, which watches the screen and uses mouse and keyboard; the user decides "
     "whether it is a dry run or live. Slow: up to a few minutes. Describe one concrete task.",
     "input_schema": {"task": "what to do, e.g. 'open Safari and search for winter blend coffee'"}},
    {"name": "build_from", "description": "Produce or update the output from one source's latest "
     "frame. It looks at the frame itself. Put anything learned from other sources in notes. "
     "Ends the run.", "input_schema": {"source": "camera | screen | upload", "notes": "optional text"}},
    {"name": "finish", "description": "Stop without producing anything (nothing relevant "
     "changed). Ends the run.", "input_schema": {"reason": "text"}},
]


def tool_list():
    return "\n".join(f"- {t['name']}({json.dumps(t['input_schema'])}): {t['description']}" for t in TOOLS)


async def run(session_id, goal, sources, trigger=None, use_memory=True):
    """sources: {name: {"frame": path, "updated": time, "changed": time, "change": fraction}}."""
    steps = []
    _images.clear()
    _trigger["gate"] = bool(trigger)
    sessions.log(session_id, "agent started", source=trigger,
                 detail={"goal": goal, "trigger": trigger or "you pressed Run"})

    for _ in range(MAX_STEPS):
        prompt = (
            "You are an agent that turns what the user is working on into digital output.\n"
            f"The session goal: {goal}\n"
            f"Why you are running: {f'the gate saw a settled change on the {trigger}' if trigger else 'the user asked you to run'}\n\n"
            f"{pipeline.story_text()}"
            f"Live sources: {json.dumps(source_summary(sources))}\n\n"
            f"Tools:\n{tool_list()}\n\n"
            f"Steps so far:\n{json.dumps(steps, indent=1) if steps else 'none'}\n\n"
            "Pick the source that serves the goal (e.g. a paper sketch on the camera for a "
            "website; a screen showing a reference or a document for context). If another "
            "source is live, you may look at it once for content (text, prices, references) to "
            "pass in notes; then call build_from. If the goal is an action on this computer, use "
            "computer, then finish. Keep it short: every step costs time. "
            "Reply with JSON only: "
            '{"thought": "<one sentence>", "tool": "<name>", "args": {...}}'
        )
        try:
            backend = vision.agent_backend()
            call = vision.ask_json(prompt, max_tokens=400, backend=backend)
        except Exception as error:  # a reply that is not JSON: stop reasoning, use the default
            call = {"thought": f"(could not read the model's reply: {error})"}
        tool, args = call.get("tool"), call.get("args") or {}
        if tool not in {t["name"] for t in TOOLS}:
            tool, args = "build_from", {"source": default_source(sources, trigger)}
            call["thought"] = (call.get("thought") or "") + " (no valid tool; using the most recent source)"

        result = await call_tool(tool, args, session_id, goal, sources, use_memory)
        step = {"thought": call.get("thought", ""), "tool": tool, "args": args, "result": short(result),
                "backend": backend}
        steps.append(step)
        sessions.log(session_id, f"tool: {tool}", source=args.get("source"), detail=step)
        if tool in ("build_from", "finish"):
            return {**(result if isinstance(result, dict) else {}), "agent_steps": steps}

    # Out of steps: build from the most relevant source anyway.
    result = await call_tool("build_from", {"source": default_source(sources, trigger)},
                             session_id, goal, sources, use_memory)
    return {**(result if isinstance(result, dict) else {"mode": "none", "note": str(result)}),
            "agent_steps": steps}


async def call_tool(tool, args, session_id, goal, sources, use_memory):
    source = args.get("source")
    if tool in ("look", "build_from") and source not in sources:
        return f"error: no source named '{source}'. Live sources: {list(sources) or 'none'}"
    if tool == "look":
        return vision.ask("Describe briefly what this image shows (what kind of work, main "
                          "content, any readable text).", sources[source]["frame"], max_tokens=400)
    if tool == "recall":
        found = await memory.recall(args.get("question", goal), datasets=["vocabulary", "brand"],
                                    session_id=session_id, raw=True)
        return [m["text"][:400] for m in found]
    if tool == "history":
        return [f"{e['kind']} {e['source'] or ''}".strip() for e in sessions.events(session_id, 15)]
    if tool == "build_from":
        parts = []
        if args.get("notes"):
            parts.append(f"Context from other sources: {args['notes']}")
        if _images:
            parts.append("Use these generated images (relative paths) instead of placeholders: " + "; ".join(
                f"assets/{file} shows {what}" for file, what in _images))
        frame = sources[source].get("marked") or sources[source]["frame"]  # the gate's boxed frame
        record = await pipeline.run(frame, goal=goal, use_memory=use_memory, session_id=session_id,
                                    context=". ".join(parts) or None)
        sessions.log(session_id, f"output {record['mode']}", source=source, detail={
            k: record.get(k) for k in ("mode", "scene", "edits", "note", "timings")}, image=frame)
        return record
    if tool == "generate_image":
        if len(_images) >= MAX_IMAGES:
            return "error: image limit for this run reached; call build_from now"
        prompt = (args.get("prompt") or "").strip()
        if not prompt:
            return "error: give a prompt"
        folder = pipeline.WORK_DIR / "website" / "assets"
        file = images.generate(prompt, folder, args.get("name"))
        _images.append((file, prompt[:160]))
        return f"saved assets/{file}"
    if tool == "edit_image":
        if len(_images) >= MAX_IMAGES:
            return "error: image limit for this run reached; call build_from now"
        folder = pipeline.WORK_DIR / "website" / "assets"
        target = args.get("source") or ""
        if target.startswith("assets/"):
            path = folder / images.safe_name(Path(target).stem)
            path = path.with_suffix(".jpg")
        elif target in sources:
            path = Path(sources[target]["frame"])  # the clean latest frame, not the gate's boxed copy
        else:
            return f"error: unknown image '{target}'. Use a live source ({list(sources)}) or assets/<file>"
        if not path.is_file():
            return f"error: {target} has no image yet"
        instruction = (args.get("instruction") or "").strip()
        if not instruction:
            return "error: say what to change"
        file = images.edit(path, instruction, folder, args.get("name") or "edited")
        _images.append((file, f"{target} edited: {instruction[:120]}"))
        return f"saved assets/{file}"
    if tool == "computer":
        if computer.mode == "live" and _trigger.get("gate"):
            # Its own clicks change the screen and would fire the gate again: a loop.
            return {"mode": "live", "ok": False, "result": "refused: live OS actions run only when "
                    "the user presses Run, never from the gate. Call finish."}
        outcome = await asyncio.to_thread(computer.run, args.get("task") or "")
        sessions.log(session_id, f"computer {outcome['mode']}", detail={"task": args.get("task"), **outcome})
        return outcome
    if tool == "finish":
        return {"mode": "none", "note": args.get("reason", "nothing to do")}


def source_summary(sources):
    now = time.time()
    return {name: {"seconds since last change": round(now - s["changed"]) if s.get("changed") else None,
                   "last change": f"{s.get('change', 0):.1%}"} for name, s in sources.items()}


def default_source(sources, trigger):
    if trigger in sources:
        return trigger
    return max(sources, key=lambda name: sources[name].get("changed") or 0) if sources else None


def short(result):
    if isinstance(result, dict):
        return {k: result[k] for k in ("mode", "scene", "note", "edits") if k in result} or str(result)[:300]
    return result if isinstance(result, list) else str(result)[:600]
