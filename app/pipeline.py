"""One frame in, one output out: see -> recall -> pick the scene -> build or edit.

The first frame builds the page. Later frames only describe what is NEW, recall only for that,
and apply small section edits (app/page.py) instead of regenerating everything.
"""

import asyncio
import json
import re
import time

from app import memory, page, vision
from app.scenes import OUT_DIR, SCENES

STATE_FILE = OUT_DIR / "state.json"  # what has been built so far
WORK_DIR = OUT_DIR


def use_workspace(directory):
    """Point state and outputs at one session's folder (the server runs one job at a time)."""
    global WORK_DIR, STATE_FILE
    WORK_DIR = directory
    STATE_FILE = directory / "state.json"
    for name, config in SCENES.items():
        if config:
            config["output"] = directory / name / "index.html"

DESCRIBE_RULES = (
    "Describe it literally. Do NOT interpret what the shapes mean.\n"
    "Shapes that touch or sit right next to each other form ONE element: describe them "
    "together, e.g. 'box with an arrow on its left and right sides', 'box with an X through "
    "it', 'circle with three lines inside'. Call triangles or arrowheads 'arrows'.\n"
    "A thick red rectangle, if present, is a marker added by the system around what changed; "
    "it is NOT part of the drawing, never describe it as an element.\n"
    'Return {"surface": "<what the drawing is on, e.g. white paper, whiteboard>", '
    '"elements": [{"shape": "<literal description>", "position": "<where, e.g. top-left>", '
    '"text": "<any handwritten words, or empty>"}]}'
)

SECTION_RULES = (
    "- Wrap each part in <!-- section:id --> ... <!-- /section:id --> (short lowercase ids). "
    "A game, tool or app is ONE section."
)


async def run(image_path=None, goal=None, instruction=None, use_memory=True, session_id=None,
              rebuild=False, context=None):
    """Process one frame, or a written instruction for the current page.

    image_path: a photo of the work (None = text-only instruction on the current page).
    goal: what the user wants overall. It is saved, so later frames keep working toward it.
    instruction: a one-off change in words ("add a FAQ"); used once, never saved as the goal.
    context: extra facts for this run only (notes from other sources, generated image paths);
        used in prompts, never saved, so it cannot change the goal or the "nothing new" check.
    Returns a record of what was seen, recalled, decided and written.
    """
    timings = {}
    clock = time.time()

    def lap(step):
        nonlocal clock
        timings[step] = round(time.time() - clock, 1)
        clock = time.time()

    state = load_state() or {}
    goal = goal or state.get("goal")
    config = SCENES.get(state.get("scene"))
    editing = bool(not rebuild and config and config["output"].exists())
    instruction_only = image_path is None
    if instruction_only and not (editing and instruction):
        raise ValueError("A text-only instruction needs an existing page and an instruction.")

    if instruction_only:
        seen = {"surface": "none (written instruction only)", "elements": []}
    elif editing:
        seen = describe_new(image_path, state["elements"])
    else:
        seen = vision.ask_json(
            "You are looking at a photo of someone's work (a paper sketch, a whiteboard, "
            "sticky notes, or a photo). " + DESCRIBE_RULES,
            image_path,
        )
    lap("describe")

    mode = "instruction" if instruction_only else ("edit" if editing else "build")
    record = {"image": str(image_path) if image_path else None, "goal": goal,
              "instruction": instruction, "mode": mode, "seen": seen}
    if mode == "edit" and not seen["elements"] and not instruction and goal == state.get("goal"):
        record.update(scene=state["scene"], memories=[], output=str(config["output"]),
                      note="Nothing new in this frame.", timings=timings)
        return finish(record)

    saved_goal = goal
    goal = f"{goal}. {context}" if goal and context else (goal or context)  # prompts only
    wish = " ".join(part for part in (goal, instruction) if part)
    memories = await recall(seen, wish, session_id) if use_memory else []
    lap("recall")

    built = [name for name, config in SCENES.items() if config]
    if editing:
        scene = state["scene"]
    elif len(built) == 1:  # only one scene exists so far: no need to ask the model
        scene = built[0]
    else:
        scene = pick_scene(seen, memories, goal)
    lap("scene")
    config = SCENES.get(scene)
    record.update(scene=scene, memories=memories)
    elements = (state.get("elements", []) if editing else []) + seen["elements"]

    if not config:
        record.update(output=None, note=f"Scene '{scene}' is not built yet; nothing was generated.")
    elif editing and len(page.section_ids(config["output"].read_text())) <= 1:
        # The output is one unit (a game, a tool, an app): stacking new sections under it
        # would slice it apart, so rebuild the whole unit with every element and the story.
        record["note"] = "The output is one app, so it was rebuilt with the new elements inside it."
        build(config, {"surface": seen["surface"], "elements": elements}, memories, goal, instruction)
        save_state(scene, elements, saved_goal, step(seen, instruction))
        record["output"] = str(config["output"])
    elif editing:
        try:
            edits = edit(config, seen, memories, goal, instruction)
            record["edits"] = [{k: v for k, v in e.items() if k != "html"} for e in edits]
        except (ValueError, KeyError, json.JSONDecodeError) as error:
            record["note"] = f"Edit did not fit ({error}); rebuilt the page instead."
            build(config, {"surface": seen["surface"], "elements": elements}, memories, goal)
        save_state(scene, elements, saved_goal, step(seen, instruction))
        record["output"] = str(config["output"])
    else:
        build(config, seen, memories, goal)
        save_state(scene, elements, saved_goal, step(seen, instruction))
        record["output"] = str(config["output"])
    lap("build" if mode == "build" else "edit")

    record["timings"] = timings
    return finish(record)


