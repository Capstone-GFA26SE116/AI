import json
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from metanoia_ai.api.auth import get_current_user_id
from metanoia_ai.api.deps import get_session
from metanoia_ai.api.main import app
from metanoia_ai.api.routes import project_context
from metanoia_ai.config import get_settings
from metanoia_ai.infrastructure.llm.brave_search import SearchResult
from tests.unit.api.test_auth import make_settings
from tests.unit.application.fakes import FakeLLMClient
from tests.unit.application.test_project_chat import World


@pytest.fixture
def context_client(monkeypatch):
    world = World()
    facts = {}

    class Store:
        async def record(self, user_id, conversation_id, fact):
            assert (user_id, conversation_id) == (world.user, world.chat_id)
            facts[fact.topic] = fact

        async def facts(self, user_id, project_id):
            assert (user_id, project_id) == (world.user, world.project.project_id)
            return tuple(facts.values())

    monkeypatch.setattr(
        project_context, "SqlProjectChatRepository", lambda _: world.repo
    )
    monkeypatch.setattr(project_context, "SqlProjectContextStore", lambda _: Store())
    monkeypatch.setattr(project_context, "SqlQuotaRepository", lambda _: world.quota)
    app.dependency_overrides[get_current_user_id] = lambda: world.user
    app.dependency_overrides[get_session] = lambda: None
    app.dependency_overrides[get_settings] = lambda: make_settings().model_copy(
        update={"brave_search_api_key": None, "brave_answers_api_key": None}
    )
    try:
        yield TestClient(app), f"/chat/projects/{world.project.project_id}"
    finally:
        app.dependency_overrides.clear()


def test_explicit_correction_replaces_the_previous_value(context_client):
    client, path = context_client
    for scope in ("Chương 1–6", "Chương 1–4"):
        response = client.post(
            f"{path}/context/confirmations", json={"topic": "scope", "statement": scope}
        )
        assert response.status_code == 200
    assert client.get(f"{path}/context").json() == {
        "confirmed": [{"topic": "scope", "statement": "Chương 1–4"}]
    }


def test_unknown_project_is_not_available(context_client):
    client, _ = context_client
    assert client.get(f"/chat/projects/{UUID(int=0)}/context").status_code == 404


def test_research_disabled_when_no_provider_key(context_client):
    client, path = context_client
    response = client.post(f"{path}/research", json={"keywords": "VNR202 đề cương"})
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "project_research_disabled"


@pytest.mark.parametrize("source_number", [1, 2])
def test_research_checks_citation_and_keeps_results_out_of_confirmations(
    context_client, monkeypatch, source_number
):
    client, path = context_client
    url = "https://university.example/syllabus"

    class Research:
        async def search(self, keywords):
            assert keywords == "VNR202 đề cương"
            return (SearchResult(url, "Đề cương", "Nhận định"),)

    llm = FakeLLMClient(
        json.dumps({"observations": [{"text": "Nhận định", "source": source_number}]})
    )
    monkeypatch.setattr(project_context, "BraveSearch", lambda _: Research())
    monkeypatch.setattr(project_context, "get_project_chat_llm_client", lambda *_: llm)
    app.dependency_overrides[get_settings] = lambda: make_settings().model_copy(
        update={
            "brave_search_api_key": None,
            "brave_answers_api_key": SecretStr("fake-token"),
            "gemini_api_key": SecretStr("fake-llm-token"),
            "llm_model": "fake",
            "llm_input_price_per_1m": 0.1,
            "llm_output_price_per_1m": 0.1,
        }
    )
    response = client.post(f"{path}/research", json={"keywords": "VNR202 đề cương"})
    assert url not in llm.prompts[0]
    if source_number == 1:
        assert response.status_code == 200
        assert response.json() == {
            "summary": "Nhận định [1]",
            "sources": [{"number": 1, "url": url}],
        }
    else:
        assert response.status_code == 502
        assert response.json()["detail"]["code"] == "project_research_failed"
    assert client.get(f"{path}/context").json() == {"confirmed": []}
