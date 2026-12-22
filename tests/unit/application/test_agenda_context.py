"""Cross-project agenda, exercised through the assistant with its local router."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from metanoia_ai.application.ports.assistant_repository import ScheduleRows
from metanoia_ai.application.ports.quota_repository import Subscription
from metanoia_ai.application.use_cases.assistant_turn import TurnKind
from metanoia_ai.domain.agenda import DeadlineEntry
from metanoia_ai.domain.assistant_text import MAX_WORDS, Emotion, word_count
from metanoia_ai.domain.assistant_tools import ToolName
from metanoia_ai.domain.briefing import FixedEntry, GoogleEntry, SlotEntry, SlotStatus
from metanoia_ai.domain.models import Language, TimeRange
from tests.unit.application.fakes import FakeAssistantUser
from tests.unit.application.test_assistant_turn import (
    NOW,
    USER,
    VN,
    ask,
    at,
    charged,
    pick,
    setup,
)


def due(i, title, when, project="Clinic", group=False):
    return DeadlineEntry(UUID(int=i), title, when, UUID(int=90 + i), project, group)


def test_mobile_three_deadlines_without_slots_and_no_quota_left():
    use_case, repo, quota, llm, backend, _ = setup(local=True, calls_used=30)
    start = datetime(2026, 12, 27, tzinfo=VN)
    end = start + timedelta(days=1)
    moment = (end - timedelta(minutes=1)).astimezone(UTC)
    tasks = tuple(
        DeadlineEntry(UUID(int=i), title, moment, UUID(int=40), "Website phòng khám")
        for i, title in enumerate(("Chọn bác sĩ", "Quản lý lịch hẹn", "Thanh toán QR"))
    )
    repo.users[USER].schedule = ScheduleRows((), (), (), tasks)

    turn = ask(use_case, "Ngày 27 tháng 12 tôi có công việc gì")

    assert turn.tool is ToolName.SCHEDULE_FOR and turn.kind is TurnKind.ANSWER
    assert "Ngày 27/12/2026" in turn.reply and "3 việc đến hạn" in turn.reply
    assert "chưa có lịch theo giờ" in turn.reply and "23:59" in turn.reply
    assert all(task.title in turn.reply for task in tasks)
    assert turn.reply.count("Website phòng khám") == turn.reply.count("23:59") == 1
    assert repo.schedule_reads == [(start, end)] and repo.transactions == 0
    assert not llm.prompts and not backend.calls and charged(quota) == 30
    assert turn.action is None and word_count(turn.reply) <= MAX_WORDS


def test_calendar_context_separates_groups_and_does_not_count_proposals_as_busy():
    use_case, repo, *_ = setup(local=True)
    window = TimeRange(at(0), at(0) + timedelta(days=1))
    # Same id in the personal and group tables. Two sessions for one task.
    personal = due(1, "A", at(17))
    group = due(1, "B", at(18), "Delta", True)
    unapproved = due(2, "Draft", at(19))
    repo.users[USER].schedule = ScheduleRows(
        (
            SlotEntry(UUID(int=1), "A", at(8), at(9), SlotStatus.APPROVED),
            SlotEntry(UUID(int=1), "A", at(10), at(11), SlotStatus.APPROVED),
            SlotEntry(UUID(int=1), "B", at(13), at(14), SlotStatus.APPROVED, True),
            SlotEntry(UUID(int=2), "Preview", at(15), at(16), SlotStatus.PROPOSED),
        ),
        (FixedEntry(UUID(int=3), "Cancelled", at(8), at(10), True),),
        (),
        (group, unapproved, personal, group),
    )
    context = asyncio.run(use_case.agenda.build(USER, window, NOW, VN))
    assert context.deadlines == (personal, group, unapproved)
    assert context.calendar.has_pending_proposal
    assert len(context.calendar.items) == 3
    assert context.split_deadlines() == ({0: personal, 2: group}, (unapproved,))
    reply = ask(use_case, "Hôm nay tôi có công việc gì?").reply
    assert "3 mục trên lịch" in reply and "3 việc đến hạn" in reply
    assert reply.count("17:00") == reply.count("18:00") == 1
    assert "Preview" not in reply and "Draft" in reply


@pytest.mark.parametrize(
    ("question", "lang"),
    [
        ("việc nào đến hạn ngày mai", Language.VI),
        ("Mai tui có deadline nào?", Language.VI),
        ("viec nao den han ngay 31 thang 10", Language.VI),
        ("What is due tomorrow?", Language.EN),
        ("What is due October 31?", Language.EN),
    ],
)
def test_due_queries_use_local_midnight_and_not_risk_predictions(question, lang):
    use_case, repo, _, llm, _, sources = setup(local=True)
    start = at(0) + timedelta(days=1)
    end = start + timedelta(days=1)
    repo.users[USER].schedule = ScheduleRows(
        (),
        (FixedEntry(UUID(int=5), "Meeting", start, end, False),),
        (),
        (
            due(1, "Before", start - timedelta(seconds=1)),
            due(2, "Review", start.astimezone(UTC), "Paw Care"),
            due(3, "Review", end - timedelta(minutes=1), "Delta", True),
            due(4, "Later", end),
        ),
    )
    reply = ask(use_case, question, lang).reply
    assert "Before" not in reply and "Later" not in reply and "Meeting" not in reply
    assert "Paw Care" in reply and "Delta" in reply and reply.count("Review") == 2
    assert "00:00" in reply and "23:59" in reply
    assert repo.schedule_reads == [(start, end)]
    assert not llm.prompts and not sources.called


def test_only_scheduled_work_can_still_have_no_due_tasks():
    use_case, *_ = setup(local=True)
    turn = ask(use_case, "Hôm nay có việc nào đến hạn không?")
    assert turn.reply == "Hôm nay bạn không có việc nào đến hạn."


def test_daily_briefing_and_at_risk_tool_remain_distinct():
    use_case, repo, _, _, _, sources = setup(local=True)
    assert ask(use_case, "Hôm nay tôi nên làm gì?").tool is ToolName.TODAY_BRIEFING
    assert ask(use_case, "Deadline nào đang gấp?").tool is ToolName.AT_RISK_DEADLINES
    assert sources.called == ["briefing", "briefing"]
    assert repo.schedule_reads == []


def test_all_day_events_and_deadlines_are_visible_for_relative_periods():
    use_case, repo, *_ = setup(local=True)
    end = at(0) + timedelta(days=1)
    repo.users[USER].schedule = ScheduleRows(
        (),
        (),
        (
            GoogleEntry("Holiday", at(0), end, True, False, False),
            GoogleEntry("Cancelled", at(0), end, True, True, False),
            GoogleEntry("Synced", at(0), end, True, False, True),
        ),
        (due(1, "Report", at(12)), due(2, "Late", at(18))),
    )
    reply = ask(use_case, "Chiều nay tôi có lịch gì?").reply
    assert "cả ngày Holiday" in reply and "Report" in reply
    assert all(t not in reply for t in ("Cancelled", "Synced", "Late"))
    assert repo.schedule_reads == [(at(12), at(18))]


@pytest.mark.parametrize("lang", [Language.EN, Language.VI])
def test_week_truncates_long_titles_and_keeps_counts_and_both_kinds(lang):
    use_case, repo, *_ = setup(local=True)
    titles = "one two three four five six seven eight nine"
    repo.users[USER].schedule = ScheduleRows(
        (),
        tuple(
            FixedEntry(UUID(int=i), f"Meet{i} {titles}", at(12), at(13), False)
            for i in range(5)
        ),
        (),
        tuple(due(i, f"Finish{i} {titles}", at(17), titles, True) for i in range(8)),
    )
    reply = ask(use_case, "Tasks this week?", lang).reply
    assert "Meet0" in reply and "Finish0" in reply and "30/10" in reply
    assert "5 " in reply and "8 " in reply and word_count(reply) <= MAX_WORDS


def test_action_with_a_date_is_not_intercepted_by_the_read_route():
    use_case, repo, _, llm, *_ = setup(pick("unsupported"), local=True)
    answer = ask(use_case, "Push back this task to tomorrow")
    assert answer.tool is not ToolName.SCHEDULE_FOR
    assert llm.prompts and repo.schedule_reads == []


def test_unavailable_source_does_not_claim_the_day_is_empty(monkeypatch):
    use_case, repo, *_ = setup(local=True)

    async def broken(*args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(repo, "schedule", broken)
    turn = ask(use_case, "Hôm nay tôi có công việc gì?")
    assert turn.emotion is Emotion.SAD and "thử lại" in turn.reply
    assert "chưa có lịch" not in turn.reply and turn.action is None


def test_different_users_and_repeated_turns_rebuild_their_own_context():
    use_case, repo, quota, *_ = setup(local=True)
    second = UUID(int=999)
    repo.add_user(second, FakeAssistantUser(time_zone=VN))
    quota.add_subscription(
        second,
        Subscription(UUID(int=998), 149000, 30, 0, "Premium"),
        NOW - timedelta(days=1),
    )
    question = "What is due today?"
    repo.users[USER].schedule = ScheduleRows((), (), (), (due(8, "Private", at(15)),))
    assert "Private" in ask(use_case, question, Language.EN).reply
    assert "Private" not in ask(use_case, question, Language.EN, user=second).reply
    repo.users[USER].schedule = ScheduleRows((), (), (), ())
    assert "Private" not in ask(use_case, question, Language.EN).reply


def test_briefing_with_no_personal_recommendations_does_not_miss_a_group_deadline():
    use_case, repo, _, llm, _, sources = setup(local=True)
    sources.briefing_value = replace(
        sources.briefing_value, schedule=(), top_tasks=(), at_risk=()
    )
    task = due(5, "Review", at(14), "Delta", True)
    repo.users[USER].schedule = ScheduleRows((), (), (), (task,))
    turn = ask(use_case, "Hôm nay tôi nên làm gì?")
    assert turn.tool is ToolName.TODAY_BRIEFING
    assert (
        "Review" in turn.reply and "nhóm Delta" in turn.reply and "14:00" in turn.reply
    )
    assert turn.action is None and not llm.prompts


def test_pending_slots_are_not_announced_as_approved():
    use_case, repo, *_ = setup(local=True)
    slot = SlotEntry(UUID(int=12), "Unapproved", at(11), at(12), SlotStatus.PROPOSED)
    repo.users[USER].schedule = ScheduleRows((slot,), (), ())
    reply = ask(use_case, "Lịch hôm nay có gì?").reply
    assert "chờ duyệt" in reply and "Unapproved" not in reply


@pytest.mark.parametrize("lang", [Language.VI, Language.EN])
def test_shared_weekly_deadline_respects_voice_limit(lang):
    use_case, repo, *_ = setup(local=True)
    name = "one two three four five six seven"
    deadlines = tuple(
        DeadlineEntry(UUID(int=i), name, at(17), UUID(int=4), name) for i in range(12)
    )
    repo.users[USER].schedule = ScheduleRows((), (), (), deadlines)
    turn = ask(use_case, "Tasks this week?", lang)
    assert turn.emotion is Emotion.HAPPY
    assert turn.reply.count("17:00") == 1 and "30/10" in turn.reply
    assert word_count(turn.reply) <= MAX_WORDS


@pytest.mark.parametrize(
    ("question", "start_hour", "end_hour"),
    [
        ("Sáng 31/10 tôi có công việc gì?", 6, 12),
        ("Sáng mai tôi có lịch gì?", 6, 12),
        ("Chiều ngày 31 tháng 10 tôi có việc gì?", 12, 18),
        ("What is due tomorrow afternoon?", 12, 18),
        ("Tối mai tôi có lịch gì?", 18, 24),
        ("ngay 31 thang 10 toi co cong viec gi", 0, 24),
    ],
)
def test_an_explicit_part_of_tomorrow_limits_the_actual_read(
    question, start_hour, end_hour
):
    use_case, repo, _, llm, *_ = setup(local=True)
    midnight = at(0) + timedelta(days=1)
    due_at_night = due(7, "Report", midnight + timedelta(hours=23, minutes=59))
    repo.users[USER].schedule = ScheduleRows((), (), (), (due_at_night,))
    turn = ask(use_case, question)
    assert turn.kind is TurnKind.ANSWER and not llm.prompts
    assert repo.schedule_reads == [
        (midnight + timedelta(hours=start_hour), midnight + timedelta(hours=end_hour))
    ]
    assert ("23:59" in turn.reply) == (end_hour == 24)


@pytest.mark.parametrize(
    "question",
    [
        "Hôm nay và ngày mai có lịch gì?",
        "What is due today or tomorrow?",
        "Lịch sáng và chiều ngày 31/10",
    ],
)
def test_ambiguous_time_ranges_clarify_before_reading(question):
    use_case, repo, _, llm, *_ = setup(local=True)
    turn = ask(use_case, question)
    assert turn.kind is TurnKind.CLARIFY and not repo.schedule_reads and not llm.prompts
