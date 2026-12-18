"""Shared pieces of our three Fetch.ai agents: settings, chat replies, images, the studio API.

The agents are thin: the real work (pages, memory, the change gate) happens in the AI in the
Loop server on this laptop, reached over 127.0.0.1 with a Bearer token. Keeping them in their
own process and uv project means uAgents' dependencies never meet Cognee's.
"""

import asyncio
import base64
import io
import ipaddress
import os
from pathlib import Path
import time
from urllib.parse import urlparse
from uuid import uuid4

from dotenv import load_dotenv
import httpx
from PIL import Image
from uagents import Context, Protocol
from uagents_core.contrib.protocols.chat import (
    ChatAcknowledgement,
    ChatMessage,
    MetadataContent,
    ResourceContent,
    StartSessionContent,
    TextContent,
    chat_protocol_spec,
)

HERE = Path(__file__).resolve().parent
load_dotenv(HERE.parent / ".env")   # the studio's .env: AGENT_API_TOKEN, PUBLIC_BASE_URL
load_dotenv(HERE / ".env")          # the agents' own: seeds (never committed)

STUDIO_URL = os.environ.get("STUDIO_URL", "http://127.0.0.1:8000")
MAX_IMAGE_BYTES = 10 * 1024 * 1024
DOWNLOAD_TIMEOUT = 30
STORAGE_URL = os.environ.get("AGENTVERSE_STORAGE_URL", "https://agentverse.ai/v1/storage")


def seed(name):
    """An agent's seed phrase from the environment; refuse to start without one."""
    value = os.environ.get(name, "").strip()
    if len(value) < 16:
        raise SystemExit(f"Set {name} in agents/.env (a long random phrase; it IS the agent's identity).")
    return value


AVATARS = "https://raw.githubusercontent.com/aymanfouad22/ai-in-the-loop/main/agents/avatars"


def avatar(name):
    """Public URL of an agent's avatar. Agentverse fetches it, so it is served from the public repo."""
    return f"{AVATARS}/{name}.png"


# --- replies ------------------------------------------------------------------------------

def text_message(text):
    return ChatMessage(content=[TextContent(text=text)])


async def reply(ctx: Context, sender: str, text: str):
    await ctx.send(sender, text_message(text))


# --- images -------------------------------------------------------------------------------

def _local_host(host):
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def image_sources(msg: ChatMessage):
    """Where each image in a message can be read from, without touching the network.

    Returns a list of (kind, value): ("url", https-url), ("data", bytes) for base64,
    ("storage", asset id) for files uploaded to Agentverse (how ASI:One sends images).
    Anything else (file://, data of the wrong type, plain http to another host) is skipped.
    """
    found = []
    for item in msg.content:
        if not isinstance(item, ResourceContent):
            continue
        resources = item.resource if isinstance(item.resource, list) else [item.resource]
        primary = resources[0] if resources else None
        if primary is None:
            continue
        meta = primary.metadata or {}
        candidates = [primary.uri] + [meta.get(k) for k in ("url", "uri", "image_url") if meta.get(k)]
        source = None
        for uri in candidates:
            uri = (uri or "").strip()
            if uri.startswith("data:"):
                header, _, payload = uri.partition(",")
                if header.startswith("data:image/") and header.endswith(";base64") and payload:
                    try:
                        source = ("data", base64.b64decode(payload, validate=True))
                    except ValueError:
                        source = None
                break
            parsed = urlparse(uri)
            if parsed.scheme == "https" and parsed.hostname:
                source = ("url", uri)
                break
            if parsed.scheme == "http" and parsed.hostname and _local_host(parsed.hostname):
                source = ("url", uri)  # dev only: our own machine
                break
            if parsed.scheme == "agent-storage":
                source = ("storage", str(item.resource_id))
                break
        if source:
            found.append(source)
    return found


def to_jpeg(data: bytes) -> bytes:
    """Check the bytes really are an image (never trust names or mime types) and re-encode."""
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("image is larger than 10 MB")
    image = Image.open(io.BytesIO(data))
    image.verify()
    image = Image.open(io.BytesIO(data)).convert("RGB")
    image.thumbnail((2400, 2400))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=90)
    return out.getvalue()


