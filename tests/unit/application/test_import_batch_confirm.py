from asyncio import run
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest

from metanoia_ai.application.use_cases.import_batch import BatchError, Edit, ImportBatch
from metanoia_ai.infrastructure.files.import_draft import HmacDraftSigner
from tests.import_batch_fixtures import NOW, POLICY, USER, ContextReader, parsed, system
from tests.unit.application.test_import_excel_plan import PlanRepo


def service(repo=None, reader=None, clock=None):
    return ImportBatch(
        repo or PlanRepo(limit=10),
        reader or ContextReader(),
        HmacDraftSigner("test-import-key-" * 4),
        now=clock or (lambda: NOW),
        policy=POLICY,
    )


def review(svc, files=None, edits=None):
    preview = run(svc.preview(USER, files or [parsed()]))
    return run(svc.resolve(USER, preview, edits or []))


def test_preview_resolve_are_read_only_and_unsigned_edits_cannot_tamper_sources():
    repo = PlanRepo()
    svc = service(repo)
    first = run(svc.preview(USER, [parsed()]))
    ref = first.draft.files[0].rows[1].ref
    second = run(
        svc.resolve(USER, first, [Edit(ref, "name", "Edited")], fill_missing=True)
    )
    assert (
        second.draft.revision == 2 and second.draft.changes[0].allocated_minutes == 120
    )
    assert second.draft.files[0].rows[1].original["name"] == "Code"
    assert not repo.projects and not repo.tasks and not repo.milestones
    for edit in [
        Edit(ref, "source", "forged"),
        Edit(ref, "selected", "false"),
        Edit("missing", "name", "x"),
    ]:
        with pytest.raises(BatchError):
            run(svc.resolve(USER, first, [edit]))


def test_signature_user_binding_expiry_and_tampering_fail_closed():
    svc = service()
    signed = run(svc.preview(USER, [parsed()]))
    for user, changed in [
        (uuid4(), signed),
        (USER, replace(signed, draft=replace(signed.draft, revision=99))),
    ]:
        with pytest.raises(BatchError, match="INVALID_OR_EXPIRED_DRAFT"):
            run(svc.resolve(user, changed, []))
    expired = service(clock=lambda: NOW + timedelta(hours=1))
    with pytest.raises(BatchError, match="INVALID_OR_EXPIRED_DRAFT"):
        run(expired.resolve(USER, signed, []))


def test_atomic_unscheduled_import_keeps_dates_and_same_request_id_blocks_changed_payload():
    repo = PlanRepo(limit=10)
    svc = service(repo)
    signed = review(svc, [parsed(deadline="2026-12-13")])
    request = uuid4()
    result = run(svc.confirm(USER, signed, request, allow_unscheduled=True))
    assert result.task_count == 1 and result.approved_slot_count == 0
    assert not result.safe_confirm_replay
    project = next(iter(repo.projects.values()))
    assert project.start_date.isoformat() == "2026-12-01"
    assert project.deadline.isoformat() == "2026-12-13"
    assert repo.tasks[0][1].deadline.date().isoformat() == "2026-12-13"
    for changed in (signed, review(svc, [parsed("Different")])):
        with pytest.raises(BatchError, match="CONFIRM_REPLAY_UNAVAILABLE"):
            run(svc.confirm(USER, changed, request, allow_unscheduled=True))
    assert len(repo.projects) == 1


def test_rollback_after_task_failure_leaves_no_anchor_and_allows_retry():
    repo = PlanRepo()
    svc = service(repo)
    signed = review(svc)
    repo.fail_task = True
    request = uuid4()
    with pytest.raises(RuntimeError):
        run(svc.confirm(USER, signed, request, allow_unscheduled=True))
    assert not repo.projects and not repo.tasks and not repo.milestones
    repo.fail_task = False
    assert (
        run(svc.confirm(USER, signed, request, allow_unscheduled=True)).task_count == 1
    )


def test_explicit_unscheduled_choice_and_review_are_required():
    svc = service()
    signed = review(svc)
    for kwargs, code in [
        ({"allow_unscheduled": False}, "EXPLICIT_UNSCHEDULED_REQUIRED"),
    ]:
        with pytest.raises(BatchError, match=code):
            run(svc.confirm(USER, signed, uuid4(), **kwargs))
    with pytest.raises(BatchError, match="REVIEW_REQUIRED"):
        run(
            svc.confirm(
                USER,
                run(svc.preview(USER, [parsed()])),
                uuid4(),
                allow_unscheduled=True,
            )
        )


def test_calendar_and_project_limit_changes_require_review():
    repo = PlanRepo()
    reader = ContextReader()
    svc = service(repo, reader)
    signed = review(svc)
    reader.data = replace(reader.data, busy=[system()])
    with pytest.raises(BatchError, match="STALE_CONTEXT"):
        run(svc.confirm(USER, signed, uuid4(), allow_unscheduled=True))
    reader.data = replace(reader.data, busy=[])
    repo.limit = 0
    with pytest.raises(BatchError):
        run(svc.confirm(USER, signed, uuid4(), allow_unscheduled=True))
    assert not repo.projects


def test_fixed_intent_requires_explicit_conversion_even_after_removing_slot():
    repo = PlanRepo()
    svc = service(repo)
    file = parsed(slots=[("T01", "2026-12-14", "08:00", "10:00", "Fixed")])
    signed = review(svc, [file], [Edit(file.rows[2].ref, "selected", False)])
    with pytest.raises(BatchError, match="EXPLICIT_FIXED_CONVERSION_REQUIRED"):
        run(svc.confirm(USER, signed, uuid4(), allow_unscheduled=True))
    signed = run(
        svc.resolve(USER, signed, [Edit(file.rows[1].ref, "convert_to_flexible", True)])
    )
    assert (
        run(svc.confirm(USER, signed, uuid4(), allow_unscheduled=True)).task_count == 1
    )


def test_exclusion_cascades_and_invalid_file_can_be_excluded():
    svc = service()
    invalid = replace(parsed("Bad"), rows=[], error="UNREADABLE_WORKBOOK")
    good = parsed()
    signed = review(svc, [good, invalid], [Edit(invalid.file_id, "selected", False)])
    assert (
        run(svc.confirm(USER, signed, uuid4(), allow_unscheduled=True)).task_count == 1
    )
    svc = service()
    signed = review(svc, [good], [Edit(good.rows[0].ref, "selected", False)])
    with pytest.raises(BatchError, match="EMPTY_SELECTION"):
        run(svc.confirm(USER, signed, uuid4(), allow_unscheduled=True))


def test_no_valid_file_and_invalid_data_never_write():
    svc = service()
    bad = replace(parsed(), error="BAD")
    with pytest.raises(BatchError, match="NO_VALID_WORKBOOK"):
        run(svc.preview(USER, [bad]))
    invalid = parsed(tasks=[("T01", "M", "Bad", "missing", 2, "")])
    with pytest.raises(BatchError, match="INVALID_BATCH"):
        run(svc.confirm(USER, review(svc, [invalid]), uuid4(), allow_unscheduled=True))
