"""A scripted StructuredLLM for tests: returns queued outputs per output type and records calls."""

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from agents.llm import ContentPart, Effort, LLMResult, LLMUsage


@dataclass
class Call:
    model: str
    output_type: type[BaseModel]
    content: list[ContentPart]
    allow_fallback: bool = True


@dataclass
class FakeLLM:
    responses: dict[type[BaseModel], list[BaseModel]] = field(
        default_factory=lambda: defaultdict(list)
    )
    calls: list[Call] = field(default_factory=list)

    def queue(self, *outputs: BaseModel) -> "FakeLLM":
        for output in outputs:
            self.responses[type(output)].append(output)
        return self

    async def parse[T: BaseModel](
        self,
        *,
        model: str,
        system: str,
        content: list[ContentPart],
        output_type: type[T],
        max_tokens: int,
        effort: Effort,
        allow_fallback: bool = True,
    ) -> LLMResult[T]:
        self.calls.append(Call(model, output_type, content, allow_fallback))
        queued: list[Any] = self.responses[output_type]
        if not queued:
            msg = f"No scripted response for {output_type.__name__}"
            raise AssertionError(msg)
        return LLMResult(queued.pop(0), LLMUsage(model=model, input_tokens=10, output_tokens=5))
