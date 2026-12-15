"""The agent: given the session goal, it reasons about which source to use and acts through tools.

Tools are described MCP-style (name, description, input schema) and called by the model one
at a time with JSON. Every step (thought, tool, args, result) goes into the session log.
Sources are whatever the user has live: the camera, the screen, uploads.
"""

import json
import time

from app import memory, pipeline, sessions, vision

MAX_STEPS = 5

TOOLS = [
    {"name": "list_sources", "description": "Which sources are live (camera, screen...), when each "
     "last changed and how much. Start here.", "input_schema": {}},
    {"name": "look", "description": "Describe what one source shows right now (a vision call, "
     "about 20 s). Use it to decide which source fits the goal, or to read context (text, a "
     "reference design) from a second source.", "input_schema": {"source": "camera | screen | upload"}},
    {"name": "recall", "description": "Ask the user's long-term memory (Cognee: their sketch "
     "vocabulary, brand, past corrections).", "input_schema": {"question": "text"}},
    {"name": "history", "description": "The last events of this session (what was already "
     "built or changed).", "input_schema": {}},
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
    sessions.log(session_id, "agent started", source=trigger,
                 detail={"goal": goal, "trigger": trigger or "you pressed Run"})

    for _ in range(MAX_STEPS):
        prompt = (
            "You are an agent that turns what the user is working on into digital output.\n"
            f"The session goal: {goal}\n"
            f"Why you are running: {f'the gate saw a settled change on the {trigger}' if trigger else 'the user asked you to run'}\n\n"
            f"Tools:\n{tool_list()}\n\n"
            f"Steps so far:\n{json.dumps(steps, indent=1) if steps else 'none'}\n\n"
            "Pick the source that serves the goal (e.g. a paper sketch on the camera for a "
            "website; a screen showing a reference or a document for context). If more than one "
            "source is live, look at the other ones too before building: they may hold content "
            "(text, prices, references) to pass in notes. Do not look at a source twice. "
            "Reply with JSON only: "
            '{"thought": "<one sentence>", "tool": "<name>", "args": {...}}'
        )
        try:
            call = vision.ask_json(prompt, max_tokens=400)
        except Exception as error:  # a reply that is not JSON: stop reasoning, use the default
            call = {"thought": f"(could not read the model's reply: {error})"}
        tool, args = call.get("tool"), call.get("args") or {}
        if tool not in {t["name"] for t in TOOLS}:
            tool, args = "build_from", {"source": default_source(sources, trigger)}
            call["thought"] = (call.get("thought") or "") + " (no valid tool; using the most recent source)"

        result = await call_tool(tool, args, session_id, goal, sources, use_memory)
        step = {"thought": call.get("thought", ""), "tool": tool, "args": args, "result": short(result)}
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
    if tool == "list_sources":
        now = time.time()
        return {name: {"seconds since frame": round(now - s["updated"]),
                       "seconds since last change": round(now - s["changed"]) if s.get("changed") else None,
                       "last change": f"{s.get('change', 0):.1%}"} for name, s in sources.items()} or "no live sources"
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
        notes = args.get("notes")
        full_goal = f"{goal}. Context from other sources: {notes}" if notes else goal
        frame = sources[source].get("marked") or sources[source]["frame"]  # the gate's boxed frame
        record = await pipeline.run(frame, goal=full_goal, use_memory=use_memory,
                                    session_id=session_id)
        sessions.log(session_id, f"output {record['mode']}", source=source, detail={
            k: record.get(k) for k in ("mode", "scene", "edits", "note", "timings")}, image=frame)
        return record
    if tool == "finish":
        return {"mode": "none", "note": args.get("reason", "nothing to do")}


def default_source(sources, trigger):
    if trigger in sources:
        return trigger
    return max(sources, key=lambda name: sources[name].get("changed") or 0) if sources else None


def short(result):
    if isinstance(result, dict):
        return {k: result[k] for k in ("mode", "scene", "note", "edits") if k in result} or str(result)[:300]
    return result if isinstance(result, list) else str(result)[:600]
