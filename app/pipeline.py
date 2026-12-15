"""One frame in, one output out: see -> recall -> pick the scene -> build."""

import json
import time

from app import memory, vision
from app.scenes import OUT_DIR, SCENES

DESCRIBE_PROMPT = (
    "You are looking at a photo of someone's work (a paper sketch, a whiteboard, sticky notes, "
    "or a photo). Describe it literally. Do NOT interpret what the shapes mean.\n"
    "Shapes that touch or sit right next to each other form ONE element: describe them "
    "together, e.g. 'box with an arrow on its left and right sides', 'box with an X through "
    "it', 'circle with three lines inside'.\n"
    'Return {"surface": "<what the drawing is on, e.g. white paper, whiteboard>", '
    '"elements": [{"shape": "<literal description, e.g. box with an arrow on each side>", '
    '"position": "<where, e.g. top-left>", "text": "<any handwritten words, or empty>"}]}'
)


async def run(image_path, use_memory=True, session_id=None):
    """Process one frame. Returns a record of what was seen, recalled, decided and written."""
    started = time.time()
    seen = vision.ask_json(DESCRIBE_PROMPT, image_path)

    memories = []
    if use_memory:
        shapes = "; ".join(e["shape"] for e in seen["elements"])
        # One combined recall per frame: each recall takes tens of seconds.
        question = (
            f"I drew these shapes on {seen['surface']}: {shapes}. "
            "What kind of work is this (website, slides, tasks or photo edit) and what does each "
            "shape mean in my visual vocabulary? Also, what are the brand colors, fonts and "
            "button styles?"
        )
        memories = await memory.recall(question, session_id=session_id)

    scene = pick_scene(seen, memories)
    record = {"image": str(image_path), "seen": seen, "memories": memories, "scene": scene}

    config = SCENES.get(scene)
    if config:
        record["output"] = str(build(config, seen, memories))
    else:
        record["output"] = None
        record["note"] = f"Scene '{scene}' is not built yet; nothing was generated."

    record["seconds"] = round(time.time() - started, 1)
    OUT_DIR.mkdir(exist_ok=True)
    (OUT_DIR / "last_run.json").write_text(json.dumps(record, indent=2))
    return record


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


def build(config, seen, memories):
    """Ask the model for the output file for this scene and write it."""
    if memories:
        rules = "Rules from memory (follow them exactly):\n" + "\n".join(
            f"- [{m['dataset']}] {m['text']}" for m in memories
        )
    else:
        rules = "No memory is available; use your best guess for what each shape means."
    reply = vision.ask(
        f"{config['goal']}\n\nThe sketch, described literally: {json.dumps(seen)}\n\n{rules}\n\n"
        "Reply with only the complete HTML document.",
        max_tokens=6000,
    )
    html = reply[reply.find("<") : reply.rfind(">") + 1]  # drop any code fences around it
    config["output"].parent.mkdir(parents=True, exist_ok=True)
    config["output"].write_text(html)
    return config["output"]