def describe_new(image_path, built_elements):
    """Describe only the elements that are not built yet."""
    already = "; ".join(f"{e['shape']} ({e['position']})" for e in built_elements)
    return vision.ask_json(
        "You are looking at a photo of someone's work. These elements were already handled: "
        f"{already}. List ONLY elements that are new, i.e. not in that list. If nothing is new, "
        "return an empty elements list. " + DESCRIBE_RULES,
        image_path,
    )


async def recall(seen, goal, session_id):
    """Fetch the memory passages that matter for this frame, one query per source.

    Raw passages (not Cognee's summarized answer) go to the model as context: the exact
    wording of the user's vocabulary and brand rules, including anything taught later.
    """
    shapes = "; ".join(e["shape"] for e in seen["elements"]) or "nothing new"
    goal_part = f" The user's goal: {goal}." if goal else ""
    answers = await asyncio.gather(
        memory.recall(
            f"Drawn on {seen['surface']}: {shapes}.{goal_part} "
            "What kind of work is it, what do the shapes mean?",
            datasets=["vocabulary"], session_id=session_id, raw=True,
        ),
        memory.recall(
            "brand colors, fonts, buttons, components, logo text, tagline, voice",
            datasets=["brand"], session_id=session_id, raw=True,
        ),
    )
    # The same passage can match several queries; keep each once.
    unique = {m["text"]: m for answer in answers for m in answer}
    return list(unique.values())


def pick_scene(seen, memories, goal):
    """Decide which scene this frame is, using the recalled scene rules when there are any."""
    known = ", ".join(SCENES)
    decision = vision.ask_json(
        f"What we see: {json.dumps(seen)}\n"
        f"The user's goal: {goal or 'not given'}\n"
        f"What memory says: {json.dumps(memories)}\n"
        f'Which kind of work is this? Answer {{"scene": "<one of: {known}, unknown>"}}'
    )
    scene = decision.get("scene", "unknown")
    return scene if scene in SCENES else "unknown"


def rules_text(memories):
    if not memories:
        return "Memory: nothing relevant."
    return (
        "Memory (this user's own shape meanings and brand; they override your defaults):\n"
        + "\n\n".join(f"[from {m['dataset']}]\n{m['text']}" for m in memories)
    )


def goal_text(goal):
    """The goal, then the story so far."""
    return (f"Goal: {goal}\n\n" if goal else "") + story_text()


def elements_text(seen):
    items = seen.get("elements", [])
    if not items:
        return "On the paper: nothing new.\n\n"
    return "On the paper, top to bottom:\n" + "\n".join(
        f"- {e['shape']} ({e['position']})" + (f", text: '{e['text']}'" if e.get("text") else "")
        for e in items) + "\n\n"


def step(seen, instruction):
    new = [f"{e['shape']} ({e['position']})" + (f" with text '{e['text']}'" if e.get("text") else "")
           for e in seen.get("elements", [])]
    return {"time": time.strftime("%H:%M:%S"), "new": new, "instruction": instruction}


def story_text():
    """What the user did, step by step, so each run knows where the work is heading."""
    steps = (load_state() or {}).get("steps", [])
    if not steps:
        return ""
    lines = []
    for number, s in enumerate(steps, 1):
        parts = []
        if s["new"]:
            parts.append("drew " + "; ".join(s["new"]))
        if s.get("instruction"):
            parts.append(f"said: {s['instruction']}")
        lines.append(f"Step {number}: " + (", and ".join(parts) or "no change"))
    return "What the user has done so far, step by step:\n" + "\n".join(lines) + "\n\n"


