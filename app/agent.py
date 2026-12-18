"""The agents: a lead that talks to the user and hands work to two specialists.

- lead: the user's first contact. Reads what happened (a message, a gate change, Run) and either
  answers the user, or delegates a task to a specialist, then reports back.
- camera agent: outputs from what the camera (or an upload) shows: a website or app from a doodle,
  generated and edited images, changes to the output.
- screen agent: reads the screen and acts on this Mac (freefall), including at a spot the user
  pointed at with hand control.

Tools are described MCP-style (name, description, input schema) and called by the model one at a
time with JSON. Every step (agent, thought, tool, args, result) goes into the session log.
"""

import asyncio
import json
from pathlib import Path
import time

from app import computer, hand, images, memory, pipeline, sessions, vision

MAX_STEPS = 7        # per specialist task
LEAD_STEPS = 4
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
    {"name": "edit_output", "description": "Change the existing output by words alone (no new "
     "drawing), e.g. 'make the header darker'. Ends the task.", "input_schema": {"instruction": "the change"}},
    {"name": "finish", "description": "Stop without producing anything (nothing relevant "
     "changed). Ends the task.", "input_schema": {"reason": "text"}},
]

TEAM = {
    "camera": {
        "role": "You are the camera agent. You turn what the camera or an upload shows (paper "
                "sketches, doodles, whiteboards, photos) into the output: a website, an app or a "
                "game, and real images for it.",
        "tools": ["look", "recall", "history", "generate_image", "edit_image", "build_from", "edit_output", "finish"],
        "ends": {"build_from", "edit_output", "finish"},
    },
    "screen": {
        "role": "You are the screen agent. You read what is on the shared screen and act on this "
                "Mac through the computer tool (open apps, click, type, move files).",
        "tools": ["look", "recall", "history", "computer", "finish"],
        "ends": {"computer", "finish"},
    },
}

LEAD_TOOLS = [
    {"name": "delegate", "description": "Give one specialist one concrete task and wait for its "
     "result. camera: outputs from the camera or uploads (website/app from a doodle, images, "
     "changes to the output). screen: reading the screen and acting on this Mac.",
     "input_schema": {"agent": "camera | screen", "task": "what to do, in one or two sentences"}},
    {"name": "reply", "description": "Say something to the user in the chat: answer a question, "
     "ask what they mean, or report what the team did.", "input_schema": {"text": "the message"}},
    {"name": "history", "description": "The last events of this session.", "input_schema": {}},
    {"name": "finish", "description": "Stop: nothing (more) to do.", "input_schema": {"reason": "text"}},
]




def tool_list(names=None, tools=None):
    tools = tools or [t for t in TOOLS if names is None or t["name"] in names]
    return "\n".join(f"- {t['name']}({json.dumps(t['input_schema'])}): {t['description']}" for t in tools)


def _ask(prompt):
    """One tool choice from the model (AGENT_BACKEND). Returns (call dict, backend)."""
    backend = vision.agent_backend()
    try:
        return vision.ask_json(prompt, max_tokens=400, backend=backend), backend
    except Exception as error:  # a reply that is not JSON: the caller uses its default
        return {"thought": f"(could not read the model's reply: {error})"}, backend


def why(trigger, message):
    if message:
        return f'the user wrote to you: "{message}"'
    return f"the gate saw a settled change on the {trigger}" if trigger else "the user pressed Run"


