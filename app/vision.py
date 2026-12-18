"""The only module that talks to the language/vision model (through AIsa)."""

import base64
import io
import json
import os
from pathlib import Path
import urllib.error
import urllib.request

from app import memory  # noqa: F401  (loads .env before we read the key)

AISA_CHAT_URL = "https://api.aisa.one/v1/chat/completions"

# One place to pick models. qwen3.7-flash needs no paid AIsa balance and can see images;
# switch to e.g. "claude-opus-5-5" once paid models are unlocked.
# Free models by default; set AISA_MODEL in .env to a stronger one (e.g. claude-sonnet-5-5)
# once the AIsa account is topped up (paid models return 402 recharge_required until then).
VISION_MODEL = os.environ.get("AISA_MODEL", "qwen3.7-flash")
TEXT_MODEL = os.environ.get("AISA_MODEL", "qwen3.7-flash")

MAX_IMAGE_SIDE = 1600


# Claude (Anthropic SDK) is used when ANTHROPIC_API_KEY is set (or USE_CLAUDE=1 with an
# `ant auth login` profile); otherwise the free AIsa model above.
CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-opus-5-5")
USE_CLAUDE = bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("USE_CLAUDE"))
_claude = None



def cli(name):
    """Full path of a CLI, resolved from PATH once and checked, never a bare name (Bandit B607)."""
    import shutil

    path = shutil.which(name)
    if not path:
        raise RuntimeError(f"{name} CLI is not installed")
    return path

def _image_base64(path):
    """Shrink the image so its longest side is at most MAX_IMAGE_SIDE, return JPEG base64."""
    from PIL import Image

    image = Image.open(path)
    image.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=85)
    return base64.b64encode(buffer.getvalue()).decode()


def _image_data_url(path):
    return "data:image/jpeg;base64," + _image_base64(path)


def _ask_claude(prompt, image_path, max_tokens):
    global _claude
    import anthropic

    if _claude is None:
        _claude = anthropic.Anthropic()  # key from ANTHROPIC_API_KEY or an `ant auth login` profile
    content = []
    if image_path:
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                    "data": _image_base64(image_path)}})
    content.append({"type": "text", "text": prompt})
    response = _claude.beta.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=16000,  # room for thinking (always on for this model) plus the answer
        # Short replies (agent steps, descriptions) at low effort for speed; page builds at medium.
        output_config={"effort": "low" if max_tokens <= 2000 else "medium"},
        # If a safety classifier declines, the API retries on a fallback model in the same call.
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        messages=[{"role": "user", "content": content}],
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("Claude declined this request")
    return "".join(block.text for block in response.content if block.type == "text")


# Default backend: the Claude Agent SDK, which runs on the user's own Claude Code sign-in
# (no API key). Other backends: AI_BACKEND=codex (ChatGPT via the Codex CLI), gemini (Gemini CLI),
# aisa (the AIsa gateway).
AI_BACKEND = os.environ.get("AI_BACKEND", "claude-sdk")
SDK_MODEL = os.environ.get("CLAUDE_SDK_MODEL")  # None = the account's default model


