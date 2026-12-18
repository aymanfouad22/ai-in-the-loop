"""Brand Memory: a private long-term memory for your brand, kept in a knowledge graph (Cognee).

Tell it facts ("brand: our colour is forest green"), ask questions later ("what font do we
use?"), list or forget what it knows. Every sender gets their own memory: one Agentverse
address never sees another's facts.
"""

from pathlib import Path
import re

from uagents import Agent, Context

from common import avatar, RateLimit, Studio, chat_protocol, reply, seed

HOW_TO = ("I remember facts about your brand and answer questions from them.\n"
          "- `brand: our main colour is forest green #1f5130` to save a fact\n"
          "- `what colour do we use?` to ask\n"
          "- `list` to see everything, `forget <id>` to delete one")
LIMIT = RateLimit(20, 600)


def parse_command(text):
    """Plain-text commands -> (action, argument). Simple on purpose: predictable for users."""
    stripped = text.strip()
    lowered = stripped.lower()
    match = re.match(r"^(remember|brand|save|note)\s*[:\-]\s*(.+)$", stripped, re.I | re.S)
    if match:
        return ("teach", match.group(2).strip())
    match = re.match(r"^(vocab|vocabulary|sketch)\s*[:\-]\s*(.+)$", stripped, re.I | re.S)
    if match:
        return ("teach-vocabulary", match.group(2).strip())
    match = re.match(r"^(forget|delete|remove)\s+([0-9a-f-]{8,36})\s*$", lowered)
    if match:
        return ("forget", match.group(2))
    if lowered in ("list", "list memories", "list facts", "what do you remember", "what do you know", "show all"):
        return ("list", None)
    if lowered in ("help", "?", "hi", "hello"):
        return ("help", None)
    return ("recall", stripped)


def clean(text):
    return re.sub(r"^(Taught by the user|Correction from the user):\s*", "", text.strip())


async def respond(sender, text, studio, say):
    if not LIMIT.allow(sender):
        return await say("That's a lot of requests at once. Please wait a few minutes.")
    action, argument = parse_command(text)
    if action == "help":
        return await say(HOW_TO)
    if action in ("teach", "teach-vocabulary"):
        kind = "vocabulary" if action == "teach-vocabulary" else "brand"
        saved = await studio.post("/api/memory/teach", json={"tenant": sender, "fact": argument, "kind": kind})
        return await say(f"Saved. (id `{saved.get('id')}`)" if saved.get("id") else "Saved.")
    if action == "forget":
        try:
            await studio.post("/api/memory/forget", json={"tenant": sender, "id": argument})
        except Exception:
            return await say("I don't have a fact with that id. Send `list` to see the ids.")
        return await say("Forgotten.")
    if action == "list":
        facts = (await studio.get("/api/memory/list", params={"tenant": sender}))["facts"]
        if not facts:
            return await say("I don't know anything about your brand yet.\n\n" + HOW_TO)
        lines = [f"{i}. {clean(f['text'])[:200]} (`{f['id']}`)" for i, f in enumerate(facts, 1)]
        return await say("What I remember:\n" + "\n".join(lines))
    found = (await studio.post("/api/memory/recall", json={"tenant": sender, "question": argument}))["memories"]
    if not found:
        return await say("I don't have anything about that yet. Teach me with `brand: ...`.")
    lines = [f"{i}. {clean(m)[:300]}" for i, m in enumerate(found[:5], 1)]
    return await say("From your brand memory:\n" + "\n".join(lines))


def make_agent(port=8012):
    agent = Agent(name="brand-memory", seed=seed("BRAND_MEMORY_SEED"), port=port, mailbox=True,
                  publish_agent_details=True, handle_messages_concurrently=True,
                  readme_path=str(Path(__file__).parent / "profiles" / "brand_memory.md"),
                  avatar_url=avatar("brand-memory"),
                  description="Private long-term brand memory: save facts, ask questions, forget.")
    studio = Studio()

    async def handle(ctx: Context, sender, text, msg):
        if not text:
            return await reply(ctx, sender, HOW_TO)
        await respond(sender, text, studio, lambda t: reply(ctx, sender, t))

    agent.include(chat_protocol(handle), publish_manifest=True)
    return agent


if __name__ == "__main__":
    import uagents.asgi

    uagents.asgi.HOST = "127.0.0.1"  # mailbox agents need no inbound port
    make_agent().run()
