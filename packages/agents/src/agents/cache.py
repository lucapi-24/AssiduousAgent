"""On-disk cache of structured LLM answers, for re-running ingestion on the same document.

A request is identified by everything that can change the answer (model, prompt, content,
schema, limits), so editing a prompt or a page naturally misses the cache. Meant for local
runs and evaluation, not for the multi-tenant worker.
"""

import asyncio
import hashlib
import json
import logging
from dataclasses import asdict
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from agents.llm import ContentPart, Effort, LLMResult, LLMUsage, StructuredLLM, TextPart

logger = logging.getLogger(__name__)


def request_key(
    *,
    model: str,
    system: str,
    content: list[ContentPart],
    output_type: type[BaseModel],
    max_tokens: int,
    effort: Effort,
) -> str:
    digest = hashlib.sha256()
    head = {
        "model": model,
        "system": system,
        "schema": output_type.model_json_schema(),
        "max_tokens": max_tokens,
        "effort": effort,
    }
    digest.update(json.dumps(head, sort_keys=True).encode())
    for part in content:
        if isinstance(part, TextPart):
            digest.update(b"\x00text\x00" + part.text.encode())
        else:
            digest.update(b"\x00image\x00" + hashlib.sha256(part.png).digest())
    return digest.hexdigest()


class CachedLLM:
    """``StructuredLLM`` that answers repeated requests from ``directory``."""

    def __init__(self, inner: StructuredLLM, directory: Path) -> None:
        self._inner = inner
        self._directory = directory
        self.hits = 0
        self.misses = 0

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
        key = request_key(
            model=model,
            system=system,
            content=content,
            output_type=output_type,
            max_tokens=max_tokens,
            effort=effort,
        )
        path = self._directory / f"{key}.json"
        stored = await asyncio.to_thread(_read, path)
        if stored is not None:
            self.hits += 1
            logger.info("%s answered from cache (%s)", model, output_type.__name__)
            return LLMResult(
                output_type.model_validate(stored["output"]), LLMUsage(**stored["usage"])
            )
        result = await self._inner.parse(
            model=model,
            system=system,
            content=content,
            output_type=output_type,
            max_tokens=max_tokens,
            effort=effort,
            allow_fallback=allow_fallback,
        )
        self.misses += 1
        if result.usage.model != model:
            return result  # a stand-in answered: do not keep it as the requested model's answer
        payload = {"output": result.output.model_dump(mode="json"), "usage": asdict(result.usage)}
        await asyncio.to_thread(_write, path, payload)
        return result


def _read(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    stored: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return stored


def _write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Write then rename so an interrupted run never leaves a truncated entry behind.
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload), encoding="utf-8")
    tmp.replace(path)