def _ask_claude_sdk(prompt, image_path, max_tokens):
    import asyncio
    import concurrent.futures
    import tempfile

    from claude_agent_sdk import AssistantMessage, ClaudeAgentOptions, ResultMessage, TextBlock, query

    if image_path:  # a small copy the Read tool can open
        from PIL import Image

        small = Path(tempfile.gettempdir()) / f"ail-{os.getpid()}-{abs(hash(str(image_path)))}.jpg"
        image = Image.open(image_path)
        image.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
        image.convert("RGB").save(small, "JPEG", quality=85)
        prompt = (f"First use the Read tool to look at the image {small}. It is the image this task "
                  f"is about.\n\n{prompt}\n\nAfter looking, reply with only the requested output.")
    options = ClaudeAgentOptions(
        tools=["Read"] if image_path else [],
        allowed_tools=["Read"] if image_path else [],
        setting_sources=[],  # no project settings, hooks or CLAUDE.md
        max_turns=3,
        model=SDK_MODEL,
        effort="medium" if max_tokens >= 6000 else "low",  # only full builds at medium
        cwd=tempfile.gettempdir(),
        system_prompt="You are the model behind a design tool. Follow the task exactly and reply "
                      "with only the requested output (JSON or HTML or text), no commentary.",
    )

    async def run():
        texts, result = [], None
        async for message in query(prompt=prompt, options=options):
            if isinstance(message, AssistantMessage):
                texts.extend(b.text for b in message.content if isinstance(b, TextBlock))
            elif isinstance(message, ResultMessage):
                if message.is_error:
                    raise RuntimeError(f"Claude Agent SDK error: {message.result}")
                result = message.result
        return result or (texts[-1] if texts else "")

    # Our callers are synchronous but may already be inside an event loop: run in a thread.
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, run()).result()
    finally:
        if image_path:
            small.unlink(missing_ok=True)  # a camera frame: do not leave copies in /tmp


def _small_copy(image_path, folder):
    """A resized JPEG copy of the frame inside the CLI's working folder."""
    from PIL import Image

    target = Path(folder) / "frame.jpg"
    image = Image.open(image_path)
    image.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
    image.convert("RGB").save(target, "JPEG", quality=85)
    return target


ONLY_OUTPUT = "\n\nReply with only the requested output (JSON, HTML or text), no commentary."


def _ask_codex(prompt, image_path):
    """ChatGPT through the Codex CLI (the user's own ChatGPT sign-in), read-only, one shot."""
    import subprocess
    import tempfile

    with tempfile.TemporaryDirectory() as folder:
        answer = Path(folder) / "answer.txt"
        command = [cli("codex"), "exec", "--skip-git-repo-check", "--ephemeral", "-s", "read-only",
                   "-C", folder, "-o", str(answer)]
        if os.environ.get("CODEX_MODEL"):
            command += ["-m", os.environ["CODEX_MODEL"]]
        if image_path:
            command += ["-i", str(_small_copy(image_path, folder))]
        command.append("-")  # the prompt comes on stdin (-i takes several files)
        result = subprocess.run(command, input=prompt + ONLY_OUTPUT, capture_output=True, text=True,
                                timeout=600)  # no shell
        if result.returncode != 0 or not answer.exists():
            raise RuntimeError(f"codex failed: {(result.stderr or result.stdout)[-300:]}")
        return answer.read_text()


def _ask_gemini(prompt, image_path):
    """Gemini through the Gemini CLI (the user's own Google sign-in), read-only plan mode."""
    import subprocess
    import tempfile

    with tempfile.TemporaryDirectory() as folder:
        if image_path:
            _small_copy(image_path, folder)
            prompt = "Look at the image @frame.jpg first. It is the image this task is about.\n\n" + prompt
        command = [cli("gemini"), "-p", prompt + ONLY_OUTPUT, "-o", "text", "--approval-mode", "plan"]
        if os.environ.get("GEMINI_MODEL"):
            command += ["-m", os.environ["GEMINI_MODEL"]]
        result = subprocess.run(command, capture_output=True, text=True, timeout=600, cwd=folder)  # no shell
        if result.returncode != 0:
            raise RuntimeError(f"gemini failed: {(result.stderr or result.stdout)[-300:]}")
        return result.stdout


def ask(prompt, image_path=None, model=None, max_tokens=2000):
    """Send a prompt (and optionally one image) to the model, return its text reply."""
    if AI_BACKEND == "codex" and not model:
        return _ask_codex(prompt, image_path)
    if AI_BACKEND == "gemini" and not model:
        return _ask_gemini(prompt, image_path)
    if AI_BACKEND == "claude-sdk" and not model:
        return _ask_claude_sdk(prompt, image_path, max_tokens)
    if USE_CLAUDE and not model:
        return _ask_claude(prompt, image_path, max_tokens)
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
