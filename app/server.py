"""Web UI: capture or upload a frame, give a goal or instructions, edit parts one by one.

Run:  .venv/bin/python -m uvicorn app.server:app --host 127.0.0.1 --port 8000

This server is the only process that talks to Cognee while it runs (Cognee's graph database
allows one process at a time), so do not run cli.py commands at the same time.
"""

import asyncio
import io
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from PIL import Image
from pydantic import BaseModel

from app import agent, api, computer, hand, memory, pipeline, sessions
from app.gate import LEVELS, Gate, highlight
from app.memory import ROOT
from app.scenes import SCENES

UI_FILE = ROOT / "ui" / "index.html"
EDITOR_FILE = ROOT / "ui" / "editor.js"
HAND_FILE = ROOT / "ui" / "hand.js"
CAPTURES = ROOT / "captures"
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

app = FastAPI(docs_url=None, redoc_url=None)

app.include_router(api.router)

LOCAL_HOSTS = {"127.0.0.1:8000", "localhost:8000"}


@app.middleware("http")
async def local_only(request, call_next):
    """Block other websites from driving this local server.

    Host must be our own address on every request: a DNS-rebinding page arrives with its own
    domain in Host. Every request that changes something (non-GET) must also carry the
    custom header X-AIL: 1, which a cross-site form or simple fetch cannot add without a CORS
    preflight, and we answer no preflights. /api/* has its own Bearer token instead.
    """
    if request.headers.get("host") not in LOCAL_HOSTS:
        return JSONResponse({"detail": "wrong host"}, status_code=403)
    if (request.method not in ("GET", "HEAD") and not request.url.path.startswith("/api/")
            and request.headers.get("x-ail") != "1"):
        return JSONResponse({"detail": "missing X-AIL header"}, status_code=403)
    return await call_next(request)

# All agent work runs one job at a time on a single worker thread with its own event loop:
# Cognee needs one owner, and the model calls block while they wait.
_worker = ThreadPoolExecutor(max_workers=1)
_loop = asyncio.new_event_loop()
_status_lock = threading.Lock()
status = {"busy": False, "job": None, "started": None, "error": None, "last": None, "queued": 0}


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
            status.update(busy=False, job=None, started=None, queued=0)
            queued = _queue.pop(0) if _queue else None
            if queued:  # the user's next waiting request starts right away
                status.update(busy=True, job=queued[0], started=time.time(), error=None, queued=len(_queue))
        if queued:
            _worker.submit(_run_job, *queued)


_queue = []  # the user's own requests (edits, instructions) wait here instead of failing


def start_job(name, make_coroutine, queue=False):
    with _status_lock:
        if status["busy"] and queue and len(_queue) < 5:
            _queue.append((name, make_coroutine))
            status["queued"] = len(_queue)
            return {"queued": name, "position": len(_queue)}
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


@app.get("/hand.js")
def hand_script():
    return FileResponse(HAND_FILE, media_type="text/javascript")


@app.get("/", response_class=HTMLResponse)
def index():
    return UI_FILE.read_text()


@app.get("/assets/{name}")
def asset(name: str):
    """Generated images for the current session's output (the preview loads them relatively)."""
    if not current["id"] or not re.fullmatch(r"[a-z0-9-]{1,40}\.jpg", name):
        raise HTTPException(404, "not found")
    path = pipeline.WORK_DIR / "website" / "assets" / name
    if not path.is_file():
        raise HTTPException(404, "not found")
    return FileResponse(path, media_type="image/jpeg")


@app.get("/output")
def output():
    """The current generated page, with the click-to-edit script added for the preview.

    The saved file is not changed; the script only exists in what the preview shows.
    """
    state = (pipeline.load_state() or {}) if current["id"] else {}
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
    """The last frame that reached the agent in this session (gated or uploaded)."""
    if not current["id"]:
        raise HTTPException(404, "no session")
    folder = sessions.folder(current["id"]) / "frames"
    frames = sorted((f for f in folder.glob("*.jpg") if "latest" not in f.name), key=lambda p: p.stat().st_mtime)
    if not frames:
        raise HTTPException(404, "no frame yet")
    return FileResponse(frames[-1], media_type="image/jpeg")


