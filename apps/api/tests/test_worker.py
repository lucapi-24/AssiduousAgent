import pytest
from pydantic import SecretStr

from agents.gemini import GeminiLLM
from assiduous_api.core.config import Settings
from assiduous_api.worker import build_llm


async def test_missing_key_fails_with_clear_message() -> None:
    llm = build_llm(Settings(environment="test", llm_provider="gemini", gemini_api_key=None))
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY is not configured"):
        await llm.parse(
            model="m", system="s", content=[], output_type=object, max_tokens=1, effort="low"
        )


def test_gemini_is_the_default_provider() -> None:
    settings = Settings(environment="test", gemini_api_key=SecretStr("k"))
    assert settings.llm_provider == "gemini"
    assert isinstance(build_llm(settings), GeminiLLM)
