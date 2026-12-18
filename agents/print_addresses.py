"""Print the three agent addresses (for the submission form) without starting the agents."""

from uagents_core.identity import Identity

from common import seed

for name, env in (("Sketch2Site", "SKETCH2SITE_SEED"), ("Brand Memory", "BRAND_MEMORY_SEED"),
                  ("Change Gate", "CHANGE_GATE_SEED")):
    print(f"{name:13} {Identity.from_seed(seed(env), 0).address}")
