"""The workspace reads each caller's current commitments, without running commands."""

import asyncio
from dataclasses import replace
from datetime import time, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from metanoia_ai.application.ports.briefing_repository import DomainK
from metanoia_ai.application.ports.workload_repository import GroupCommitment
from metanoia_ai.application.use_cases.analyze_workload import AnalyzeWorkload
from metanoia_ai.application.use_cases.assistant_turn import (
    HistoryLine,
    TurnKind,
    TurnRequest,
)
from metanoia_ai.application.use_cases.propose_schedule import PlanFeatureError
from metanoia_ai.domain.briefing import FixedEntry, GoogleEntry, SlotEntry, SlotStatus
from metanoia_ai.domain.free_time import DailyBreak
from metanoia_ai.domain.models import (
    ActualTimeSource,
    FocusSessionRecord,
    Language,
    TimeRange,
    WorkingHours,
)
from metanoia_ai.domain.workload_query import WorkloadQuery, workload_query
from tests.unit.application.test_assistant_turn import (
    AUTH,
    NOW,
    USER,
    VN,
    at,
    charged,
    setup,
)
from tests.unit.application.test_get_daily_briefing import DOMAIN, data, task


class Snapshot:
    def __init__(self, *tasks, groups=(), **changes):
        self.reads = []
        self.value = (
            data(
                hours=WorkingHours(VN, time(8), time(17), False, 5),
                tasks=tasks,
                **changes,
            ),
            groups,
        )

    async def workload(self, user_id, window):
        self.reads.append((user_id, window))
        return self.value


def analyzer(repo):
    return AnalyzeWorkload(repo, Decimal("1.3"), 5, (DailyBreak(time(12), time(13)),))


def run(repo, text="Tuần này có quá tải không?", previous=None):
    query = workload_query(text, NOW, previous or "")
    assert isinstance(query, WorkloadQuery)
    return asyncio.run(analyzer(repo).execute(USER, query, NOW))


def test_estimates_do_not_double_count_approved_time_or_proposals():
    work = task(deadline=at(16), minutes=120)
    slots = (
        SlotEntry(work.task_id, "Booked", at(9), at(10), SlotStatus.APPROVED),
        SlotEntry(work.task_id, "Draft", at(10), at(11), SlotStatus.PROPOSED),
    )
    meeting = FixedEntry(uuid4(), "Standup", at(10), at(11), False)
    event = GoogleEntry("Call", at(10, 30), at(11, 30), False, False, False)
    repo = Snapshot(work, slots=slots, fixed_tasks=(meeting,), events=(event,))
    report = run(repo)
    assert (
        report.free_minutes == 270
    )  # Fri 9–17 minus lunch, one booking and 90 minutes busy
    assert report.committed_minutes == 96  # 120 × 1.3 less 60 booked
    assert report.balance_minutes == 174
    assert repo.reads == [(USER, TimeRange(NOW, at(0) + timedelta(days=3)))]


def test_risk_is_cumulative_before_each_due_time_even_if_the_week_fits():
    work = task(deadline=at(10), minutes=40)
    other = replace(task(deadline=at(10, 30), minutes=60), project_name="Other")
    r = run(
        Snapshot(
            other, work, task(deadline=None), task(deadline=at(0) + timedelta(days=3))
        )
    )
    assert r.balance_minutes > 0 and r.risk_count == 1
    assert [p.project for p in r.priorities] == ["Website Acme", "Other"]
    assert r.unknown_count == 1 and r.priorities[-1].at_risk


def test_what_if_hours_follow_up_and_learned_factor():
    repo = Snapshot(k_by_domain={DOMAIN: DomainK(Decimal("1.25"), 6, "Coding")})
    q = "Nếu nhận thêm dự án lập trình tuần sau thì có kịp không?"
    assert workload_query(q, NOW) == "hours"
    r = run(repo, "20 giờ", q)
    assert r.samples == 6 and r.extra_minutes == 1200 and r.adjusted_minutes == 1500
    assert r.free_minutes == 2400 and r.balance_minutes == 900
    assert run(repo, "Nếu nhận thêm 20 giờ?").adjusted_minutes == 1560
    assert run(repo, "What if I take on 1.5 hours of coding?").adjusted_minutes == 113
    assert (
        run(repo, "Còn tuần sau?", "Tôi có quá tải tuần này không?").free_minutes
        == 2400
    )


def test_absence_releases_booked_credit_and_lists_conflicts_without_changes():
    work = task(deadline=at(16), minutes=60)
    booking = SlotEntry(work.task_id, "Code", at(9), at(10), SlotStatus.APPROVED)
    repo = Snapshot(
        work,
        slots=(booking,),
        fixed_tasks=(FixedEntry(uuid4(), "Cancelled", at(9), at(10), True),),
    )
    before = run(repo)
    r = run(repo, "Nếu nghỉ sáng nay thì việc gì bị ảnh hưởng?")
    assert r.affected == ("Code",) and r.free_minutes == 240
    assert before.committed_minutes == 18 and r.committed_minutes == 78
    assert run(repo) == before


