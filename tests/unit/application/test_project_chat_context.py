"""Project memory is explicit, project-scoped and independent of the web UI."""

from dataclasses import replace
from uuid import uuid4

import pytest

from metanoia_ai.application.use_cases.send_task_chat_message import (
    AIUnavailableError,
    InvalidMessageError,
)
from tests.unit.application.fakes import FakeLLMClient
from tests.unit.application.test_project_chat import OTHER, QUESTION, World, run
from tests.unit.application.test_project_chat_documents import DocWorld


def new_chat(world, project=None):
    return run(
        world.repo.create_conversation(
            world.user, (project or world.project).project_id, "New project chat"
        )
    ).conversation_id


def test_decisions_follow_the_project_and_latest_value_wins():
    world = World()
    no_llm = FakeLLMClient()
    world.send(no_llm, "Chốt: Thanh toán = bỏ thanh toán online")
    other_chat = new_chat(world)
    world.send(no_llm, "Chốt: thanh toán = thanh toán bằng QR", chat_id=other_chat)
    assert no_llm.prompts == []
    assert world.calls_used == 0

    for chat_id in (new_chat(world), world.chat_id):
        llm = FakeLLMClient(QUESTION)
        world.send(llm, "Lập kế hoạch", chat_id=chat_id)
        assert "thanh toán bằng QR" in llm.prompts[0]
        assert "bỏ thanh toán online" not in llm.prompts[0]

    other_project = replace(world.project, project_id=uuid4())
    world.repo.add_project(world.user, other_project)
    llm = FakeLLMClient(QUESTION)
    world.send(llm, "Lập kế hoạch", chat_id=new_chat(world, other_project))
    assert "thanh toán bằng QR" not in llm.prompts[0]
    assert run(world.repo.list_project_context(OTHER, world.project.project_id)) == []


def test_upload_summary_is_reused_and_can_be_unshared():
    world = DocWorld()
    source = b"Raw marker. Need appointment booking. Contact person@example.com."
    uploads = [("brief.txt", source)]
    summary_llm = FakeLLMClient('{"summary": "Build appointment booking."}')
    command = "Dùng file này cho cả dự án"
    world.send_docs(summary_llm, command, uploads=uploads)
    assert len(summary_llm.prompts) == 1
    assert "person@example.com" not in summary_llm.prompts[0]
    assert world.calls_used == 1

    no_llm = FakeLLMClient()
    world.send_docs(no_llm, command, uploads=uploads)
    assert no_llm.prompts == []
    assert world.calls_used == 1

    for chat_id in (new_chat(world), world.chat_id):
        llm = FakeLLMClient(QUESTION)
        world.send(llm, "Lập kế hoạch", chat_id=chat_id)
        assert "Build appointment booking." in llm.prompts[0]
        assert "Raw marker" not in llm.prompts[0]

    world.send(no_llm, "Ngừng chia sẻ file: brief.txt", chat_id=new_chat(world))
    llm = FakeLLMClient(QUESTION)
    world.send(llm, "Lập kế hoạch", chat_id=new_chat(world))
    assert "Build appointment booking." not in llm.prompts[0]


def test_upload_without_sharing_stays_in_the_original_chat():
    world = DocWorld()
    world.send_docs(FakeLLMClient(QUESTION), uploads=[("brief.txt", b"Private source")])
    llm = FakeLLMClient(QUESTION)
    world.send(llm, "Lập kế hoạch", chat_id=new_chat(world))
    assert "Private source" not in llm.prompts[0]


def test_share_requires_one_upload_and_a_valid_summary():
    world = DocWorld()
    with pytest.raises(InvalidMessageError, match="Attach one uploaded file"):
        world.send(FakeLLMClient(), "Dùng file này cho cả dự án")
    with pytest.raises(AIUnavailableError):
        world.send_docs(
            FakeLLMClient("invalid", "invalid"),
            "Dùng file này cho cả dự án",
            uploads=[("brief.txt", b"App specification")],
        )
    assert world.calls_used == 0
    assert world.messages() == []
    assert world.attachments() == []
