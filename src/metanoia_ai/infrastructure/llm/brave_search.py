"""Retrieve public search snippets and their URLs from Brave Web Search."""

import asyncio
import logging
import re
from dataclasses import dataclass
from html import unescape
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr

from metanoia_ai.application.ports.llm_client import LLMError

URL = "https://api.search.brave.com/res/v1/web/search"
MODEL = "brave-web-search"
RESULT_LIMIT = 5
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SearchResult:
    url: str
    title: str
    snippet: str


class BraveSearch:
    def __init__(
        self, api_key: SecretStr, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self.api_key = api_key
        self.transport = transport

    async def search(self, keywords: str) -> tuple[SearchResult, ...]:
        try:
            async with (
                asyncio.timeout(8),
                httpx.AsyncClient(transport=self.transport) as client,
            ):
                response = await client.get(
                    URL,
                    params={
                        "q": keywords,
                        "count": RESULT_LIMIT,
                        "safesearch": "strict",
                    },
                    headers={
                        "X-Subscription-Token": self.api_key.get_secret_value().strip(),
                        "Accept": "application/json",
                    },
                )
                response.raise_for_status()
                return parse_results(response.json())
        except httpx.HTTPStatusError as error:
            logger.warning(
                "Brave Web Search returned HTTP %d", error.response.status_code
            )
            raise LLMError("Web search unavailable", model=MODEL) from error
        except (
            httpx.HTTPError,
            TimeoutError,
            ValueError,
            AttributeError,
            TypeError,
        ) as error:
            logger.warning("Brave Web Search request failed (%s)", type(error).__name__)
            raise LLMError("Web search unavailable", model=MODEL) from error


def parse_results(payload: dict) -> tuple[SearchResult, ...]:
    items = (payload.get("web") or {}).get("results", [])
    results: dict[str, SearchResult] = {}
    for item in items[:RESULT_LIMIT]:
        url = item.get("url")
        if not isinstance(url, str) or any(char.isspace() for char in url):
            continue
        try:
            parsed = urlsplit(url)
        except ValueError:
            continue
        if (
            parsed.scheme not in {"https", "http"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            continue
        snippet = clean_text(item.get("description"), 650)
        if snippet:
            results.setdefault(
                url, SearchResult(url, clean_text(item.get("title"), 200), snippet)
            )
    return tuple(results.values())


def clean_text(value: object, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(re.sub(r"<[^>]*>", " ", unescape(value)).split())[:limit]
