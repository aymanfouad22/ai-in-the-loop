"""Sessions: one goal, its sources, its output and a log of everything that happened.

SQLite (Python's built-in sqlite3): one local file, no server, no extra dependency, and the
app is a single process. Each session also gets its own folder for frames and output.
"""

import json
import sqlite3
import threading
import time
import uuid

from app.memory import ROOT

SESSIONS_DIR = ROOT / "sessions"
DB_FILE = SESSIONS_DIR / "sessions.db"
_lock = threading.Lock()


def _db():
    SESSIONS_DIR.mkdir(exist_ok=True)
    db = sqlite3.connect(DB_FILE)
    db.row_factory = sqlite3.Row
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY, goal TEXT NOT NULL, created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL REFERENCES sessions(id),
            time REAL NOT NULL, kind TEXT NOT NULL, source TEXT, detail TEXT, image TEXT);
        CREATE INDEX IF NOT EXISTS events_by_session ON events(session_id, id);
        """
    )
    return db


def folder(session_id):
    return SESSIONS_DIR / session_id


def create(goal):
    session_id = time.strftime("%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    with _lock, _db() as db:
        db.execute("INSERT INTO sessions VALUES (?, ?, ?)", (session_id, goal, time.time()))
    folder(session_id).mkdir(parents=True, exist_ok=True)
    log(session_id, "session started", detail={"goal": goal})
    return session_id


def get(session_id):
    with _db() as db:
        row = db.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    return dict(row) if row else None


def latest():
    with _db() as db:
        row = db.execute("SELECT * FROM sessions ORDER BY created DESC LIMIT 1").fetchone()
    return dict(row) if row else None


def all_sessions():
    with _db() as db:
        rows = db.execute(
            "SELECT s.*, COUNT(e.id) AS events FROM sessions s LEFT JOIN events e "
            "ON e.session_id = s.id GROUP BY s.id ORDER BY s.created DESC").fetchall()
    return [dict(r) for r in rows]


def set_goal(session_id, goal):
    with _lock, _db() as db:
        db.execute("UPDATE sessions SET goal = ? WHERE id = ?", (goal, session_id))
    log(session_id, "goal changed", detail={"goal": goal})


def log(session_id, kind, source=None, detail=None, image=None):
    with _lock, _db() as db:
        db.execute(
            "INSERT INTO events (session_id, time, kind, source, detail, image) VALUES (?, ?, ?, ?, ?, ?)",
            (session_id, time.time(), kind, source, json.dumps(detail or {}, default=str),
             str(image) if image else None))


def events(session_id, limit=200):
    with _db() as db:
        rows = db.execute(
            "SELECT * FROM events WHERE session_id = ? ORDER BY id DESC LIMIT ?",
            (session_id, limit)).fetchall()
    return [{**dict(r), "detail": json.loads(r["detail"] or "{}")} for r in reversed(rows)]
