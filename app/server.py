"""Web UI: capture or upload a frame, give a goal or instructions, edit parts one by one.

Run:  .venv/bin/python -m uvicorn app.server:app --host 127.0.0.1 --port 8000

This server is the only process that talks to Cognee while it runs (Cognee's graph database
allows one process at a time), so do not run cli.py commands at the same time.
"""

import asyncio
import io
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from PIL import Image
from pydantic import BaseModel

from app import memory, pipeline
from app.memory import ROOT
from app.scenes import SCENES

UI_FILE = ROOT / "ui" / "index.html"
EDITOR_FILE = ROOT / "ui" / "editor.js"
CAPTURES = ROOT / "captures"
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

app = FastAPI(docs_url=None, redoc_url=None)

# All agent work runs one job at a time on a single worker thread with its own event loop:
# Cognee needs one owner, and the model calls block while they wait.
_worker = ThreadPoolExecutor(max_workers=1)
_loop = asyncio.new_event_loop()
_status_lock = threading.Lock()
status = {"busy": False, "job": None, "started": None, "error": None, "last": None}


def _run_job(name, make_coroutine):
    try:
        result = _loop.run_until_complete(make_coroutine())
        with _status_lock:
            status.update(last=result, error=None)
    except Exception as error:  # shown in the UI instead of crashing the server
        with _status_lock:
            status["error"] = f"{name} failed: {error}"
    finally:
        with _status_lock:
            status.update(busy=False, job=None, started=None)


def start_job(name, make_coroutine):
    with _status_lock:
        if status["busy"]:
            raise HTTPException(409, f"Busy with: {status['job']}")
        status.update(busy=True, job=name, started=time.time(), error=None)
    _worker.submit(_run_job, name, make_coroutine)
    return {"started": name}


class Instruction(BaseModel):
    text: str


class ObjectEdit(BaseModel):
    id: str
    text: str


@app.get("/", response_class=HTMLResponse)
def index():
    return UI_FILE.read_text()


@app.get("/output")
def output():
    """The current generated page, with the click-to-edit script added for the preview.

    The saved file is not changed; the script only exists in what the preview shows.
    """
    state = pipeline.load_state() or {}
    config = SCENES.get(state.get("scene"))
    if not config or not config["output"].exists():
        return HTMLResponse("<p style='font-family:sans-serif;color:#888'>Nothing built yet.</p>")
    html = config["output"].read_text()
    script = f"<script>{EDITOR_FILE.read_text()}</script>"
    position = html.lower().rfind("</body>")
    html = html[:position] + script + html[position:] if position != -1 else html + script
    return HTMLResponse(html)


@app.get("/frame/latest")
def latest_frame():
    frames = sorted(CAPTURES.glob("*.jpg"), key=lambda p: p.stat().st_mtime)
    if not frames:
        raise HTTPException(404, "no frame yet")
    return FileResponse(frames[-1], media_type="image/jpeg")


@app.get("/state")
def state():
    with _status_lock:
        snapshot = dict(status)
    if snapshot["started"]:
        snapshot["elapsed"] = round(time.time() - snapshot["started"], 1)
    saved = pipeline.load_state() or {}
    snapshot["goal"] = saved.get("goal")
    snapshot["objects"] = [
        {"scene": scene, "id": object_id, "summary": summary}
        for scene, object_id, summary in pipeline.list_objects()
    ]
    return JSONResponse(snapshot)


@app.post("/frame")
async def frame(image: UploadFile = File(...), goal: str = Form(""), rebuild: bool = Form(False),
                use_memory: bool = Form(True)):
    data = await image.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "image too large (10 MB max)")
    try:
        picture = Image.open(io.BytesIO(data))
        picture.verify()  # rejects anything that is not a real image
        picture = Image.open(io.BytesIO(data)).convert("RGB")
    except Exception:
        raise HTTPException(400, "not a valid image")
    CAPTURES.mkdir(exist_ok=True)
    path = CAPTURES / f"{int(time.time())}-{uuid.uuid4().hex[:8]}.jpg"  # our name, never theirs
    picture.save(path, "JPEG", quality=90)
    return start_job(
        "turning the frame into output",
        lambda: pipeline.run(path, goal=goal.strip() or None, use_memory=use_memory, rebuild=rebuild),
    )


@app.post("/say")
def say(body: Instruction):
    return start_job("following your instruction", lambda: pipeline.run(None, instruction=body.text.strip()))


@app.post("/edit")
def edit(body: ObjectEdit):
    return start_job(f"editing '{body.id}'", lambda: pipeline.edit_object(body.id, body.text.strip()))


@app.post("/teach")
def teach(body: Instruction):
    async def learn():
        await memory.teach(body.text.strip())
        return {"mode": "teach", "taught": body.text.strip()}

    return start_job("learning", learn)


@app.get("/learned")
def learned():
    """What the user has taught. Runs on the agent's worker thread (Cognee's single owner)."""
    with _status_lock:
        if status["busy"]:
            raise HTTPException(409, "busy")
    future = _worker.submit(lambda: _loop.run_until_complete(memory.learned()))
    return future.result(timeout=60)


class ForgetRequest(BaseModel):
    id: str


@app.post("/forget")
def forget(body: ForgetRequest):
    async def drop():
        await memory.forget(body.id)
        return {"mode": "forget", "forgot": body.id}

    return start_job("forgetting", drop)


@app.post("/correct")
def correct(body: Instruction):
    async def learn_from_correction():
        await memory.correct(body.text.strip())
        return {"mode": "correction", "taught": body.text.strip()}

    return start_job("learning from your correction", learn_from_correction)
