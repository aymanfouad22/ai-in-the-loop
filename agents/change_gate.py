"""Change Gate: did something meaningful change between two images, and where?

A pixel comparison (no AI model), the same filter AI in the Loop uses to decide when a camera
frame is worth an agent's attention. Send two images, or one image at a time and it compares
each with your previous one. Add "low", "medium" or "high" for how much change counts.
"""

import base64
import io
from pathlib import Path
import re

from PIL import Image
from uagents import Agent, Context

from common import avatar, RateLimit, Studio, chat_protocol, read_images, reply, seed

HOW_TO = ("Send me two images (before and after), or one image now and another later, and I'll "
          "tell you if something meaningful changed and where. Add `low`, `medium` or `high` "
          "for how big a change must be (default medium).")
LIMIT = RateLimit(30, 600)
THRESHOLDS = {"low": "0.5%", "medium": "1.5%", "high": "4%"}


def parse_level(text):
    match = re.search(r"\b(low|medium|high)\b", text.lower())
    return match.group(1) if match else "medium"


def small(jpeg):
    """A smaller copy to keep between messages (agent storage is a JSON file)."""
    image = Image.open(io.BytesIO(jpeg))
    image.thumbnail((960, 960))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=85)
    return base64.b64encode(out.getvalue()).decode()


def describe(result, size):
    level = result["level"]
    percent = f"{result['change'] * 100:.1f}%"
    if not result["changed"]:
        return f"No meaningful change ({percent} of the picture; the {level} filter needs {THRESHOLDS[level]})."
    text = f"Yes, it changed: {percent} of the picture (filter: {level})."
    if result.get("box"):
        x0, y0, x1, y1 = result["box"]
        w, h = size
        where = ("top" if (y0 + y1) / 2 < h / 3 else "bottom" if (y0 + y1) / 2 > 2 * h / 3 else "middle")
        side = ("left" if (x0 + x1) / 2 < w / 3 else "right" if (x0 + x1) / 2 > 2 * w / 3 else "centre")
        text += f"\nThe change is in the {where} {side}: x {x0}-{x1}, y {y0}-{y1} of a {w}x{h} image."
    return text


async def respond(sender, text, images, studio, storage, say):
    if not images:
        return await say(HOW_TO)
    if not LIMIT.allow(sender):
        return await say("That's a lot of comparisons at once. Please wait a few minutes.")
    level = parse_level(text)
    key = f"previous:{sender}"
    if len(images) >= 2:
        before, after = images[0], images[1]
    else:
        stored = storage.get(key)
        storage.set(key, small(images[0]))
        if not stored:
            return await say("Got the first image. Send the next one and I'll tell you what changed.")
        before, after = base64.b64decode(stored), images[0]
        # compare at the same size as the stored copy
        after = base64.b64decode(small(after))
    result = await studio.post("/api/gate/compare", data={"level": level}, files={
        "before": ("before.jpg", before, "image/jpeg"), "after": ("after.jpg", after, "image/jpeg")})
    if len(images) >= 2:
        storage.set(key, small(images[1]))
    size = Image.open(io.BytesIO(after)).size
    return await say(describe(result, size))


def make_agent(port=8013):
    agent = Agent(name="change-gate", seed=seed("CHANGE_GATE_SEED"), port=port, mailbox=True,
                  publish_agent_details=True,
                  readme_path=str(Path(__file__).parent / "profiles" / "change_gate.md"),
                  avatar_url=avatar("change-gate"),
                  description="Tells you if something meaningful changed between two images, and where.")
    studio = Studio()

    async def handle(ctx: Context, sender, text, msg):
        images = await read_images(ctx, msg)
        await respond(sender, text, images, studio, ctx.storage, lambda t: reply(ctx, sender, t))

    agent.include(chat_protocol(handle, accepts_images=True), publish_manifest=True)
    return agent


if __name__ == "__main__":
    import uagents.asgi

    uagents.asgi.HOST = "127.0.0.1"  # mailbox agents need no inbound port
    make_agent().run()
