import asyncio

import httpx
import pytest
from pydantic import SecretStr

from metanoia_ai.application.ports.llm_client import LLMError
from metanoia_ai.infrastructure.llm.brave_search import URL, BraveSearch, SearchResult


def test_search_uses_web_endpoint_and_strict_filter():
    def handler(request):
        assert request.method == "GET"
        assert str(request.url).split("?")[0] == URL
        assert request.headers["X-Subscription-Token"] == "fake-token"
        assert request.url.params["q"] == "VNR202 đề cương"
        assert request.url.params["safesearch"] == "strict"
        return httpx.Response(
            200,
            json={
                "web": {
                    "results": [
                        {
                            "url": "https://university.example/syllabus",
                            "title": "<strong>Đề cương</strong>",
                            "description": "Chương 1 &amp; 2",
                        },
                        {"url": "javascript:alert(1)", "description": "invalid"},
                    ]
                }
            },
        )

    search = BraveSearch(SecretStr("fake-token"), httpx.MockTransport(handler))
    result = asyncio.run(search.search("VNR202 đề cương"))
    assert result == (
        SearchResult("https://university.example/syllabus", "Đề cương", "Chương 1 & 2"),
    )


def test_provider_failure_logs_status_without_secrets(caplog):
    search = BraveSearch(
        SecretStr("fake-token"),
        httpx.MockTransport(
            lambda _: httpx.Response(403, text="private provider detail")
        ),
    )
    with pytest.raises(LLMError, match="Web search unavailable"):
        asyncio.run(search.search("VNR202"))
    assert "Brave Web Search returned HTTP 403" in caplog.text
    assert "private provider detail" not in caplog.text
    assert "fake-token" not in caplog.text
