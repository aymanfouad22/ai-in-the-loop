"""Image generation for outputs: AIsa's free flux-dev model, saved next to the page.

The model returns a temporary link, so every image is downloaded, checked with Pillow and
stored as a JPEG in the session's output folder (assets/), where the preview serves it.
"""

import io
import json
import os
import re
import urllib.request
import uuid

from PIL import Image

from app import memory  # noqa: F401  (loads .env before we read the key)

IMAGE_MODEL = os.environ.get("AISA_IMAGE_MODEL", "flux-dev")
IMAGES_URL = "https://api.aisa.one/v1/images/generations"
MAX_DOWNLOAD = 15 * 1024 * 1024


def safe_name(name):
    name = re.sub(r"[^a-z0-9-]+", "-", (name or "").lower()).strip("-")[:40]
    return name or uuid.uuid4().hex[:8]


def generate(prompt, folder, name=None, size="1024x1024"):
    """Generate one image for `prompt`; save it as folder/<name>.jpg and return that file name."""
    body = json.dumps({"model": IMAGE_MODEL, "prompt": prompt[:1000], "n": 1, "size": size}).encode()
    request = urllib.request.Request(IMAGES_URL, data=body, headers={
        "Authorization": f"Bearer {os.environ.get('AISA_API_TOKEN', '')}", "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=120) as response:
        url = json.load(response)["data"][0]["url"]
    if not url.startswith("https://"):
        raise RuntimeError("image model returned an unexpected link")
    with urllib.request.urlopen(url, timeout=60) as response:
        data = response.read(MAX_DOWNLOAD + 1)
    if len(data) > MAX_DOWNLOAD:
        raise RuntimeError("generated image too large")
    picture = Image.open(io.BytesIO(data))
    picture.verify()  # only real images are saved
    picture = Image.open(io.BytesIO(data)).convert("RGB")
    picture.thumbnail((1600, 1600))
    folder.mkdir(parents=True, exist_ok=True)
    file_name = f"{safe_name(name)}.jpg"
    picture.save(folder / file_name, "JPEG", quality=85)
    return file_name
