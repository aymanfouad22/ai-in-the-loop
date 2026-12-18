"""Internal API for our Fetch.ai agents, which run in a separate process.

Cognee allows one process and uAgents has its own event loop and dependencies, so the agents
(agents/) call this server over HTTP on 127.0.0.1 instead of importing the app.

Every route needs "Authorization: Bearer <AGENT_API_TOKEN>" from .env. Work that touches
models, pages or Cognee runs on the studio's single worker thread, so it never interleaves
with the studio's own jobs. Agent requests get their own session and workspace; they never
see or change the studio's current page, and each caller (tenant) gets its own memory.
"""

import asyncio
import base64
import io
import json
import os
import secrets
import shutil
import time
import uuid

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile
from pydantic import BaseModel

from app import gate, memory, pipeline, sessions
from app.memory import ROOT

PUBLISHED_DIR = ROOT / "published"
PAGES_FILE = sessions.SESSIONS_DIR / "published.json"  # page id -> session id (never served)
MAX_JOBS = 100

router = APIRouter(prefix="/api")
jobs = {}  # job id -> {"status", "result", "error", "created"}


def check_token(authorization: str = Header(default="")):
    token = os.environ.get("AGENT_API_TOKEN", "")
    if not token:
        raise HTTPException(503, "agent API is off: set AGENT_API_TOKEN in .env")
    given = authorization.removeprefix("Bearer ").strip()
    if not secrets.compare_digest(given.encode(), token.encode()):
        raise HTTPException(401, "bad token")


def public_url(page_id):
    base = os.environ.get("PUBLIC_BASE_URL", "http://127.0.0.1:8100").rstrip("/")
    return f"{base}/{page_id}/"


# --- the worker thread --------------------------------------------------------------------

async def on_worker(make_coroutine, timeout=600):
    """Run a coroutine on the studio's worker thread (Cognee's single owner) and await it."""
    from app.server import _loop, _worker

    future = _worker.submit(lambda: _loop.run_until_complete(make_coroutine()))
    return await asyncio.wait_for(asyncio.wrap_future(future), timeout)


def start(make_coroutine):
    """Queue a job on the worker thread; GET /api/jobs/{id} follows it."""
    from app.server import _loop, _worker

    while len(jobs) >= MAX_JOBS:
        jobs.pop(next(iter(jobs)))
    job_id = uuid.uuid4().hex[:12]
    jobs[job_id] = {"status": "queued", "result": None, "error": None, "created": time.time()}

    def run():
        jobs[job_id]["status"] = "running"
        try:
            jobs[job_id].update(status="done", result=_loop.run_until_complete(make_coroutine()))
        except Exception as error:  # reported to the agent, never crashes the server
            jobs[job_id].update(status="error", error=str(error)[:300])

    _worker.submit(run)
    return job_id


@router.get("/jobs/{job_id}", dependencies=[Depends(check_token)])
def job_status(job_id: str):
    if job_id not in jobs:
        raise HTTPException(404, "unknown job")
    return {k: v for k, v in jobs[job_id].items() if k != "created"}


# --- sketch -> site -----------------------------------------------------------------------

def _pages():
    return json.loads(PAGES_FILE.read_text()) if PAGES_FILE.exists() else {}


def _publish(output, page_id):
    """Copy the built page and its assets to published/<page_id>/ (served by serve_published)."""
    target = PUBLISHED_DIR / page_id
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    shutil.copy2(output, target / "index.html")
    assets = output.parent / "assets"
    if assets.is_dir():
        shutil.copytree(assets, target / "assets")
    return (target / "index.html").stat().st_size


async def _in_workspace(session_id, work):
    """Run work() with pipeline pointed at one agent session's folder, then point it back."""
    previous = pipeline.WORK_DIR
    pipeline.use_workspace(sessions.folder(session_id) / "out")
    try:
        return await work()
    finally:
        pipeline.use_workspace(previous)


@router.post("/sketch2site", dependencies=[Depends(check_token)])
async def sketch2site(image: UploadFile = File(...), goal: str = Form(...), job_ref: str = Form("")):
    from app.server import read_image

    picture = await read_image(image)
    goal = " ".join(goal.split())[:500] or "a web page from this sketch"
    session = {"id": sessions.create(goal)}
    frames = sessions.folder(session["id"]) / "frames"
    frames.mkdir(parents=True, exist_ok=True)
    path = frames / "sketch.jpg"
    picture.convert("RGB").save(path, "JPEG", quality=90)
    sessions.log(session["id"], "agent request", detail={"job_ref": job_ref[:80], "goal": goal})

    async def build():
        async def work():
            record = await pipeline.run(path, goal=goal, use_memory=False, session_id=session["id"])
            if not record.get("output"):
                raise ValueError(record.get("note") or "nothing was built")
            page_id = secrets.token_urlsafe(9).replace("-", "a").replace("_", "b")[:12]
            size = _publish(pipeline.SCENES[record["scene"]]["output"], page_id)
            pages = _pages()
            pages[page_id] = session["id"]
            PAGES_FILE.write_text(json.dumps(pages))
            sessions.log(session["id"], "published", detail={"page_id": page_id})
            return {"page_id": page_id, "url": public_url(page_id), "html_bytes": size,
                    "elements": [e.get("text") or e.get("shape") for e in record["seen"]["elements"]]}
        return await _in_workspace(session["id"], work)

    return {"job": start(build)}


