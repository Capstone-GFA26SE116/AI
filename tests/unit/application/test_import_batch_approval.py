from asyncio import run
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from metanoia_ai.application.use_cases.import_batch import BatchError, Edit
from tests.import_batch_fixtures import (
    DOMAIN,
    NOW,
    USER,
    ContextReader,
    abc,
    parsed,
    system,
)
from tests.unit.application.test_import_batch_confirm import service
from tests.unit.application.test_import_excel_plan import PlanRepo


def signed(svc, files=None, *, fill=False, edits=None):
    preview = run(svc.preview(USER, files or [parsed()]))
    return run(svc.resolve(USER, preview, edits or [], fill_missing=fill))


def approve(svc, review, *, allow_unscheduled=False, request_id=None):
    return run(
        svc.confirm(
            USER,
            review,
            request_id or uuid4(),
            allow_unscheduled=allow_unscheduled,
            schedule=True,
        )
    )


def test_approve_all_creates_correct_ids_slots_and_guarded_atomic_result():
    repo = PlanRepo(limit=10)
    reader = ContextReader()
    reader.data = replace(reader.data, busy=[system()])
    svc = service(repo, reader)
    review = signed(svc, abc())
    assert not repo.projects and not repo.slots and repo.guard_calls == 0
    result = approve(svc, review)
    expected = {
        (s.start, s.end, s.task_ref)
        for c in review.draft.changes
        for s in c.proposed_slots
    }
    task_refs = {item["task_id"]: item["task_ref"] for item in result.tasks}
    actual = {
        (slot["start"], slot["end"], task_refs[str(slot["task_id"])])
        for slot in repo.slots
    }
    assert actual == expected
    assert (len(repo.projects), len(repo.tasks), result.approved_slot_count) == (
        3,
        4,
        len(repo.slots),
    )
    assert all(s["status"] == "Approved" for s in repo.slots)
    assert all(s["k_bias_used"] is None for s in repo.slots)
    assert len(repo.approved_tasks) == 4 and not result.unscheduled_task_refs
    assert repo.guard_calls == 1 and not repo.approval_guard
    assert result.result_status == "imported_with_schedule"


def test_approval_keeps_reviewed_edits_and_task_estimate():
    repo = PlanRepo()
    svc = service(repo)
    file = parsed()
    review = signed(
        svc,
        [file],
        fill=True,
        edits=[
            Edit(file.rows[0].ref, "name", "Edited project"),
            Edit(file.rows[1].ref, "name", "Edited task"),
        ],
    )
    approve(svc, review)
    assert next(iter(repo.projects.values())).name == "Edited project"
    assert repo.tasks[0][1].title == "Edited task"
    assert repo.tasks[0][1].estimated_minutes == 120


def test_single_fixed_is_persisted_as_fixed_without_k_scaling():
    repo = PlanRepo()
    reader = ContextReader()
    reader.data = replace(
        reader.data, is_free=False, k_by_domain={DOMAIN: Decimal("1.5")}
    )
    svc = service(repo, reader)
    review = signed(
        svc, [parsed(slots=[("T01", "2026-12-14", "08:00", "10:00", "Fixed")])]
    )
    result = approve(svc, review)
    assert result.approved_slot_count == 1
    fixed = next(iter(repo.approved_tasks.values()))
    assert fixed == (repo.slots[0]["start"], repo.slots[0]["end"])
    assert repo.slots[0]["k_bias_used"] is None


def test_paid_flexible_stores_real_k_and_estimate_remains_original():
    repo = PlanRepo()
    reader = ContextReader()
    reader.data = replace(
        reader.data, is_free=False, k_by_domain={DOMAIN: Decimal("1.5")}
    )
    svc = service(repo, reader)
    approve(svc, signed(svc, fill=True))
    assert (
        sum(int((s["end"] - s["start"]).total_seconds() / 60) for s in repo.slots)
        == 180
    )
    assert all(s["k_bias_used"] == Decimal("1.5") for s in repo.slots)
    assert repo.tasks[0][1].estimated_minutes == 120


