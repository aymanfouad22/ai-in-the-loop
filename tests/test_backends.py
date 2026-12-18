"""Which model backend serves which call (app/vision.py), with no network."""

import pytest

from app import vision


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("AI_BACKEND", "AGENT_BACKEND"):
        monkeypatch.delenv(name, raising=False)


def test_default_is_claude_sdk():
    assert vision.choose_backend() == "claude-sdk"


def test_ai_backend_is_used_for_text(monkeypatch):
    monkeypatch.setenv("AI_BACKEND", "asi1")
    assert vision.choose_backend() == "asi1"


def test_asi1_with_an_image_falls_back_to_claude_sdk(monkeypatch):
    monkeypatch.setenv("AI_BACKEND", "asi1")
    assert vision.choose_backend(image_path="frame.jpg") == "claude-sdk"


def test_agent_backend_overrides_only_the_agent_loop(monkeypatch):
    monkeypatch.setenv("AI_BACKEND", "codex")
    monkeypatch.setenv("AGENT_BACKEND", "asi1")
    assert vision.agent_backend() == "asi1"
    assert vision.choose_backend() == "codex"            # vision and builds keep AI_BACKEND


def test_agent_backend_defaults_to_ai_backend(monkeypatch):
    monkeypatch.setenv("AI_BACKEND", "gemini")
    assert vision.agent_backend() == "gemini"


def test_unknown_backend_is_ignored(monkeypatch):
    monkeypatch.setenv("AI_BACKEND", "nonsense")
    assert vision.choose_backend() == "claude-sdk"


def test_asi1_call_goes_to_the_asi1_endpoint(monkeypatch):
    seen = {}

    def fake(url, key_name, model, prompt, image_path, max_tokens):
        seen.update(url=url, key=key_name, model=model, image=image_path)
        return "ok"

    monkeypatch.setattr(vision, "_ask_openai_compatible", fake)
    monkeypatch.setenv("ASI1_MODEL", "asi1-mini")
    assert vision.ask("hi", backend="asi1") == "ok"
    assert seen == {"url": vision.ASI1_CHAT_URL, "key": "ASI1_API_KEY", "model": "asi1-mini", "image": None}
