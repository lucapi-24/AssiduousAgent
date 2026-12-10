import pytest
from fastapi.testclient import TestClient

from assiduous_api.core.config import Settings
from assiduous_api.main import create_app


@pytest.fixture
def settings() -> Settings:
    return Settings(environment="test", jwt_secret="x" * 64)  # type: ignore[arg-type]


@pytest.fixture
def client(settings: Settings) -> TestClient:
    return TestClient(create_app(settings))
