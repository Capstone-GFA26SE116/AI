"""Gemini first; when it fails (quota, 503, timeout), the second provider. Plan LLM-fallback."""

import logging
from time import perf_counter
from typing import Any

from metanoia_ai.application.ports.llm_client import LLMClient, LLMError, LLMResponse

logger = logging.getLogger(__name__)


class FallbackLLMClient:
    """Implements LLMClient. The callers keep their own retries and answer checks."""

    def __init__(self, primary: LLMClient, secondary: LLMClient) -> None:
        self.primary = primary
        self.secondary = secondary

    async def generate_json(
        self, prompt: str, response_schema: dict[str, Any]
    ) -> LLMResponse:
        try:
            return await self.primary.generate_json(prompt, response_schema)
        except LLMError as first:
            logger.warning(
                "Primary LLM failed, using the fallback (model %s)", first.model
            )
            started = perf_counter()
            try:
                response = await self.secondary.generate_json(prompt, response_schema)
            except LLMError as second:
                logger.warning(
                    "Fallback LLM failed (model %s, %d ms)",
                    second.model,
                    round((perf_counter() - started) * 1000),
                )
                raise LLMError(
                    f"{first} / fallback: {second}", model=second.model or first.model
                ) from second
            logger.info(
                "Fallback LLM answered (model %s, %d ms)",
                response.model,
                round((perf_counter() - started) * 1000),
            )
            return response