@app.get("/state")
def state():
    with _status_lock:
        snapshot = dict(status)
    if snapshot["started"]:
        snapshot["elapsed"] = round(time.time() - snapshot["started"], 1)
    snapshot["session"] = current["id"]
    snapshot["goal"] = current["goal"]
    snapshot["sources"] = sorted(sources)
    snapshot["computer"] = {"mode": computer.mode, "installed": computer.available()}
    snapshot["hand"] = {"mode": hand.mode, **hand.ready(), "marked": hand.marked}
    snapshot["objects"] = [
        {"scene": scene, "id": object_id, "summary": summary}
        for scene, object_id, summary in (pipeline.list_objects() if current["id"] else [])
    ]
    return JSONResponse(snapshot)


async def read_image(image):
    """Read an upload with a size limit and check it really is an image (S6)."""
    data = await image.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "image too large (10 MB max)")
    try:
        picture = Image.open(io.BytesIO(data))
        picture.verify()  # rejects anything that is not a real image
        return Image.open(io.BytesIO(data)).convert("RGB")
    except Exception:
        raise HTTPException(400, "not a valid image")


# --- sessions ---------------------------------------------------------------------------
# One session = one goal, its live sources, its output folder and its log (app/sessions.py).
current = {"id": None, "goal": None}
sources = {}   # name -> {"frame": latest path, "marked": last gated path, "updated", "changed", "change"}
gates = {}     # name -> Gate: each source is filtered on its own
_gate_lock = threading.Lock()


def open_session(session_id):
    session = sessions.get(session_id)
    if not session:
        raise HTTPException(404, "no such session")
    with _status_lock:
        if status["busy"]:
            raise HTTPException(409, f"Busy with: {status['job']}")
        status.update(last=None, error=None)
    with _gate_lock:
        current.update(id=session["id"], goal=session["goal"])
        sources.clear()
        gates.clear()
        pipeline.use_workspace(sessions.folder(session["id"]) / "out")
    return session


def need_session():
    if not current["id"]:
        raise HTTPException(400, "Start a session first (write a goal at the top).")
    return current["id"]


def save_capture(picture, source, marked=False):
    folder = sessions.folder(need_session()) / "frames"
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{source}-latest.jpg" if not marked else f"{source}-{int(time.time())}-{uuid.uuid4().hex[:6]}.jpg"
    path = folder / name  # our names, never the uploader's
    picture.save(path, "JPEG", quality=90)
    return path


def logged(name, session_id, make_coroutine, queue=False):
    """Run a job and write its result (or failure) into the session log."""
    async def job():
        try:
            return await make_coroutine()
        except Exception as error:
            sessions.log(session_id, "error", detail={"job": name, "error": str(error)})
            raise
    return start_job(name, job, queue=queue)


# No session is opened at startup: work starts only once the user defines a goal
# (or reopens a past session from the list).


class NewSession(BaseModel):
    goal: str


@app.get("/sessions")
def list_sessions():
    return {"current": current["id"], "sessions": sessions.all_sessions()}


@app.post("/sessions")
def new_session(body: NewSession):
    goal = body.goal.strip()
    if not goal:
        raise HTTPException(400, "A session needs a goal.")
    return open_session(sessions.create(goal))


@app.post("/sessions/{session_id}/open")
def switch_session(session_id: str):
    return open_session(session_id)


@app.post("/sessions/goal")
def change_goal(body: NewSession):
    sessions.set_goal(need_session(), body.goal.strip())
    current["goal"] = body.goal.strip()
    return {"goal": current["goal"]}


