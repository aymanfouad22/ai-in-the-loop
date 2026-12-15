"""The only module that talks to Cognee: load sources, recall, teach, improve."""

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"

# Settings must be in the environment before cognee is imported.
load_dotenv(ROOT / ".env")
# Keep Cognee's databases in the project (gitignored), not inside .venv.
os.environ.setdefault("SYSTEM_ROOT_DIRECTORY", str(ROOT / ".cognee_system"))
os.environ.setdefault("DATA_ROOT_DIRECTORY", str(ROOT / ".data_storage"))

import cognee  # noqa: E402

# One dataset per source, so every recalled memory can name where it came from.
SOURCES = {
    "brand": "brand_guide.md",
    "vocabulary": "sketch_vocabulary.md",
}


async def load():
    """Store every sample source in its own dataset."""
    for dataset, filename in SOURCES.items():
        text = (DATA_DIR / filename).read_text()
        await cognee.remember(f"Source: {filename}\n\n{text}", dataset_name=dataset)
        print(f"Loaded {filename} into dataset '{dataset}'")


async def recall(question, datasets=None, session_id=None):
    """Ask memory a question. Returns a list of {"text", "dataset"} dicts."""
    # Without datasets, Cognee routes to a single best-matching dataset; search all sources.
    datasets = datasets or list(SOURCES)
    results = await cognee.recall(question, datasets=datasets, session_id=session_id)
    memories = []
    for result in results:
        text = getattr(result, "text", None) or getattr(result, "answer", None) or str(result)
        dataset = getattr(result, "dataset_name", None) or result.source
        memories.append({"text": text, "dataset": dataset})
    return memories


async def teach(fact, dataset="vocabulary", session_id=None):
    """Store a new fact the user taught the agent."""
    await cognee.remember(fact, dataset_name=dataset, session_id=session_id)


async def improve(dataset="vocabulary", session_ids=None):
    """Refine the graph from what was learned in these sessions."""
    return await cognee.improve(dataset, session_ids=session_ids)
