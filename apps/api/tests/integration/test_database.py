"""Runs only against a real Postgres (CI service or docker compose): ``pytest -m integration``."""

import pytest
from fastapi.testclient import TestClient

from assiduous_api.main import create_app

from .conftest import FakeQueue

pytestmark = pytest.mark.integration


def test_ready_with_real_database() -> None:
    with TestClient(create_app(queue=FakeQueue())) as client:
        response = client.get("/api/v1/health/ready")
    assert response.status_code == 200
