"""One frame in, one output out: see -> recall -> pick the scene -> build or edit.

The first frame builds the page. Later frames only describe what is NEW, recall only for that,
and apply small section edits (app/page.py) instead of regenerating everything.
"""

import asyncio
import json
import time

from app import memory, page, vision
from app.scenes import OUT_DIR, SCENES

STATE_FILE = OUT_DIR / "state.json"  # what has been built so far

DESCRIBE_RULES = (
    "Describe it literally. Do NOT interpret what the shapes mean.\n"
    "Shapes that touch or sit right next to each other form ONE element: describe them "
    "together, e.g. 'box with an arrow on its left and right sides', 'box with an X through "
    "it', 'circle with three lines inside'. Call triangles or arrowheads 'arrows'.\n"
    'Return {"surface": "<what the drawing is on, e.g. white paper, whiteboard>", '
    '"elements": [{"shape": "<literal description>", "position": "<where, e.g. top-left>", '
    '"text": "<any handwritten words, or empty>"}]}'
)

SECTION_RULES = (
    "Wrap every part of the page (navigation, hero, carousel, text, buttons, footer...) in "
    "markers exactly like <!-- section:carousel --> ... <!-- /section:carousel -->, with short "
    "lowercase ids. Nothing visible may sit outside a section."
)


async def run(image_path, use_memory=True, session_id=None, rebuild=False):
    """Process one frame. Returns a record of what was seen, recalled, decided and written."""
    timings = {}
    clock = time.time()

    def lap(step):
        nonlocal clock
        timings[step] = round(time.time() - clock, 1)
        clock = time.time()

    state = load_state()
    config = SCENES.get(state.get("scene")) if state else None
    editing = bool(not rebuild and config and config["output"].exists())

    if editing:
        seen = describe_new(image_path, state["elements"])
    else:
        seen = vision.ask_json(
            "You are looking at a photo of someone's work (a paper sketch, a whiteboard, "
            "sticky notes, or a photo). " + DESCRIBE_RULES,
            image_path,
        )
    lap("describe")

    record = {"image": str(image_path), "mode": "edit" if editing else "build", "seen": seen}
    if editing and not seen["elements"]:
        record.update(scene=state["scene"], memories=[], output=str(config["output"]),
                      note="Nothing new in this frame.", timings=timings)
        return finish(record)

    memories = await recall(seen, session_id) if use_memory else []
    lap("recall")

    scene = state["scene"] if editing else pick_scene(seen, memories)
    lap("scene")
    config = SCENES.get(scene)
    record.update(scene=scene, memories=memories)

    if not config:
        record.update(output=None, note=f"Scene '{scene}' is not built yet; nothing was generated.")
    elif editing:
        try:
            edits = edit(config, seen, memories)
            record["edits"] = [{k: v for k, v in e.items() if k != "html"} for e in edits]
            save_state(scene, state["elements"] + seen["elements"])
        except (ValueError, KeyError, json.JSONDecodeError) as error:
            record["note"] = f"Edit did not fit ({error}); rebuilt the page instead."
            build(config, {"surface": seen["surface"], "elements": state["elements"] + seen["elements"]}, memories)
            save_state(scene, state["elements"] + seen["elements"])
        record["output"] = str(config["output"])
    else:
        build(config, seen, memories)
        save_state(scene, seen["elements"])
        record["output"] = str(config["output"])
    lap("build" if record["mode"] == "build" else "edit")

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


async def recall(seen, session_id):
    """Fetch the memory passages that matter for this frame, one query per source.

    Raw passages (not Cognee's summarized answer) go to the model as context: the exact
    wording of the user's vocabulary and brand rules, including anything taught later.
    """
    shapes = "; ".join(e["shape"] for e in seen["elements"])
    answers = await asyncio.gather(
        memory.recall(
            f"Drawn on {seen['surface']}: {shapes}. What kind of work is it, what do the shapes mean?",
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


def pick_scene(seen, memories):
    """Decide which scene this frame is, using the recalled scene rules when there are any."""
    known = ", ".join(SCENES)
    decision = vision.ask_json(
        f"What we see: {json.dumps(seen)}\n"
        f"What memory says: {json.dumps(memories)}\n"
        f'Which kind of work is this? Answer {{"scene": "<one of: {known}, unknown>"}}'
    )
    scene = decision.get("scene", "unknown")
    return scene if scene in SCENES else "unknown"


def rules_text(memories):
    if not memories:
        return "No memory is available; use your best guess for what each shape means."
    return (
        "What memory knows about this user (their own conventions and brand). These override "
        "your defaults: interpret every shape with the user's meaning and style the page with "
        "the user's brand.\n"
        + "\n\n".join(f"[from {m['dataset']}]\n{m['text']}" for m in memories)
    )


def build(config, seen, memories):
    """Generate the whole output file for this scene."""
    reply = vision.ask(
        f"{config['goal']}\n{SECTION_RULES}\n\nThe sketch, described literally: "
        f"{json.dumps(seen)}\n\n{rules_text(memories)}\n\nReply with only the complete HTML document.",
        max_tokens=6000,
    )
    html = reply[reply.find("<") : reply.rfind(">") + 1]  # drop any code fences around it
    config["output"].parent.mkdir(parents=True, exist_ok=True)
    config["output"].write_text(html)


def edit(config, seen, memories):
    """Ask for small section edits for the new elements and apply them to the existing page."""
    current = config["output"].read_text()
    reply = vision.ask_json(
        f"{config['goal']}\n\nThe page already has these sections:\n{page.outline(current)}\n\n"
        f"New elements were just drawn: {json.dumps(seen)}\n\n{rules_text(memories)}\n\n"
        f"Valid values for \"after\": {', '.join(page.section_ids(current))}, start, end.\n"
        'Return {"edits": [{"action": "add", "after": "cta", "id": "signup", "html": "<section '
        'class=...>...</section>"}]} (example values; use Tailwind classes, no markers). '
        'Usually that is one "add" per new element. Existing sections are '
        'already correct: never "replace" or "remove" one unless a new element directly changes '
        "it (for example, drawn on top of it)."
    )
    edits = reply["edits"]
    for change in edits:
        current = page.apply(current, change)
    config["output"].write_text(current)
    return edits


def load_state():
    return json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else None


def save_state(scene, elements):
    STATE_FILE.write_text(json.dumps({"scene": scene, "elements": elements}, indent=2))


def finish(record):
    OUT_DIR.mkdir(exist_ok=True)
    (OUT_DIR / "last_run.json").write_text(json.dumps(record, indent=2))
    return record
