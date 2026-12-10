from collections.abc import AsyncIterator
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from assiduous_api.db.session import get_session


def test_live(client: TestClient) -> None:
    response = client.get("/api/v1/health/live")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_security_headers_and_request_id(client: TestClient) -> None:
    response = client.get("/api/v1/health/live", headers={"X-Request-ID": "abc"})
    assert response.headers["X-Request-ID"] == "abc"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"


def test_ready_returns_503_when_database_down(client: TestClient) -> None:
    async def broken_session() -> AsyncIterator[AsyncMock]:
        session = AsyncMock()
        session.execute.side_effect = ConnectionError("db down")
        yield session

    client.app.dependency_overrides[get_session] = broken_session  # type: ignore[attr-defined]
    response = client.get("/api/v1/health/ready")
    assert response.status_code == 503
