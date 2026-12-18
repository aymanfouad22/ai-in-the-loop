"""Agent logic with a fake studio: no network, no Agentverse."""

import asyncio
import base64
import io
from uuid import uuid4

from PIL import Image, ImageDraw
import pytest
from uagents_core.contrib.protocols.chat import ChatMessage, Resource, ResourceContent, TextContent

import brand_memory
import change_gate
import common
import sketch2site


def jpeg(draw_box=None, size=(320, 240)):
    image = Image.new("RGB", size, "white")
    if draw_box:
        ImageDraw.Draw(image).rectangle(draw_box, fill="black")
    out = io.BytesIO()
    image.save(out, "JPEG")
    return out.getvalue()


def message(*resources):
    content = [TextContent(text="hi")]
    for uri, meta in resources:
        content.append(ResourceContent(resource_id=uuid4(), resource=Resource(uri=uri, metadata=meta)))
    return ChatMessage(content=content)


# --- image extraction -----------------------------------------------------------------------

def test_image_sources_reads_https_metadata_base64_and_storage():
    png = base64.b64encode(jpeg()).decode()
    msg = message(("https://example.com/a.jpg", {}),
                  ("", {"image_url": "https://example.com/b.jpg"}),
                  (f"data:image/jpeg;base64,{png}", {}),
                  ("agent-storage://agentverse.ai/v1/storage/abc", {"mime_type": "image/png"}))
    kinds = [kind for kind, _ in common.image_sources(msg)]
    assert kinds == ["url", "url", "data", "storage"]


def test_image_sources_rejects_file_wrong_data_and_remote_http():
    msg = message(("file:///etc/passwd", {}), ("data:text/plain;base64,aGVsbG8=", {}),
                  ("http://example.com/a.jpg", {}), ("http://127.0.0.1:8100/a.jpg", {}))
    assert common.image_sources(msg) == [("url", "http://127.0.0.1:8100/a.jpg")]


def test_to_jpeg_rejects_non_images():
    with pytest.raises(Exception):
        common.to_jpeg(b"not an image at all")
    assert common.to_jpeg(jpeg())[:2] == b"\xff\xd8"


def test_rate_limit():
    limit = common.RateLimit(2, 10)
    assert limit.allow("a", 0) and limit.allow("a", 1) and not limit.allow("a", 2)
    assert limit.allow("b", 2) and limit.allow("a", 11)


# --- fakes ----------------------------------------------------------------------------------

class Storage(dict):
    def set(self, key, value):
        self[key] = value


class FakeStudio:
    def __init__(self, replies):
        self.replies, self.calls = replies, []

    async def post(self, path, json=None, files=None, data=None):
        self.calls.append(("post", path, json, data))
        return self.replies[path]

    async def get(self, path, params=None):
        self.calls.append(("get", path, params))
        return self.replies[path]

    async def wait(self, job, every=3, limit=300):
        return self.replies[f"job:{job}"]


def run(coro):
    said = []

    async def say(text):
        said.append(text)

    asyncio.run(coro(say))
    return said


# --- Sketch2Site ------------------------------------------------------------------------------

def test_sketch2site_builds_then_edits():
    studio = FakeStudio({
        "/api/sketch2site": {"job": "j1"},
        "job:j1": {"status": "done", "result": {"page_id": "p1", "url": "https://x/p1/", "elements": ["hero", "cta"]}},
        "/api/sketch2site/p1/edit": {"job": "j2"},
        "job:j2": {"status": "done", "result": {"url": "https://x/p1/"}},
    })
    storage = Storage()
    said = run(lambda say: sketch2site.respond("agent1qa", "coffee site", [jpeg()], studio, storage, say))
    assert said[0].startswith("Building") and "https://x/p1/" in said[1] and storage["page:agent1qa"] == "p1"
    said = run(lambda say: sketch2site.respond("agent1qa", "darker header", [], studio, storage, say))
    assert said == ["Updating your page...", "Updated: https://x/p1/"]
    assert studio.calls[-1][2] == {"instruction": "darker header"} if studio.calls[-1][0] == "post" else True


def test_sketch2site_explains_itself_without_image_or_page():
    said = run(lambda say: sketch2site.respond("agent1qb", "hello", [], FakeStudio({}), Storage(), say))
    assert "photo of a paper sketch" in said[0]


def test_sketch2site_reports_failure_kindly():
    studio = FakeStudio({"/api/sketch2site": {"job": "j"}, "job:j": {"status": "error", "error": "blurry"}})
    said = run(lambda say: sketch2site.respond("agent1qc", "", [jpeg()], studio, Storage(), say))
    assert "couldn't build" in said[-1] and "Traceback" not in said[-1]


# --- Brand Memory -----------------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("brand: our colour is green", ("teach", "our colour is green")),
    ("Remember - we never use emojis", ("teach", "we never use emojis")),
    ("vocab: a spiral means a signup form", ("teach-vocabulary", "a spiral means a signup form")),
    ("forget 0520a31f-e36f-4c0f-86f5-5eff7138a0b2", ("forget", "0520a31f-e36f-4c0f-86f5-5eff7138a0b2")),
    ("list", ("list", None)),
    ("What colour do we use?", ("recall", "What colour do we use?")),
])
def test_parse_command(text, expected):
    assert brand_memory.parse_command(text) == expected


def test_brand_memory_teach_and_recall_use_sender_as_tenant():
    studio = FakeStudio({"/api/memory/teach": {"id": "abc"},
                         "/api/memory/recall": {"memories": ["Taught by the user: our colour is green"]}})
    said = run(lambda say: brand_memory.respond("agent1qz", "brand: our colour is green", studio, say))
    assert "abc" in said[0] and studio.calls[0][2]["tenant"] == "agent1qz"
    said = run(lambda say: brand_memory.respond("agent1qz", "what colour?", studio, say))
    assert said[0].endswith("1. our colour is green")


# --- Change Gate ------------------------------------------------------------------------------

def test_change_gate_two_images_and_description():
    studio = FakeStudio({"/api/gate/compare": {"changed": True, "change": 0.12, "box": [200, 10, 300, 80], "level": "high"}})
    said = run(lambda say: change_gate.respond("agent1qg", "high", [jpeg(), jpeg((200, 10, 300, 80))], studio, Storage(), say))
    assert said[0].startswith("Yes, it changed: 12.0%") and "top right" in said[0]
    assert studio.calls[0][3] == {"level": "high"}


def test_change_gate_one_image_at_a_time():
    studio = FakeStudio({"/api/gate/compare": {"changed": False, "change": 0.001, "box": None, "level": "medium"}})
    storage = Storage()
    first = run(lambda say: change_gate.respond("agent1qh", "", [jpeg()], studio, storage, say))
    assert first[0].startswith("Got the first image") and not studio.calls
    second = run(lambda say: change_gate.respond("agent1qh", "", [jpeg()], studio, storage, say))
    assert second[0].startswith("No meaningful change") and len(studio.calls) == 1
