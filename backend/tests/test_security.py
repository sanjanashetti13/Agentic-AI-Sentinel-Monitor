import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import security


def _app(limit: int = 3) -> TestClient:
    app = FastAPI()
    security.install(app, security.RateLimiter(limit))

    @app.post("/api/things")
    def make() -> dict:
        return {"ok": True}

    @app.get("/api/things")
    def read() -> dict:
        return {"ok": True}

    @app.post("/api/internal/scheduler/tick")
    def tick() -> dict:
        return {"ok": True}

    return TestClient(app)


def test_headers_and_write_rate_limit() -> None:
    client = _app(limit=3)
    first = client.post("/api/things")
    assert first.headers["X-Frame-Options"] == "DENY"
    assert first.headers["X-Content-Type-Options"] == "nosniff"
    assert "default-src 'none'" in first.headers["Content-Security-Policy"]
    assert [client.post("/api/things").status_code for _ in range(2)] == [200, 200]
    limited = client.post("/api/things")
    assert limited.status_code == 429 and limited.headers["Retry-After"] == "60"
    assert client.get("/api/things").status_code == 200  # reads are not limited
    assert client.post("/api/internal/scheduler/tick").status_code == 200
    token = security.get_settings().scheduler_token
    assert client.post("/api/things", headers={"x-sentinel-scheduler": token}).status_code == 200
    # Clients are told apart by the address Cloudflare reports.
    assert client.post("/api/things", headers={"cf-connecting-ip": "203.0.113.9"}).status_code == 200


def test_oversized_body_is_refused() -> None:
    client = _app()
    big = "x" * (security.MAX_BODY_BYTES + 1)
    assert client.post("/api/things", content=big).status_code == 413


def test_window_slides() -> None:
    limiter = security.RateLimiter(2, window_seconds=60)
    assert limiter.allow("a", now=0) and limiter.allow("a", now=1)
    assert not limiter.allow("a", now=2)
    assert limiter.allow("a", now=61)


def test_internal_addresses_are_refused() -> None:
    with pytest.raises(security.UnsafeUrl):
        security.check_target_url("http://169.254.169.254/latest/meta-data/")
    with pytest.raises(security.UnsafeUrl):
        security.check_target_url("http://0.0.0.0:8000/")
    security.check_target_url("http://127.0.0.1:8765/papers", block_private=False)
    with pytest.raises(security.UnsafeUrl):
        security.check_target_url("http://127.0.0.1:8765/papers", block_private=True)
    with pytest.raises(security.UnsafeUrl):
        security.check_target_url("http://192.168.1.10/", block_private=True)