def test_next_wednesday_uses_local_monday_and_the_next_week():
    r = run(Snapshot(), "Nếu nghỉ sáng thứ Tư tuần sau thì việc nào bị ảnh hưởng?")
    assert r.absence.start == at(6) + timedelta(days=5)
    assert r.free_minutes == 2160


def test_group_slot_and_personal_remaining_are_counted_once():
    session = FocusSessionRecord(
        at(7), at(8), ActualTimeSource.TIMER, remaining_minutes=25
    )
    work = task(deadline=at(17), sessions=(session,))
    group = GroupCommitment(uuid4(), "Review", "Team", at(15), 90, None)
    slot = SlotEntry(group.task_id, "Review", at(13), at(14), SlotStatus.APPROVED, True)
    r = run(
        Snapshot(
            work,
            groups=(group,),
            slots=(slot,),
            group_busy=(TimeRange(at(13), at(14)),),
        )
    )
    assert r.free_minutes == 360 and r.committed_minutes == 55
    assert r.priorities[0].group and r.priorities[0].minutes == 30


@pytest.mark.parametrize(
    "text",
    [
        "Nếu nghỉ sáng thứ Tư tuần này?",
        "Nếu nghỉ 31/02?",
        "Nếu nghỉ sáng?",
        "Nếu nhận thêm 0 giờ?",
        "Nếu nhận thêm 10-12 giờ?",
    ],
)
def test_ambiguous_requests_ask_before_loading(text):
    assert workload_query(text, NOW) in ("hours", "date")


def test_local_turn_uses_no_quota_and_reloads_workload():
    uc, _, quota, llm, _, _ = setup(local=True, calls_used=30)
    repo = Snapshot()
    uc.workload = analyzer(repo)
    q = TurnRequest(
        USER, "Nếu nhận thêm việc tuần sau?", Language.VI, (), AUTH, workspace=True
    )
    first = asyncio.run(uc.execute(q))
    assert first.kind == TurnKind.CLARIFY and not repo.reads
    second = asyncio.run(
        uc.execute(
            replace(
                q,
                text="20 giờ",
                history=(
                    HistoryLine("user", q.text),
                    HistoryLine("assistant", first.reply),
                ),
            )
        )
    )
    assert second.workload.adjusted_minutes == 1560
    assert second.action is None and not llm.prompts and charged(quota) == 30
    repo.value = None
    failed = asyncio.run(uc.execute(replace(q, text="Tôi nên ưu tiên dự án nào?")))
    assert (
        failed.workload is None
        and failed.emotion.value == "sad"
        and len(repo.reads) == 2
    )


def test_workspace_does_not_offer_to_apply_commands():
    uc, *_ = setup(local=True)
    q = TurnRequest(
        USER,
        "Thêm cuộc hẹn gặp khách hàng ngày mai từ 7 giờ sáng đến 9 giờ sáng",
        Language.VI,
        (),
        AUTH,
        workspace=True,
    )
    t = asyncio.run(uc.execute(q))
    assert t.kind == TurnKind.UNSUPPORTED and not t.action


def test_plan_check_precedes_any_workspace_read():
    uc, *_ = setup(local=True)
    repo = Snapshot()
    uc.workload = analyzer(repo)
    uc.settings = replace(uc.settings, plans=frozenset())
    with pytest.raises(PlanFeatureError):
        asyncio.run(
            uc.execute(
                TurnRequest(
                    USER,
                    "Tuần này quá tải không?",
                    Language.VI,
                    (),
                    AUTH,
                    workspace=True,
                )
            )
        )
    assert not repo.reads


def test_why_rebuilds_the_amount_and_explains_the_earliest_deadline():
    uc, *_ = setup(local=True, calls_used=30)
    uc.workload = analyzer(Snapshot(task(deadline=at(10))))
    history = (
        HistoryLine("user", "Nếu nhận thêm dự án?"),
        HistoryLine("assistant", "Bao nhiêu giờ?"),
        HistoryLine("user", "2 giờ"),
    )
    t = asyncio.run(
        uc.execute(
            TurnRequest(USER, "Tại sao?", Language.VI, history, AUTH, workspace=True)
        )
    )
    assert "10:00" in t.reply and t.workload.adjusted_minutes == 156
    assert t.workload.priorities[0].available_before_deadline == 60


def test_day_off_can_be_clarified_and_conflicting_windows_are_rejected():
    assert run(
        Snapshot(), "Sáng thứ Tư tuần sau", "Nếu nghỉ thì sao?"
    ).absence.start == at(6) + timedelta(days=5)
    assert workload_query("Ngày mai tuần sau có quá tải không?", NOW) == "date"


def test_iso_deadline_work_estimate_and_out_of_window_appointments():
    assert (
        run(Snapshot(), "Nếu nhận thêm 20 giờ trước 2026-11-02?").extra_minutes == 1200
    )
    assert workload_query("Nếu nhận thêm 20 giờ trước 2026-11-31?", NOW) == "date"


