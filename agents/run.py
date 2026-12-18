"""Run all three agents together (a uAgents Bureau), connected to Agentverse by mailbox.

They run here on the laptop (not hosted) because they call the AI in the Loop server on
127.0.0.1. Start the studio first (uv run uvicorn app.server:app --port 8000 in the repo root).

    cd agents && uv run python run.py
"""

import os

from uagents import Bureau
import uagents.asgi

# uAgents listens on 0.0.0.0 by default; mailbox agents need no inbound port, so stay local.
uagents.asgi.HOST = "127.0.0.1"

import brand_memory
import change_gate
import sketch2site

PORT = int(os.environ.get("AGENTS_PORT", "8010"))

if __name__ == "__main__":
    agents = [sketch2site.make_agent(), brand_memory.make_agent(), change_gate.make_agent()]
    bureau = Bureau(agents=agents, port=PORT)
    for agent in agents:
        print(f"{agent.name:14} {agent.address}")
        print(f"{'':14} inspector: https://agentverse.ai/inspect/?uri=http%3A//127.0.0.1%3A{PORT}&address={agent.address}")
    bureau.run()
