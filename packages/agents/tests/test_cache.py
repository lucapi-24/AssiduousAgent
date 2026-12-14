from pathlib import Path

from pydantic import BaseModel

from agents.cache import CachedLLM
from agents.llm import ImagePart, TextPart
from agents.testing import FakeLLM


class Answer(BaseModel):
    company: str


def _leftovers(directory: Path) -> list[Path]:
    return list(directory.glob("*.tmp"))


async def _ask(llm: CachedLLM, text: str, image: bytes = b"png") -> Answer:
    result = await llm.parse(
        model="m",
        system="s",
        content=[TextPart(text), ImagePart(image)],
        output_type=Answer,
        max_tokens=10,
        effort="low",
    )
    return result.output


async def test_repeated_request_is_served_from_disk(tmp_path: Path) -> None:
    fake = FakeLLM().queue(Answer(company="Senus PLC"), Answer(company="Other"))
    cached = CachedLLM(fake, tmp_path)

    first = await _ask(cached, "page 1")
    again = await CachedLLM(FakeLLM(), tmp_path).parse(  # fresh process, same directory
        model="m",
        system="s",
        content=[TextPart("page 1"), ImagePart(b"png")],
        output_type=Answer,
        max_tokens=10,
        effort="low",
    )

    assert first == again.output == Answer(company="Senus PLC")
    assert again.usage.input_tokens == 10
    assert len(fake.calls) == 1


async def test_any_change_in_the_request_misses(tmp_path: Path) -> None:
    fake = FakeLLM().queue(*(Answer(company=str(i)) for i in range(3)))
    cached = CachedLLM(fake, tmp_path)

    await _ask(cached, "page 1")
    await _ask(cached, "page 2")
    await _ask(cached, "page 1", image=b"other png")

    assert (cached.hits, cached.misses) == (0, 3)
    assert not _leftovers(tmp_path)
