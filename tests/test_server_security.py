"""Other websites must not be able to drive the local server (app/server.py local_only)."""

import pytest
from fastapi.testclient import TestClient

from app.server import app


@pytest.fixture(scope="module")
def client():
    return TestClient(app, base_url="http://127.0.0.1:8000")


def test_post_without_header_is_refused(client):
    assert client.post("/gate/reset").status_code == 403


def test_post_with_header_is_allowed(client):
    assert client.post("/gate/reset", headers={"X-AIL": "1"}).status_code == 200


def test_foreign_host_is_refused_even_for_get(client):
    assert client.get("/state", headers={"Host": "evil.example:8000"}).status_code == 403


def test_get_from_our_host_works(client):
    assert client.get("/state").status_code == 200
