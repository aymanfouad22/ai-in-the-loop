"""Sketch2Site: send a photo of a paper sketch (and what it is for), get back a live web page.

The page is built by the AI in the Loop studio on this laptop (vision -> layout -> HTML) and
published at a public URL. A text-only follow-up ("make the header darker") edits the last
page this sender made.
"""

from pathlib import Path

from uagents import Agent, Context

from common import avatar, RateLimit, Studio, chat_protocol, read_images, reply, seed

HOW_TO = ("Send me a photo of a paper sketch of a web page, with a sentence about what it is for "
          "(e.g. 'a landing page for my coffee shop'). I'll build it and send you a live link. "
          "Then send changes in words, like 'make the header darker'.")
LIMIT = RateLimit(5, 600)


async def respond(sender, text, images, studio, storage, say):
    """The agent's behaviour, free of uAgents so it can be tested with fakes."""
    if not images and not text:
        return await say(HOW_TO)
    if not LIMIT.allow(sender):
        return await say("That's 5 requests in 10 minutes. Please wait a few minutes and try again.")
    page_key = f"page:{sender}"

    if images:
        await say("Building your page (about 1 minute)...")
        started = await studio.post("/api/sketch2site", data={
            "goal": text or "a web page from this sketch", "job_ref": sender[:60]},
            files={"image": ("sketch.jpg", images[0], "image/jpeg")})
        state = await studio.wait(started["job"])
        if state["status"] != "done":
            return await say(f"I couldn't build that page: {state.get('error') or 'unknown error'}. "
                             "Try a clearer, well-lit photo of the sketch.")
        result = state["result"]
        storage.set(page_key, result["page_id"])
        parts = ", ".join(e for e in result.get("elements", [])[:6] if e)
        return await say(f"Your page is live: {result['url']}\n\nBuilt from: {parts or 'your sketch'}.\n\n"
                         "Send a change in words (e.g. 'make the header darker') to update it.")

    page_id = storage.get(page_key)
    if not page_id:
        return await say(HOW_TO)
    await say("Updating your page...")
    started = await studio.post(f"/api/sketch2site/{page_id}/edit", json={"instruction": text})
    state = await studio.wait(started["job"])
    if state["status"] != "done":
        return await say(f"I couldn't apply that change: {state.get('error') or 'unknown error'}.")
    return await say(f"Updated: {state['result']['url']}")


def make_agent(port=8011):
    agent = Agent(name="sketch2site", seed=seed("SKETCH2SITE_SEED"), port=port, mailbox=True,
                  publish_agent_details=True, handle_messages_concurrently=True,
                  readme_path=str(Path(__file__).parent / "profiles" / "sketch2site.md"),
                  avatar_url=avatar("sketch2site"),
                  description="Turns a photo of a paper sketch into a live web page.")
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
