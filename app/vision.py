"""The only module that talks to the language/vision model (through AIsa)."""

import base64
import io
import json
import os
import urllib.error
import urllib.request

from app import memory  # noqa: F401  (loads .env before we read the key)

AISA_CHAT_URL = "https://api.aisa.one/v1/chat/completions"

# One place to pick models. qwen3.7-flash needs no paid AIsa balance and can see images;
# switch to e.g. "claude-opus-5-5" once paid models are unlocked.
VISION_MODEL = "qwen3.7-flash"
TEXT_MODEL = "qwen3.7-flash"

MAX_IMAGE_SIDE = 1600


def _image_data_url(path):
    """Shrink the image so its longest side is at most MAX_IMAGE_SIDE, return a data URL."""
    from PIL import Image

    image = Image.open(path)
    image.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()


def ask(prompt, image_path=None, model=None, max_tokens=2000):
    """Send a prompt (and optionally one image) to the model, return its text reply."""
    content = [{"type": "text", "text": prompt}]
    if image_path:
        content.append({"type": "image_url", "image_url": {"url": _image_data_url(image_path)}})
    body = {
        "model": model or (VISION_MODEL if image_path else TEXT_MODEL),
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": content}],
    }
    request = urllib.request.Request(
        AISA_CHAT_URL,
        data=json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {os.environ.get('AISA_API_TOKEN', '')}",
            "Content-Type": "application/json",
        },
    )
    for attempt in (1, 2):  # retry once, then report the error
        try:
            with urllib.request.urlopen(request, timeout=180) as response:
                return json.load(response)["choices"][0]["message"]["content"]
        except urllib.error.HTTPError as error:
            if attempt == 2:
                raise RuntimeError(f"model call failed: {error.code} {error.read()[:200]!r}")
        except urllib.error.URLError as error:
            if attempt == 2:
                raise RuntimeError(f"model call failed: {error.reason}")


def ask_json(prompt, image_path=None, max_tokens=2000):
    """Like ask(), but the reply must be a JSON object; tolerates code fences around it."""
    reply = ask(prompt + "\n\nReply with only a JSON object, no other text.", image_path, max_tokens=max_tokens)
    start, end = reply.find("{"), reply.rfind("}")
    return json.loads(reply[start : end + 1])
