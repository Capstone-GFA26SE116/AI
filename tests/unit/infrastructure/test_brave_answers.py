import asyncio
import json
from decimal import Decimal

import httpx
import pytest
from pydantic import SecretStr

from metanoia_ai.application.ports.llm_client import LLMError
from metanoia_ai.domain.project_context import WebCitation
from metanoia_ai.infrastructure.llm.brave_answers import URL, BraveAnswers, parse_answer


def test_stream_with_provider_citations_and_usage():
    def handler(request):
        assert str(request.url) == URL
        assert request.headers["X-Subscription-Token"] == "fake-token"
        body = json.loads(request.content)
        assert body["stream"] is True
        assert body["enable_citations"] is True
        assert "VNR202" in body["messages"][0]["content"]
        parts = (
            "Tài liệu của trường",
            '<citation>{"number":1,',
            '"url":"https://university.example/syllabus"}</citation>.',
            '<usage>{"X-Request-Tokens-In":100,"X-Request-Total-Cost":0.01}</usage>',
        )
        frames = [
            "data: " + json.dumps({"choices": [{"delta": {"content": part}}]})
            for part in parts
        ]
        return httpx.Response(200, text="\n\n".join([*frames, "data: [DONE]"]))

    search = BraveAnswers(SecretStr("fake-token"), httpx.MockTransport(handler))
    answer, usage = asyncio.run(search.research("VNR202"))
    assert answer.summary == "Tài liệu của trường [1]."
    assert answer.sources == (WebCitation(1, "https://university.example/syllabus"),)
    assert usage.succeeded
    assert usage.cost == Decimal("0.01")


def test_invalid_urls_do_not_count_as_sources():
    result, _ = parse_answer(
        'Nhận định <citation>{"number":1,"url":"javascript:alert(1)"}</citation>'
    )
    assert result.summary == ""
    assert result.sources == ()


def test_provider_failure_logs_status_and_uses_a_generic_error(caplog):
    search = BraveAnswers(
        SecretStr("fake-token"),
        httpx.MockTransport(
            lambda _: httpx.Response(403, text="private provider detail")
        ),
    )
    with pytest.raises(LLMError, match="Web research unavailable"):
        asyncio.run(search.research("VNR202"))
    assert "Brave Answers returned HTTP 403" in caplog.text
    assert "private provider detail" not in caplog.text
    assert "fake-token" not in caplog.text