def build(config, seen, memories, goal, instruction=None):
    """Generate the whole output file for this scene."""
    asked = f"The user also asked, for this update: {instruction}\n\n" if instruction else ""
    reply = vision.ask(
        f"{goal_text(goal)}{asked}{elements_text(seen)}{rules_text(memories)}\n\n"
        f"{config['goal']}\n{SECTION_RULES}\n\nReply with only the complete HTML document.",
        max_tokens=6000,
    )
    html = extract_html(reply, whole_page=True)
    config["output"].parent.mkdir(parents=True, exist_ok=True)
    config["output"].write_text(html)


def edit(config, seen, memories, goal, instruction=None):
    """Ask for small section edits and apply them to the existing page."""
    current = config["output"].read_text()
    if instruction and not seen["elements"]:
        what = f"The user wrote this instruction (no new drawing). Change the page to follow it: {instruction}"
        scope = ('Use "replace" with an existing id to change a section, "add" for new ones and '
                 '"remove" to delete one. Change only what the instruction asks for.')
    else:
        what = f"New elements were just drawn: {json.dumps(seen)}"
        scope = ('Usually that is one "add" per new element. Existing sections are already '
                 'correct: never "replace" or "remove" one unless a new element directly changes '
                 "it (for example, drawn on top of it).")
    reply = vision.ask(
        f"{config['goal']}\n\n{goal_text(goal)}The page already has these sections:\n"
        f"{page.outline(current)}\n\n{what}\n\n{rules_text(memories)}\n\n"
        f"Existing section ids: {', '.join(page.section_ids(current))}.\n{scope}\n\n"
        + page.EDIT_FORMAT,
        max_tokens=4000,
    )
    edits = page.parse_edits(reply)
    for change in edits:
        current = page.apply(current, change)
    config["output"].write_text(current)
    return edits


def extract_html(reply, whole_page=False):
    """The HTML inside a model reply, without code fences around it.

    Raises ValueError instead of returning "" for prose or a refusal, so an empty or broken
    file never overwrites a working page.
    """
    html = reply[reply.find("<") : reply.rfind(">") + 1] if "<" in reply else ""
    if not re.search(r"<[a-zA-Z!]", html):
        raise ValueError("the model did not return HTML")
    if whole_page and not re.search(r"<html|<body", html, re.I):
        raise ValueError("the model did not return a full HTML page")
    return html


def list_objects():
    """Every object the agent produced that can be edited on its own: (scene, id, summary)."""
    state = load_state() or {}
    config = SCENES.get(state.get("scene"))
    if not config or not config["output"].exists():
        return []
    current = config["output"].read_text()
    return [(state["scene"], line.split(":", 1)[0][2:], line.split(":", 1)[1].strip())
            for line in page.outline(current).splitlines()]


async def edit_object(object_id, instruction, use_memory=True, session_id=None):
    """Change exactly one produced object (a page section, later a slide or an image).

    Only that object's HTML goes to the model and only its replacement comes back, so the
    change is precise and fast.
    """
    timings, clock = {}, time.time()
    state = load_state() or {}
    config = SCENES.get(state.get("scene"))
    if not config or not config["output"].exists():
        raise ValueError("Nothing has been built yet.")
    current = config["output"].read_text()
    object_id = page.clean_id(object_id)
    original = page.section_html(current, object_id)

    memories = []
    if use_memory:
        memories = await memory.recall(
            f"{instruction} (for the {object_id} part) brand colors, fonts, components, voice",
            datasets=["brand", "vocabulary"], session_id=session_id, raw=True,
        )
    timings["recall"] = round(time.time() - clock, 1)
    clock = time.time()

    reply = vision.ask(
        f"This is one part ('{object_id}') of a generated page:\n{original}\n\n"
        f"Change it to follow this instruction exactly: {instruction}\n"
        "Change nothing else about it.\n\n"
        f"{goal_text(state.get('goal'))}{rules_text(memories)}\n\n"
        "Reply with only the full new HTML for this one part (Tailwind classes, no markers, "
        "no code fences).",
        max_tokens=3000,
    )
    html = extract_html(reply)
    updated = page.apply(current, {"action": "replace", "id": object_id, "html": html})
    config["output"].write_text(updated)
    timings["edit"] = round(time.time() - clock, 1)

    record = {"mode": "object", "object": object_id, "instruction": instruction,
              "scene": state["scene"], "memories": memories, "output": str(config["output"]),
              "timings": timings}
    return finish(record)


def load_state():
    return json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else None


def save_state(scene, elements, goal, new_step=None):
    steps = (load_state() or {}).get("steps", [])
    if new_step:
        steps = (steps + [new_step])[-20:]
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps({"scene": scene, "elements": elements, "goal": goal,
                                      "steps": steps}, indent=2))


def finish(record):
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    (WORK_DIR / "last_run.json").write_text(json.dumps(record, indent=2))
    return record