@pytest.mark.parametrize(
    ("text", "start", "end"),
    [
        ("Tôi bận sáng mai", 6, 12),
        ("Tui bận chiều mai", 12, 18),
        ("Tôi bận tối mai", 18, 24),
        ("Tôi bận cả ngày mai", 0, 24),
    ],
)
def test_absence_is_scoped_to_the_spoken_period(text, start, end):
    day = at(0) + timedelta(days=1)
    assert run(Snapshot(), text).absence == TimeRange(
        day + timedelta(hours=start), day + timedelta(hours=end)
    )


def test_date_followup_keeps_the_requested_period_unless_explicitly_replaced():
    assert workload_query("Tôi bận sáng", NOW) == "date"
    day = at(0) + timedelta(days=5)
    assert run(Snapshot(), "Thứ Tư tuần sau", "Tôi bận sáng").absence == TimeRange(
        day + timedelta(hours=6), day + timedelta(hours=12)
    )
    assert run(
        Snapshot(), "Chiều thứ Tư tuần sau", "Tôi bận sáng"
    ).absence == TimeRange(day + timedelta(hours=12), day + timedelta(hours=18))
    assert workload_query("Tôi bận sáng và chiều mai", NOW) == "date"
    assert workload_query("Tôi bận thứ Hai và thứ Tư tuần sau", NOW) == "date"


@pytest.mark.parametrize(
    ("text", "start", "end"),
    [
        ("Tôi bận sáng mai từ 8 đến 10", (8, 0), (10, 0)),
        ("Tôi bận sáng mai từ 8.30 đến 9.30", (8, 30), (9, 30)),
        ("Tôi bận từ 8h30 đến 9h30 sáng mai", (8, 30), (9, 30)),
        ("Tôi bận sáng mai 8h30 đến 9h30", (8, 30), (9, 30)),
        ("Tôi bận từ 08:30 đến 10:00 sáng mai", (8, 30), (10, 0)),
        ("Tôi bận chiều mai từ 1 giờ đến 3 giờ", (13, 0), (15, 0)),
        ("Tôi bận sáng mai từ 10 đến 12", (10, 0), (12, 0)),
        ("Nếu nghỉ ngày mai từ 13:15 đến 14:30 thì sao?", (13, 15), (14, 30)),
    ],
)
def test_partial_absence_does_not_block_a_whole_period(text, start, end):
    report = run(Snapshot(), text)
    tomorrow = timedelta(days=1)
    assert report.absence == TimeRange(at(*start) + tomorrow, at(*end) + tomorrow)


@pytest.mark.parametrize(
    "text",
    [
        "Tôi bận sáng mai và sáng thứ Tư tuần sau",
        "Nếu nghỉ sáng thứ Tư 31/02 thì sao?",
        "Tôi bận ngày mai từ 1:00 đến 3:00 PM",
        "Tôi bận sáng mai từ 10 đến 8",
        "Tôi bận sáng mai 08:70 đến 09:30",
        "Tôi bận sáng mai lúc 8h30",
        "Tôi bận sáng mai từ 8 đến 9 và 10 đến 11",
        "Tôi bận sáng mai 13:00 đến 15:00",
        "Tôi bận sáng mai và hôm nay",
        "Tôi bận sáng mai từ 8 đến 9 giờ 30 phút",
    ],
)
def test_ambiguous_absence_does_not_generate_a_move(text):
    assert workload_query(text, NOW) == "date"


def test_partial_absence_affects_only_intersecting_bookings_and_restores_capacity():
    booked = tuple(
        SlotEntry(uuid4(), title, at(start), at(end), SlotStatus.APPROVED)
        for title, start, end in [
            ("First", 9, 10),
            ("Middle", 10, 11),
            ("Last", 11, 12),
        ]
    )
    repo = Snapshot(slots=booked)
    report = run(repo, "Tôi bận sáng nay từ 10 đến 11")
    assert report.affected == ("Middle",)
    assert report.absence == TimeRange(at(10), at(11))
    assert run(repo).affected == ()


def test_chat_previews_only_the_requested_interval_and_clarifies_before_review():
    from unittest.mock import AsyncMock

    from metanoia_ai.domain.schedule_review import ScheduleReview

    uc, *_ = setup(local=True)
    uc.workload = analyzer(Snapshot())
    absence = TimeRange(at(10), at(11))
    uc.review = AsyncMock()
    uc.review.execute.return_value = ScheduleReview((), (), at(17), absence)
    request = TurnRequest(
        USER, "Tôi bận sáng nay từ 10 đến 11", Language.VI, (), AUTH, workspace=True
    )
    unclear = asyncio.run(uc.execute(replace(request, text="Tôi bận sáng nay từ 11 đến 10")))
    assert unclear.kind == TurnKind.CLARIFY
    uc.review.execute.assert_not_awaited()
    answer = asyncio.run(uc.execute(request))
    uc.review.execute.assert_awaited_once_with(USER, absence, feedback=())
    assert answer.review.absence == answer.workload.absence == absence
    assert answer.action is None