async def download(url: str) -> bytes:
    async with httpx.AsyncClient(timeout=DOWNLOAD_TIMEOUT, follow_redirects=False) as client:
        async with client.stream("GET", url) as response:
            response.raise_for_status()
            chunks, size = [], 0
            async for chunk in response.aiter_bytes():
                size += len(chunk)
                if size > MAX_IMAGE_BYTES:
                    raise ValueError("image is larger than 10 MB")
                chunks.append(chunk)
    return b"".join(chunks)


async def read_images(ctx: Context, msg: ChatMessage) -> list[bytes]:
    """Every image in the message as JPEG bytes."""
    images = []
    for kind, value in image_sources(msg):
        if kind == "data":
            data = value
        elif kind == "url":
            data = await download(value)
        else:  # an Agentverse storage asset, read with this agent's own identity
            from uagents_core.storage import ExternalStorage

            storage = ExternalStorage(identity=ctx.agent.identity, storage_url=STORAGE_URL)
            asset = await asyncio.to_thread(storage.download, value)
            data = base64.b64decode(asset["contents"])
        images.append(await asyncio.to_thread(to_jpeg, data))
    return images


# --- the studio API -----------------------------------------------------------------------

class Studio:
    """Client for the AI in the Loop server's /api (see app/api.py)."""

    def __init__(self, base=STUDIO_URL, token=None):
        self.base = base.rstrip("/")
        self.token = token or os.environ.get("AGENT_API_TOKEN", "")

    def _client(self):
        return httpx.AsyncClient(base_url=self.base, timeout=120,
                                 headers={"Authorization": f"Bearer {self.token}"})

    async def post(self, path, json=None, files=None, data=None):
        async with self._client() as client:
            response = await client.post(path, json=json, files=files, data=data)
            response.raise_for_status()
            return response.json()

    async def get(self, path, params=None):
        async with self._client() as client:
            response = await client.get(path, params=params)
            response.raise_for_status()
            return response.json()

    async def wait(self, job, every=3, limit=300):
        """Poll a job until it is done or failed."""
        start = time.time()
        while time.time() - start < limit:
            state = await self.get(f"/api/jobs/{job}")
            if state["status"] in ("done", "error"):
                return state
            await asyncio.sleep(every)
        return {"status": "error", "error": "timed out"}


# --- rate limits --------------------------------------------------------------------------

class RateLimit:
    """At most `count` requests per sender in `seconds` (protects the laptop)."""

    def __init__(self, count, seconds):
        self.count, self.seconds, self.seen = count, seconds, {}

    def allow(self, sender, now=None):
        now = time.time() if now is None else now
        recent = [t for t in self.seen.get(sender, []) if now - t < self.seconds]
        if len(recent) >= self.count:
            self.seen[sender] = recent
            return False
        self.seen[sender] = recent + [now]
        return True


# --- the chat protocol --------------------------------------------------------------------

def chat_protocol(handle, accepts_images=False):
    """AgentChatProtocol 0.3.0 with the house rules: acknowledge first, say whether images are
    accepted when a session starts, then pass text + images to handle(ctx, sender, text, msg)."""
    protocol = Protocol(spec=chat_protocol_spec)

    @protocol.on_message(ChatMessage)
    async def on_chat(ctx: Context, sender: str, msg: ChatMessage):
        await ctx.send(sender, ChatAcknowledgement(acknowledged_msg_id=msg.msg_id))
        if any(isinstance(c, StartSessionContent) for c in msg.content) and accepts_images:
            await ctx.send(sender, ChatMessage(content=[MetadataContent(metadata={"attachments": "true"})]))
        text = msg.text().strip()
        has_resource = any(isinstance(c, ResourceContent) for c in msg.content)
        if not text and not has_resource:
            return  # only session control content
        try:
            await handle(ctx, sender, text, msg)
        except Exception as error:  # a friendly line for the user, details only in our log
            ctx.logger.exception(f"handler failed for {sender}: {error}")
            await reply(ctx, sender, "Sorry, something went wrong on my side. Please try again in a minute.")

    @protocol.on_message(ChatAcknowledgement)
    async def on_ack(ctx: Context, sender: str, msg: ChatAcknowledgement):
        ctx.logger.debug(f"ack from {sender} for {msg.acknowledged_msg_id}")

    return protocol


def new_id():
    return uuid4()