@app.get("/sessions/{session_id}/events")
def session_events(session_id: str):
    if not sessions.get(session_id):
        raise HTTPException(404, "no such session")
    return sessions.events(session_id)


# --- sources -------------------------------------------------------------------------------
@app.post("/frame")
async def frame(image: UploadFile = File(...), goal: str = Form(""), rebuild: bool = Form(False),
                use_memory: bool = Form(True)):
    """Manual capture or upload: always goes straight to the agent's builder."""
    session_id = need_session()
    picture = await read_image(image)
    path = save_capture(picture, "upload", marked=True)
    sources["upload"] = {"frame": path, "updated": time.time(), "changed": time.time(), "change": 1.0}
    sessions.log(session_id, "frame captured", source="upload", image=path)
    goal = goal.strip() or current["goal"]

    async def build():
        record = await pipeline.run(path, goal=goal, use_memory=use_memory, rebuild=rebuild, session_id=session_id)
        sessions.log(session_id, f"output {record['mode']}", source="upload",
                     detail={k: record.get(k) for k in ("mode", "scene", "edits", "note", "timings")})
        return record
    return logged("turning the frame into output", session_id, build)


@app.post("/gate/frame")
async def gate_frame(image: UploadFile = File(...), source: str = Form("camera"),
                     level: str = Form("medium"), use_memory: bool = Form(True)):
    """Live frames from the camera or the screen. Each source has its own gate; only a settled,
    significant change wakes the agent, which then decides which source to use."""
    session_id = need_session()
    if level not in LEVELS:
        raise HTTPException(400, f"level must be one of {list(LEVELS)}")
    if source not in ("camera", "screen"):
        raise HTTPException(400, "source must be camera or screen")
    picture = await read_image(image)
    with _gate_lock:
        path = save_capture(picture, source)
        info = sources.setdefault(source, {"changed": None, "change": 0.0})
        info.update(frame=path, updated=time.time())
        result = gates.setdefault(source, Gate()).check(picture, level)
        if not result["fire"]:
            return result
        with _status_lock:
            agent_busy = status["busy"]
        if agent_busy:  # keep the reference, so this change fires as soon as the agent is free
            return {**result, "state": "waiting for agent", "fire": False}
        marked = save_capture(highlight(picture, result["box"]), source, marked=True)
        info.update(marked=marked, changed=time.time(), change=result["change"])
        sessions.log(session_id, "gate fired", source=source,
                     detail={"change": result["change"], "level": level}, image=marked)
        goal = current["goal"]
        logged(f"gate saw a change on the {source} ({result['change']:.1%})", session_id,
               lambda: agent.run(session_id, goal, dict(sources), trigger=source, use_memory=use_memory))
        gates[source].accept(picture)
        return result


@app.post("/gate/reset")
def gate_reset():
    with _gate_lock:
        gates.clear()
    return {"reset": True}


@app.post("/run")
def run_agent():
    """The user pressed Run: the agent reasons over the live sources toward the session goal."""
    session_id = need_session()
    if not sources and computer.mode == "off":
        raise HTTPException(400, "No live source yet: start the camera or share the screen.")
    goal = current["goal"]
    return logged("reasoning over your sources", session_id,
                  lambda: agent.run(session_id, goal, dict(sources), use_memory=True))


class ComputerMode(BaseModel):
    mode: str


@app.post("/computer/mode")
def set_computer_mode(body: ComputerMode):
    """Only the user sets this: off, dry-run (plans, injects nothing) or live (real input)."""
    if body.mode not in computer.MODES:
        raise HTTPException(400, f"mode must be one of {computer.MODES}")
    computer.mode = body.mode
    if current["id"]:
        sessions.log(current["id"], f"OS control: {body.mode}")
    return {"mode": computer.mode}


# WebSockets skip CORS: without this check any website open in the browser could move the mouse.
ALLOWED_ORIGINS = {"http://127.0.0.1:8000", "http://localhost:8000"}


