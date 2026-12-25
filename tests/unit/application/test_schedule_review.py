"""Calendar changes stay pending until the web client confirms them."""

import asyncio
from uuid import UUID

import pytest

from metanoia_ai.application.ports.reshuffle_repository import FixedTask, GoogleEvent
from metanoia_ai.application.use_cases.review_schedule import (
    ReviewSchedule,
    asks_for_review,
)
from metanoia_ai.domain.models import TimeRange
from metanoia_ai.domain.overrun_plan import SlotState
from metanoia_ai.domain.reshuffle import overlaps
from metanoia_ai.domain.schedule_review import PeriodFeedback
from metanoia_ai.domain.work_profile import WorkPeriod
from tests.unit.application.test_reshuffle_use_cases import (
    NOW,
    USER,
    at,
    data,
    row,
    use,
)


def preview(calendar, absence=None):
    reviewer, repo = use(ReviewSchedule, calendar)
    review = asyncio.run(reviewer.execute(USER, absence))
    assert len(repo.calls) == 1 and repo.calls[0][0] == USER and repo.data == calendar
    return review


def test_time_off_is_scoped_and_preserves_existing_work():
    absence = TimeRange(at(0, days=1), at(12, days=1))
    slots = [
        row(1, at(8, days=1), at(9, days=1)),
        row(2, at(10, days=1), at(11, days=1), deadline=at(15, days=1)),
        row(3, at(15, days=1), at(16, days=1)),
        row(4, at(7), at(8), SlotState.MISSED),
    ]
    result = preview(data(slots), absence)
    assert [m.item.slot_id for m in result.changes] == [UUID(int=2), UUID(int=1)]
    first, second = result.changes
    assert first.proposed == TimeRange(at(13, days=1), at(14, days=1))
    assert second.proposed.start == at(16, 15, days=1)
    assert all(
        m.item.reason == "absence" and m.proposed.minutes == 60 for m in result.changes
    )
    assert not overlaps(first.proposed, second.proposed)


def test_no_move_for_protected_work_and_no_overwrite():
    slots = [
        row(1, at(9), at(10), is_group=True),
        row(2, at(10), at(11), started=True),
        row(3, at(11), at(12), review_locked=True),
        row(4, at(10), at(11), SlotState.PROPOSED),
        row(5, at(10), at(11), SlotState.CANCELLED),
    ]
    fixed = FixedTask(UUID(int=55), "Client", at(9), at(11), False, True)
    event = GoogleEvent("Google", at(10), at(11), False, False, False)
    result = preview(data(slots, [fixed], [event]), TimeRange(at(9), at(12)))
    assert not result.changes
    assert set(result.protected) == {"Việc 1", "Việc 2", "Việc 3", "Client", "Google"}


def test_new_calendar_event_triggers_replan_and_recheck():
    event = GoogleEvent("Customer", at(10), at(11), False, False, False)
    slots = [row(1, at(10), at(11), subtask_id=UUID(int=222))]
    reviewer, repo = use(ReviewSchedule, data(slots))
    assert not asyncio.run(reviewer.execute(USER)).changes
    repo.data = data(slots, events=[event])
    (change,) = asyncio.run(reviewer.execute(USER)).changes
    assert change.item.conflict == "Customer" and change.item.reason == "conflict"
    assert change.item.subtask_id == UUID(int=222)
    assert change.proposed.start == at(13)
    repo.data = data(
        slots, events=[event, GoogleEvent("Busy", at(13), at(14), False, False, False)]
    )
    (again,) = asyncio.run(reviewer.execute(USER)).changes
    assert again.proposed.start == at(14, 15)


def test_deadline_no_fit_never_drops_the_original():
    work = row(1, at(10), at(11), deadline=at(12))
    result = preview(data([work]), TimeRange(at(9), at(12)))
    (change,) = result.changes
    assert change.proposed is None and change.item.current.start == work.start


def test_missed_work_ignores_started_finished_and_out_of_range():
    slots = [
        row(1, at(7), at(8), SlotState.MISSED),
        row(2, at(7), at(8), started=True),
        row(3, at(7), at(8), task_finished=True),
        row(4, at(7, days=-3), at(8, days=-3)),
        row(5, at(7), at(8), review_locked=True),
        row(6, at(7), at(8), SlotState.MISSED, is_group=True),
    ]
    (change,) = preview(data(slots)).changes
    assert change.item.reason == "missed" and change.proposed.start > NOW
    assert change.proposed.minutes == 60


def test_future_absence_beyond_short_default_horizon_and_weekend():
    work = row(1, at(10, days=10), at(11, days=10), deadline=at(17, days=14))
    review = preview(data([work]), TimeRange(at(9, days=10), at(18, days=10)))
    (change,) = review.changes
    assert change.proposed.start == at(8, days=13)
    assert change.proposed.end <= review.window_end


def test_overlapping_personal_slots_move_only_one():
    (change,) = preview(
        data([row(1, at(10), at(11)), row(2, at(10, 30), at(11, 30))])
    ).changes
    assert change.item.title == "Việc 2" and change.item.conflict == "Việc 1"