class EditRequest(BaseModel):
    instruction: str


@router.post("/sketch2site/{page_id}/edit", dependencies=[Depends(check_token)])
def sketch2site_edit(page_id: str, body: EditRequest):
    session_id = _pages().get(page_id)
    if not session_id:
        raise HTTPException(404, "unknown page")
    instruction = " ".join(body.instruction.split())[:500]
    if not instruction:
        raise HTTPException(400, "say what to change")

    async def edit():
        async def work():
            record = await pipeline.run(None, instruction=instruction, use_memory=False, session_id=session_id)
            size = _publish(pipeline.SCENES[record["scene"]]["output"], page_id)
            sessions.log(session_id, "agent edit", detail={"instruction": instruction})
            return {"page_id": page_id, "url": public_url(page_id), "html_bytes": size,
                    "note": record.get("note")}
        return await _in_workspace(session_id, work)

    return {"job": start(edit)}


# --- memory, one private space per caller -------------------------------------------------

class Teach(BaseModel):
    tenant: str
    fact: str
    kind: str = "brand"


class Recall(BaseModel):
    tenant: str
    question: str


class Forget(BaseModel):
    tenant: str
    id: str


def _kind(kind):
    if kind not in memory.TENANT_KINDS:
        raise HTTPException(400, f"kind must be one of {memory.TENANT_KINDS}")
    return kind


@router.post("/memory/teach", dependencies=[Depends(check_token)])
async def memory_teach(body: Teach):
    fact = " ".join(body.fact.split())[:1000]
    if not body.tenant or not fact:
        raise HTTPException(400, "tenant and fact are required")
    dataset = memory.tenant_dataset(body.tenant, _kind(body.kind))
    await on_worker(lambda: memory.teach(fact, dataset=dataset))
    items = await on_worker(lambda: memory.learned(dataset))
    newest = next((i for i in items if fact in i["text"]), None)
    return {"stored": True, "id": newest and newest["id"], "kind": body.kind}


@router.post("/memory/recall", dependencies=[Depends(check_token)])
async def memory_recall(body: Recall):
    if not body.tenant or not body.question.strip():
        raise HTTPException(400, "tenant and question are required")
    found = await on_worker(lambda: memory.tenant_recall(body.tenant, body.question.strip()[:500]))
    return {"memories": [m["text"][:600] for m in found]}


@router.post("/memory/forget", dependencies=[Depends(check_token)])
async def memory_forget(body: Forget):
    for kind in memory.TENANT_KINDS:
        dataset = memory.tenant_dataset(body.tenant, kind)
        try:
            await on_worker(lambda: memory.forget(body.id, dataset=dataset))
            return {"forgot": body.id}
        except ValueError:
            continue
    raise HTTPException(404, "no such fact for this tenant")


@router.get("/memory/list", dependencies=[Depends(check_token)])
async def memory_list(tenant: str):
    out = []
    for kind in memory.TENANT_KINDS:
        dataset = memory.tenant_dataset(tenant, kind)
        for item in await on_worker(lambda: memory.learned(dataset)):
            out.append({"id": item["id"], "kind": kind,
                        "text": item["text"].removeprefix("Taught by the user:").strip()})
    return {"facts": out}


# --- the gate, stateless ------------------------------------------------------------------

@router.post("/gate/compare", dependencies=[Depends(check_token)])
async def gate_compare(before: UploadFile = File(...), after: UploadFile = File(...),
                       level: str = Form("medium"), marked: int = 0):
    from app.server import read_image

    a, b = await read_image(before), await read_image(after)
    result = gate.compare(a, b, level)
    if marked and result["changed"]:
        buffer = io.BytesIO()
        image = b.convert("RGB")
        if result["box"]:
            from PIL import ImageDraw

            ImageDraw.Draw(image).rectangle(result["box"], outline=(230, 30, 30), width=5)
        image.save(buffer, "JPEG", quality=85)
        result["marked_jpeg"] = base64.b64encode(buffer.getvalue()).decode()
    return result

