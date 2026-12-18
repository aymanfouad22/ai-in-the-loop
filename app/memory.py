"""The only module that talks to Cognee: load sources, recall, teach, improve."""

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"

# Settings must be in the environment before cognee is imported.
load_dotenv(ROOT / ".env")
AISA_URL = "https://api.aisa.one/v1"
AISA_KEY = os.environ.get("AISA_API_TOKEN", "")

# Cognee's LLM and embeddings both go through AIsa (set both, or Cognee falls back to OpenAI).
# These two models need no paid AIsa balance. Changing the embedding model later means
# deleting .cognee_system/ and .data_storage/ and loading again (the dimensions change).
for name, value in {
    "LLM_PROVIDER": "custom",
    "LLM_MODEL": "openai/qwen3.7-flash",
    "LLM_ENDPOINT": AISA_URL,
    "LLM_API_KEY": AISA_KEY,
    "EMBEDDING_PROVIDER": "openai_compatible",
    "EMBEDDING_MODEL": "jina-embeddings-v5-text-small",
    "EMBEDDING_ENDPOINT": AISA_URL,
    "EMBEDDING_API_KEY": AISA_KEY,
    "EMBEDDING_DIMENSIONS": "1024",
    # Keep Cognee's databases in the project (gitignored), not inside .venv.
    "SYSTEM_ROOT_DIRECTORY": str(ROOT / ".cognee_system"),
    "DATA_ROOT_DIRECTORY": str(ROOT / ".data_storage"),
}.items():
    os.environ.setdefault(name, value)

import cognee  # noqa: E402
from cognee.modules.search.types import SearchType  # noqa: E402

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


async def recall(question, datasets=None, session_id=None, raw=False, top_k=5):
    """Ask memory a question. Returns a list of {"text", "dataset"} dicts.

    raw=False: Cognee answers the question from the graph (good for a person reading it).
    raw=True: the matching passages themselves, with no model in between (good as context
    for another model: exact wording, nothing lost, and faster).
    """
    # Without datasets, Cognee routes to a single best-matching dataset; search all sources.
    datasets = datasets or list(SOURCES)
    results = await cognee.recall(
        question,
        query_type=SearchType.CHUNKS if raw else None,
        datasets=datasets,
        session_id=session_id,
        top_k=top_k,
    )
    memories = []
    for result in results:
        text = getattr(result, "text", None) or getattr(result, "answer", None) or str(result)
        dataset = getattr(result, "dataset_name", None) or result.source
        memories.append({"text": text, "dataset": dataset})
    return memories


async def teach(fact, dataset="vocabulary"):
    """Store a new fact the user taught the agent, in the permanent graph.

    Skips Cognee's automatic self-improvement pass so a single sentence is stored quickly.
    """
    await cognee.remember(f"Taught by the user: {fact}", dataset_name=dataset,
                          self_improvement=False)


LEARNED_PREFIXES = ("Taught by the user:", "Correction from the user:")


async def learned(dataset="vocabulary"):
    """Everything the user taught or corrected, newest first: [{"id", "text"}]."""
    sets = await cognee.datasets.list_datasets()
    match = next((s for s in sets if s.name == dataset), None)
    if not match:
        return []
    storage = Path(os.environ["DATA_ROOT_DIRECTORY"]).resolve()
    items = []
    for row in await cognee.datasets.list_data(match.id):
        path = Path(str(row.raw_data_location).removeprefix("file://")).resolve()
        if storage not in path.parents or not path.exists():  # only read Cognee's own storage
            continue
        text = path.read_text(errors="replace").strip()
        if text.startswith(LEARNED_PREFIXES):
            items.append({"id": str(row.id), "text": text})
    return items


async def forget(item_id, dataset="vocabulary"):
    """Delete one taught or corrected fact from memory (Cognee forget)."""
    known = {item["id"] for item in await learned(dataset)}
    if item_id not in known:  # only facts the user taught can be forgotten here
        raise ValueError("unknown item")
    import uuid

    return await cognee.forget(data_id=uuid.UUID(item_id), dataset=dataset)


async def correct(what_was_wrong, dataset="vocabulary"):
    """The user said an output was wrong: store the correction, then let Cognee refine the
    graph from it (improve), so later answers take the correction into account."""
    await cognee.remember(f"Correction from the user: {what_was_wrong}", dataset_name=dataset,
                          self_improvement=False)
    return await cognee.improve(dataset)


# Agents (agents/) store memories for other people: each caller gets its own datasets, named
# from a hash of its address, so buyers never see each other's memories or the studio's own
# "brand" and "vocabulary" datasets.
TENANT_KINDS = ("brand", "vocabulary")


def tenant_dataset(tenant, kind):
    import hashlib

    if kind not in TENANT_KINDS:
        raise ValueError(f"kind must be one of {TENANT_KINDS}")
    return f"{kind}_{hashlib.sha256(tenant.encode()).hexdigest()[:16]}"


async def tenant_recall(tenant, question, top_k=5):
    """Recall only from this caller's own datasets (none yet: nothing to recall)."""
    names = {s.name for s in await cognee.datasets.list_datasets()}
    mine = [tenant_dataset(tenant, kind) for kind in TENANT_KINDS if tenant_dataset(tenant, kind) in names]
    if not mine:
        return []
    return await recall(question, datasets=mine, raw=True, top_k=top_k)