@pytest.mark.parametrize(
    "text",
    [
        "Rà soát lịch và đề xuất đổi giờ",
        "Rà soát lịch",
        "Review my schedule",
        "Xếp lại lịch cho tôi",
    ],
)
def test_local_read_intent(text):
    assert asks_for_review(text)
    assert not asks_for_review("Xếp lại lịch họp với sếp ngày mai")


def with_feedback(slots, *votes, absence=None):
    reviewer, _ = use(ReviewSchedule, data(slots))
    feedback = tuple(
        PeriodFeedback(WorkPeriod(period), accepted) for period, accepted in votes
    )
    return asyncio.run(reviewer.execute(USER, absence, feedback)).changes


def test_feedback_changes_only_the_proposal_with_a_same_day_alternative():
    slots = [row(1, at(7), at(8))]
    yes = ("afternoon", True)
    no = ("morning", False)
    (baseline,) = with_feedback(slots)
    assert baseline.proposed.start == at(9, 5)
    for votes in [
        (yes,),
        (no,),
        (yes, yes, ("afternoon", False)),
        (yes, yes, ("morning", True), ("morning", True)),
    ]:
        assert with_feedback(slots, *votes) == (baseline,)
    for votes in [(yes, yes), (no, no)]:
        (learned,) = with_feedback(slots, *votes)
        assert learned.without_feedback == baseline.proposed
        assert learned.proposed == TimeRange(at(13), at(14))
        assert learned.item == baseline.item
        assert baseline.evidence.original_score is None
        assert baseline.evidence.selected_score is None
        assert (learned.evidence.original_score, learned.evidence.selected_score) == (
            (0, 2) if votes == (yes, yes) else (-2, 0)
        )


def test_feedback_never_overrides_deadlines_or_reserves_another_day():
    slots = [row(1, at(7), at(8), deadline=at(12))]
    assert with_feedback(slots, *(("afternoon", True),) * 3) == with_feedback(slots)
    assert with_feedback(slots, *(("night", True),) * 3) == with_feedback(slots)


def test_personalization_keeps_all_other_work_and_buffers():
    slots = [row(1, at(6), at(7)), row(2, at(7), at(8)), row(3, at(13), at(14))]
    first, second = with_feedback(slots, *(("afternoon", True),) * 2)
    assert first.proposed.start == at(14, 15)
    assert second.proposed.start == at(15, 30)
    assert first.without_feedback.start == at(9, 5)
    assert second.without_feedback.start == at(10, 20)


def test_absence_keeps_scope_when_learning():
    slots = [row(1, at(9), at(10)), row(2, at(14), at(15))]
    (move,) = with_feedback(
        slots, *(("morning", False),) * 2, absence=TimeRange(at(9), at(10))
    )
    assert move.without_feedback.start == at(10, 15)
    assert move.proposed.start == at(15, 15)


def test_explains_short_gap_and_earliest_fit_after_conflict():
    event = GoogleEvent("Customer", at(10), at(11), False, False, False)
    work = row(1, at(10), at(11), deadline=at(15))
    (move,) = preview(data([work], events=[event])).changes
    proof = move.evidence
    assert proof.search_after == at(11)
    assert proof.buffer_minutes == 15
    assert proof.longest_short_gap == TimeRange(at(11, 15), at(12))
    assert proof.selected_gap == TimeRange(at(13), at(15))
    assert move.proposed == TimeRange(at(13), at(14))


def test_short_gap_is_clipped_to_deadline_and_never_fabricated():
    for deadline, expected in [
        (at(11, 40), TimeRange(at(11, 15), at(11, 40))),
        (at(11), None),
    ]:
        work = row(1, at(10), at(11), deadline=deadline)
        (move,) = preview(data([work]), TimeRange(at(10), at(11))).changes
        assert move.proposed is None and move.evidence.selected_gap is None
        assert move.evidence.longest_short_gap == expected


def test_evidence_tracks_the_actual_personalized_slot():
    (move,) = with_feedback([row(1, at(7), at(8))], *(("afternoon", True),) * 2)
    assert move.without_feedback.start == at(9, 5)
    assert move.evidence.selected_gap.start == move.proposed.start == at(13)
    assert move.evidence.longest_short_gap is None


def test_partial_absence_preserves_touching_slots_and_does_not_split_a_task():
    absence = TimeRange(at(9, 30, days=1), at(10, 30, days=1))
    slots = [
        row(1, at(8, days=1), at(9, 30, days=1)),
        row(2, at(9, 30, days=1), at(10, 30, days=1)),
        row(3, at(10, 30, days=1), at(11, 30, days=1)),
    ]
    (change,) = preview(data(slots), absence).changes
    assert change.item.slot_id == slots[1].slot_id
    assert change.proposed == TimeRange(at(13, days=1), at(14, days=1))


def test_no_capacity_even_with_positive_feedback_keeps_original_time():
    slots = [
        row(1, at(7), at(8), deadline=at(17)),
        row(2, at(9), at(17), is_group=True),
    ]
    (change,) = with_feedback(slots, *(("afternoon", True),) * 2)
    assert change.proposed is None and change.without_feedback is None
    assert change.item.current == TimeRange(at(7), at(8))
