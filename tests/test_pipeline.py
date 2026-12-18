"""Pipeline guards that need no model (app/pipeline.py)."""

import asyncio
import json

import pytest

from app import pipeline


@pytest.mark.parametrize("reply", ["Sorry, I can't help with that.", "", "no tags > here"])
def test_extract_html_refuses_prose(reply):
    with pytest.raises(ValueError):
        pipeline.extract_html(reply)


def test_extract_html_strips_code_fences():
    assert pipeline.extract_html("```html\n<section>x</section>\n```") == "<section>x</section>"


def test_whole_page_needs_html_or_body():
    with pytest.raises(ValueError):
        pipeline.extract_html("<div>only a fragment</div>", whole_page=True)
    assert pipeline.extract_html("<!DOCTYPE html><html><body>x</body></html>", whole_page=True)


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    previous = pipeline.WORK_DIR
    pipeline.use_workspace(tmp_path)
    yield tmp_path
    pipeline.use_workspace(previous)


def test_context_is_used_but_never_saved_as_the_goal(workspace, monkeypatch):
    seen_prompts = []
    monkeypatch.setattr(pipeline.vision, "ask_json", lambda *a, **k: {"surface": "paper", "elements": [
        {"shape": "box", "position": "top", "text": "Hi", "meaning": "header"}]})

    def fake_build(config, seen, memories, goal, instruction=None):
        seen_prompts.append(goal)
        config["output"].parent.mkdir(parents=True, exist_ok=True)
        config["output"].write_text("<html><body><!-- section:hero -->x<!-- /section:hero --></body></html>")

    monkeypatch.setattr(pipeline, "build", fake_build)
    frame = workspace / "frame.jpg"
    frame.write_bytes(b"x")
    asyncio.run(pipeline.run(frame, goal="a coffee site", use_memory=False, context="price is $18"))
    assert "price is $18" in seen_prompts[0]
    assert json.loads(pipeline.STATE_FILE.read_text())["goal"] == "a coffee site"


def test_nothing_new_ignores_context(workspace, monkeypatch):
    test_context_is_used_but_never_saved_as_the_goal(workspace, monkeypatch)
    monkeypatch.setattr(pipeline, "describe_new", lambda *a, **k: {"surface": "paper", "elements": []})
    record = asyncio.run(pipeline.run(workspace / "frame.jpg", goal="a coffee site", use_memory=False,
                                      context="something different this time"))
    assert record["note"] == "Nothing new in this frame."