class HandMode(BaseModel):
    mode: str


@app.post("/hand/mode")
def set_hand_mode(body: HandMode):
    """Only the user sets this: off, show (pointer in the studio only) or on (real OS events)."""
    if body.mode not in hand.MODES:
        raise HTTPException(400, f"mode must be one of {hand.MODES}")
    hand.release()
    hand.mode = body.mode
    if current["id"]:
        sessions.log(current["id"], f"hand control: {body.mode}")
    return {"mode": hand.mode, **hand.ready()}


@app.websocket("/hand")
async def hand_socket(socket: WebSocket):
    """Gesture messages from the browser's hand tracker, about 30 a second."""
    if socket.headers.get("origin") not in ALLOWED_ORIGINS:  # only our own page may drive the mouse
        await socket.close(code=1008)
        return
    await socket.accept()
    try:
        while True:
            message = await socket.receive_json()
            if not isinstance(message, dict):
                continue
            done = hand.handle(message)
            if done.get("switched") and current["id"]:
                sessions.log(current["id"], f"hand: slid {done['switched']}", detail={
                    "switched to": done.get("app"), "mode": hand.mode,
                    "note": "Show only: nothing moves" if done.get("preview") else None})
            if done.get("marked") or done.get("switched"):
                await socket.send_json(done)
    except (WebSocketDisconnect, ValueError):
        pass
    finally:
        hand.release()


class HandTask(BaseModel):
    text: str


@app.post("/hand/task")
def hand_task(body: HandTask):
    """The user pointed at something and says what to do with it: freefall does it there."""
    session_id = need_session()
    where = hand.marked_text()
    if not where:
        raise HTTPException(400, "Point at something and hold still first.")
    if computer.mode == "off":
        raise HTTPException(400, "Turn on Control this Mac (dry run or live) first.")
    task = f"At {where}: {body.text.strip()[:400]}"
    sessions.log(session_id, "pointed task", detail={"task": task, "point": hand.marked})

    async def do():
        outcome = await asyncio.to_thread(computer.run, task)
        sessions.log(session_id, f"computer {outcome['mode']}", detail={"task": task, **outcome})
        return {"mode": "none", "note": outcome["result"]}
    return logged("doing it where you pointed", session_id, do, queue=True)


@app.post("/say")
def say(body: Instruction):
    session_id = need_session()
    text = body.text.strip()[:2000]
    sessions.log(session_id, "instruction", detail={"text": text})
    goal = current["goal"]
    # The lead reads it first: it answers, or hands the work to the camera or screen agent.
    return logged("the lead is on it", session_id,
                  lambda: agent.run(session_id, goal, dict(sources), message=text), queue=True)


@app.post("/edit")
def edit(body: ObjectEdit):
    session_id = need_session()
    sessions.log(session_id, "part edited", detail={"part": body.id, "text": body.text.strip()})
    return logged(f"editing '{body.id}'", session_id,
                  lambda: pipeline.edit_object(body.id, body.text.strip(), session_id=session_id), queue=True)


@app.post("/teach")
def teach(body: Instruction):
    async def learn():
        await memory.teach(body.text.strip())
        if current["id"]:
            sessions.log(current["id"], "taught", detail={"fact": body.text.strip()})
        return {"mode": "teach", "taught": body.text.strip()}

    return start_job("learning", learn, queue=True)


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
        if current["id"]:
            sessions.log(current["id"], "forgot", detail={"id": body.id})
        return {"mode": "forget", "forgot": body.id}

    return start_job("forgetting", drop, queue=True)


@app.post("/correct")
def correct(body: Instruction):
    async def learn_from_correction():
        await memory.correct(body.text.strip())
        if current["id"]:
            sessions.log(current["id"], "corrected", detail={"fact": body.text.strip()})
        return {"mode": "correction", "taught": body.text.strip()}

    return start_job("learning from your correction", learn_from_correction, queue=True)