def test_second_slot_failure_rolls_back_projects_tasks_and_first_slot():
    repo = PlanRepo(limit=10)
    svc = service(repo)
    review = signed(svc, abc())
    original = repo.add_approved_slot
    calls = []

    async def fail_second(*args):
        calls.append(args)
        if len(calls) == 2:
            raise RuntimeError("second slot failed")
        await original(*args)

    repo.add_approved_slot = fail_second
    with pytest.raises(RuntimeError):
        approve(svc, review)
    assert not repo.projects and not repo.milestones and not repo.tasks
    assert not repo.slots and not repo.approved_tasks


def test_time_advance_rejects_exact_review_without_saving_new_times():
    repo = PlanRepo()
    current = [NOW]
    svc = service(repo, clock=lambda: current[0])
    review = signed(svc, fill=True)
    current[0] += timedelta(minutes=1)
    with pytest.raises(BatchError, match="STALE_CONTEXT") as error:
        approve(svc, review)
    assert error.value.status == 409 and not repo.projects and not repo.slots


def test_context_is_reloaded_after_guard_acquisition():
    reader = ContextReader()

    class CompetingRepo(PlanRepo):
        @asynccontextmanager
        async def approved_transaction(self):
            async with super().approved_transaction():
                reader.data = replace(reader.data, busy=[system()])
                yield

    repo = CompetingRepo()
    svc = service(repo, reader)
    with pytest.raises(BatchError, match="STALE_CONTEXT"):
        approve(svc, signed(svc, fill=True))
    assert not repo.projects


def test_explicit_unscheduled_tasks_may_mix_with_approved_slots():
    file = parsed(
        tasks=[
            ("A", "M", "Scheduled", "Coding", 2, ""),
            ("B", "M", "Unscheduled", "Coding", 2, ""),
        ]
    )
    repo = PlanRepo()
    svc = service(repo)
    review = signed(
        svc, [file], fill=True, edits=[Edit(file.rows[2].ref, "unscheduled", True)]
    )
    with pytest.raises(BatchError, match="INVALID_ACCEPTED_SCHEDULE"):
        approve(svc, review)
    assert not repo.projects
    result = approve(svc, review, allow_unscheduled=True)
    assert result.approved_slot_count == 1
    assert result.unscheduled_task_refs == [file.rows[2].ref]
    assert len(repo.approved_tasks) == 1 and len(repo.tasks) == 2


def test_partial_and_unresolved_fixed_cannot_be_approved_implicitly():
    for file in [
        parsed(slots=[("T01", "2026-12-14", "08:00", "09:00", "Flexible")]),
        parsed(slots=[("T01", "2026-12-13", "08:00", "10:00", "Fixed")]),
    ]:
        repo = PlanRepo()
        svc = service(repo)
        with pytest.raises(BatchError, match="INVALID_ACCEPTED_SCHEDULE"):
            approve(svc, signed(svc, [file]), allow_unscheduled=True)
        assert not repo.projects and not repo.slots


def test_repeat_approved_request_does_not_duplicate_any_records():
    repo = PlanRepo()
    svc = service(repo)
    review = signed(svc, fill=True)
    request = uuid4()
    approve(svc, review, request_id=request)
    before = list(repo.slots)
    with pytest.raises(BatchError, match="CONFIRM_REPLAY_UNAVAILABLE"):
        approve(svc, review, request_id=request)
    assert repo.slots == before and len(repo.projects) == len(repo.tasks) == 1


def test_modified_accepted_slot_without_new_review_is_rejected():
    svc = service()
    review = signed(svc, fill=True)
    change = review.draft.changes[0]
    slot = replace(
        change.proposed_slots[0],
        start=NOW + timedelta(hours=8),
        end=NOW + timedelta(hours=10),
    )
    forged = replace(
        review,
        draft=replace(review.draft, changes=[replace(change, proposed_slots=[slot])]),
    )
    with pytest.raises(BatchError, match="INVALID_OR_EXPIRED_DRAFT"):
        approve(svc, forged)


def test_planner_keeps_buffer_before_future_protected_calendar_event():
    repo = PlanRepo()
    reader = ContextReader()
    reader.data = replace(
        reader.data,
        busy=[system(10, 12)],
        hours=replace(reader.data.hours, buffer_minutes=10),
    )
    svc = service(repo, reader)
    review = signed(svc, fill=True)
    assert review.draft.changes[0].proposed_slots[0].start >= system(
        10, 12
    ).end + timedelta(minutes=10)
    approve(svc, review)
    assert repo.slots
