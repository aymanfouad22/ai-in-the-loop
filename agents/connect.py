"""Create the Agentverse mailboxes without the browser inspector.

The inspector page is https and talks to http://127.0.0.1:8010, which some browsers block
(local network access). It only POSTs your Agentverse key to each agent's /connect, and the
agent then proves its identity to Agentverse itself. This does the same POST from here.

Run with run.py already going in another terminal:
    uv run python connect.py
Needs AGENTVERSE_KEY in agents/.env (Agentverse -> profile -> API Keys). It is never printed.
"""

import os
import sys

import httpx
from uagents_core.identity import Identity

from common import seed

AGENTS = (("Sketch2Site", "SKETCH2SITE_SEED"), ("Brand Memory", "BRAND_MEMORY_SEED"),
          ("Change Gate", "CHANGE_GATE_SEED"))


def main():
    key = os.environ.get("AGENTVERSE_KEY", "").strip()
    if not key:
        sys.exit("Put AGENTVERSE_KEY=... in agents/.env first (Agentverse -> profile -> API Keys).")
    url = f"http://127.0.0.1:{os.environ.get('AGENTS_PORT', '8010')}/connect"
    ok = True
    for name, env in AGENTS:
        address = Identity.from_seed(seed(env), 0).address
        try:
            r = httpx.post(url, json={"user_token": key, "agent_type": "mailbox"},
                           headers={"x-uagents-address": address}, timeout=60)
            body = r.json()
        except httpx.ConnectError:
            sys.exit("Nothing on port 8010. Start the agents first: uv run python run.py")
        except ValueError:
            body = {"success": False, "detail": f"HTTP {r.status_code}"}
        if body.get("success"):
            print(f"{name:13} connected")
        else:
            ok = False
            print(f"{name:13} failed: {body.get('detail') or body}")
    if ok:
        print("Done. run.py should now log 'Mailbox access token acquired' for each agent.")


if __name__ == "__main__":
    main()