async def run(session_id, goal, sources, trigger=None, use_memory=True, message=None):
    """The lead. sources: {name: {"frame", "updated", "changed", "change"}}; message: the user's
    chat message when they wrote one. Returns the last specialist result (or the lead's reply)."""
    _images.clear()
    _trigger["gate"] = bool(trigger) and not message
    sessions.log(session_id, "agent started", source=trigger,
                 detail={"goal": goal, "trigger": why(trigger, message)})
    steps, last = [], {"mode": "none", "note": "nothing to do"}
    pointed = hand.marked_text()
    for _ in range(LEAD_STEPS):
        prompt = (
            "You lead a small team of agents working for the user, and you are the one who talks "
            "to the user.\n"
            f"The session goal: {goal}\n"
            f"Why you are running: {why(trigger, message)}\n\n"
            f"{pipeline.story_text()}"
            f"Live sources: {json.dumps(source_summary(sources))}\n"
            + (f"The user is pointing at: {pointed}\n" if pointed else "")
            + f"\nYour tools:\n{tool_list(tools=LEAD_TOOLS)}\n\n"
            f"Steps so far:\n{json.dumps(steps, indent=1) if steps else 'none'}\n\n"
            "Decide quickly. Work for an output (website, app, images, changes to them) goes to "
            "camera; actions on the Mac go to screen. A camera change usually means new drawing "
            "for the camera agent. If the user asked a question or it is unclear what they want, "
            "reply instead of guessing. After a delegated task is done, finish, or reply once if "
            "the user wrote to you. Reply with JSON only: "
            '{"thought": "<one sentence>", "tool": "<name>", "args": {...}}'
        )
        call, backend = _ask(prompt)
        tool, args = call.get("tool"), call.get("args") or {}
        if tool not in {t["name"] for t in LEAD_TOOLS}:
            if steps:  # already did something: stop
                tool, args = "finish", {"reason": "done"}
            else:      # the old default: the camera agent works on the most recent source
                tool, args = "delegate", {"agent": "camera", "task": message or "update the output from the latest frame"}
            call["thought"] = (call.get("thought") or "") + " (no valid choice; using the default)"

        if tool == "delegate":
            name = args.get("agent") if args.get("agent") in TEAM else "camera"
            result = await run_specialist(name, args.get("task") or goal, session_id, goal, sources,
                                          trigger, use_memory)
            last = result
            outcome = short(result)
        elif tool == "reply":
            text = (args.get("text") or "").strip()[:1500]
            sessions.log(session_id, "lead says", detail={"text": text})
            last = {"mode": "none", "note": text}
            outcome = "said to the user"
        elif tool == "history":
            outcome = [f"{e['kind']} {e['source'] or ''}".strip() for e in sessions.events(session_id, 15)]
        else:
            outcome = args.get("reason", "done")
        step = {"agent": "lead", "thought": call.get("thought", ""), "tool": tool, "args": args,
                "result": outcome, "backend": backend}
        steps.append(step)
        sessions.log(session_id, f"lead: {tool}", source=args.get("agent"), detail=step)
        if tool in ("finish", "reply"):  # a reply ends the turn: the user writes again to continue
            break
    return {**last, "lead_steps": steps}


async def run_specialist(name, task, session_id, goal, sources, trigger=None, use_memory=True):
    """One specialist works on one task with its own tools."""
    member = TEAM[name]
    steps = []
    pointed = hand.marked_text() if name == "screen" else None
    sessions.log(session_id, f"{name} agent started", detail={"task": task})
    for _ in range(MAX_STEPS):
        prompt = (
            f"{member['role']}\n"
            f"The session goal: {goal}\n"
            f"Your task from the lead: {task}\n\n"
            f"{pipeline.story_text()}"
            f"Live sources: {json.dumps(source_summary(sources))}\n"
            + (f"The user is pointing at: {pointed}\n" if pointed else "")
            + f"\nTools:\n{tool_list(member['tools'])}\n\n"
            f"Steps so far:\n{json.dumps(steps, indent=1) if steps else 'none'}\n\n"
            "Pick the source that serves the task. You may look at another live source once for "
            "context to pass in notes. Keep it short: every step costs time. "
            "Reply with JSON only: "
            '{"thought": "<one sentence>", "tool": "<name>", "args": {...}}'
        )
        call, backend = _ask(prompt)
        tool, args = call.get("tool"), call.get("args") or {}
        if tool not in member["tools"]:
            tool, args = _default(name, sources, trigger, task)
            call["thought"] = (call.get("thought") or "") + " (no valid tool; using the default)"
        result = await call_tool(tool, args, session_id, goal, sources, use_memory)
        step = {"agent": name, "thought": call.get("thought", ""), "tool": tool, "args": args,
                "result": short(result), "backend": backend}
        steps.append(step)
        sessions.log(session_id, f"tool: {tool}", source=args.get("source"), detail=step)
        if tool in member["ends"]:
            return {**(result if isinstance(result, dict) else {"mode": "none", "note": str(result)}),
                    "agent_steps": steps}
    tool, args = _default(name, sources, trigger, task)
    result = await call_tool(tool, args, session_id, goal, sources, use_memory)
    return {**(result if isinstance(result, dict) else {"mode": "none", "note": str(result)}),
            "agent_steps": steps}


def _default(name, sources, trigger, task):
    """What a specialist does when the model gives no valid tool (or runs out of steps)."""
    if name == "camera" and sources:
        return "build_from", {"source": default_source(sources, trigger)}
    return "finish", {"reason": f"could not decide how to do: {task}"}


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
    if tool == "edit_output":
        instruction = (args.get("instruction") or "").strip()
        if not instruction:
            return "error: say what to change"
        try:
            record = await pipeline.run(None, instruction=instruction, use_memory=use_memory, session_id=session_id)
        except ValueError as error:  # nothing built yet
            return f"error: {error}"
        sessions.log(session_id, f"output {record['mode']}", detail={
            k: record.get(k) for k in ("mode", "scene", "edits", "note", "timings")})
        return record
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
