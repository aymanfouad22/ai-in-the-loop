"""The lead and its specialists (app/agent.py), with the model and tools faked."""

import asyncio

import pytest

from app import agent


@pytest.fixture
def fake(monkeypatch):
    """Script the model's choices and record tool calls; no model, no Cognee, no pipeline."""
    script, calls, logged = [], [], []

    def ask_json(prompt, max_tokens=400, backend=None):
        return script.pop(0)

    async def call_tool(tool, args, session_id, goal, sources, use_memory):
        calls.append((tool, args))
        return {"mode": "build", "note": f"{tool} done"} if tool in ("build_from", "edit_output") else "ok"

    monkeypatch.setattr(agent.vision, "ask_json", ask_json)
    monkeypatch.setattr(agent, "call_tool", call_tool)
    monkeypatch.setattr(agent.sessions, "log", lambda *a, **k: logged.append((a, k)))
    monkeypatch.setattr(agent.sessions, "events", lambda *a, **k: [])
    monkeypatch.setattr(agent.pipeline, "story_text", lambda: "")
    monkeypatch.setattr(agent.hand, "marked_text", lambda: None)
    return script, calls, logged


SOURCES = {"camera": {"frame": "f.jpg", "changed": 1.0, "change": 0.1}}


def test_lead_delegates_a_doodle_to_the_camera_agent(fake):
    script, calls, _ = fake
    script += [{"thought": "new drawing", "tool": "delegate", "args": {"agent": "camera", "task": "build it"}},
               {"thought": "build", "tool": "build_from", "args": {"source": "camera"}},
               {"thought": "done", "tool": "finish", "args": {"reason": "built"}}]
    result = asyncio.run(agent.run("s", "a coffee site", SOURCES, trigger="camera"))
    assert calls == [("build_from", {"source": "camera"})]
    assert result["mode"] == "build" and [s["tool"] for s in result["lead_steps"]] == ["delegate", "finish"]


def test_screen_agent_only_has_screen_tools(fake):
    script, calls, _ = fake
    script += [{"tool": "delegate", "args": {"agent": "screen", "task": "open Safari"}},
               {"tool": "build_from", "args": {"source": "camera"}},   # not a screen tool
               {"tool": "finish", "args": {"reason": "done"}}]
    asyncio.run(agent.run("s", "open Safari", SOURCES, message="open safari"))
    assert ("build_from", {"source": "camera"}) not in calls  # refused, fell back to finish


def test_lead_answers_a_question_without_delegating(fake):
    script, calls, logged = fake
    script += [{"thought": "a question", "tool": "reply", "args": {"text": "I'm building your coffee site."}}]
    result = asyncio.run(agent.run("s", "a coffee site", SOURCES, message="what are you doing?"))
    assert calls == [] and result["note"] == "I'm building your coffee site."
    assert any(a[1] == "lead says" for a, _ in logged)


def test_invalid_lead_reply_falls_back_to_camera(fake):
    script, calls, _ = fake
    script += [{"thought": "??"},
               {"tool": "nonsense"},                                  # camera agent: invalid -> build_from
               {"tool": "finish", "args": {}}]
    asyncio.run(agent.run("s", "a site", SOURCES, trigger="camera"))
    assert calls == [("build_from", {"source": "camera"})]


def test_text_change_uses_edit_output(fake):
    script, calls, _ = fake
    script += [{"tool": "delegate", "args": {"agent": "camera", "task": "make the header darker"}},
               {"tool": "edit_output", "args": {"instruction": "make the header darker"}},
               {"tool": "reply", "args": {"text": "Done: the header is darker."}}]
    result = asyncio.run(agent.run("s", "a site", {}, message="make the header darker"))
    assert calls == [("edit_output", {"instruction": "make the header darker"})]
    assert result["note"] == "Done: the header is darker."
