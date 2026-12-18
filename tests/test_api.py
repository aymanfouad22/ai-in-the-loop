"""Internal agent API: gate comparison, tenant isolation, auth (no network, no models)."""

from PIL import Image, ImageDraw
import pytest
from fastapi.testclient import TestClient

from app import gate, memory
from app.server import app


def canvas(size=(640, 480)):
    return Image.new("RGB", size, "white")


def test_compare_no_change():
    result = gate.compare(canvas(), canvas())
    assert result == {"changed": False, "change": 0.0, "box": None, "level": "medium"}


def test_compare_small_change_below_threshold():
    after = canvas()
    ImageDraw.Draw(after).rectangle((300, 200, 312, 210), fill="black")  # a tiny dot
    result = gate.compare(canvas(), after, "high")
    assert result["changed"] is False and result["box"] is None


def test_compare_big_change_box_in_original_pixels():
    after = canvas()
    ImageDraw.Draw(after).rectangle((400, 100, 600, 300), fill="black")
    result = gate.compare(canvas(), after, "medium")
    assert result["changed"] is True
    x0, y0, x1, y1 = result["box"]
    # the work image is 160x120, so the box is within one work pixel (4 px) plus blur of the truth
    assert abs(x0 - 400) <= 16 and abs(y0 - 100) <= 16 and abs(x1 - 600) <= 16 and abs(y1 - 300) <= 16


def test_tenant_datasets_are_private_and_stable():
    a = memory.tenant_dataset("agent1qalice", "brand")
    assert a == memory.tenant_dataset("agent1qalice", "brand")
    assert a != memory.tenant_dataset("agent1qbob", "brand")
    assert a.startswith("brand_") and len(a) == len("brand_") + 16
    assert a not in ("brand", "vocabulary")
    with pytest.raises(ValueError):
        memory.tenant_dataset("agent1qalice", "secrets")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("AGENT_API_TOKEN", "test-token")
    return TestClient(app, base_url="http://127.0.0.1:8000")


def test_api_needs_the_token(client):
    assert client.get("/api/jobs/nope").status_code == 401
    assert client.get("/api/jobs/nope", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/api/jobs/nope", headers={"Authorization": "Bearer test-token"}).status_code == 404


def test_api_is_off_without_a_token(monkeypatch):
    monkeypatch.delenv("AGENT_API_TOKEN", raising=False)
    client = TestClient(app, base_url="http://127.0.0.1:8000")
    assert client.get("/api/jobs/x", headers={"Authorization": "Bearer "}).status_code == 503


def test_gate_compare_endpoint(client):
    import io

    def jpeg(image):
        buffer = io.BytesIO()
        image.save(buffer, "JPEG")
        return buffer.getvalue()

    after = canvas()
    ImageDraw.Draw(after).rectangle((400, 100, 600, 300), fill="black")
    response = client.post("/api/gate/compare?marked=1", headers={"Authorization": "Bearer test-token"},
                           files={"before": ("a.jpg", jpeg(canvas())), "after": ("b.jpg", jpeg(after))},
                           data={"level": "low"})
    body = response.json()
    assert response.status_code == 200 and body["changed"] and body["marked_jpeg"]
