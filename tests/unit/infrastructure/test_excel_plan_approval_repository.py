from asyncio import run
from contextlib import asynccontextmanager
from decimal import Decimal
from uuid import uuid4

import pytest

from metanoia_ai.infrastructure.db.chat_repository import NotOwnedError
from metanoia_ai.infrastructure.db.excel_plan_repository import (
    APPROVAL_LOCK_TIMEOUT,
    APPROVE_IMPORTED_TASK,
    INSERT_APPROVED_IMPORT_SLOT,
    LOCK_APPROVAL_CONTEXT,
    SqlExcelPlanRepository,
)
from tests.import_batch_fixtures import NOW


class Session:
    def __init__(self, *, owned=True):
        self.calls = []
        self.events = []
        self.active = False
        self.owned = owned

    def in_transaction(self):
        return self.active

    async def execute(self, query, params=None):
        assert self.active
        self.calls.append((query, params))
        self.events.append("query")
        owner = self.owned

        class Result:
            def scalar_one_or_none(self):
                return uuid4() if owner else None

        return Result()

    @asynccontextmanager
    async def begin(self):
        self.active = True
        self.events.append("begin")
        try:
            yield
        except Exception:
            self.events.append("rollback")
            raise
        else:
            self.events.append("commit")
        finally:
            self.active = False


def test_approval_guards_precede_writes_and_errors_use_same_rollback():
    session = Session()
    repo = SqlExcelPlanRepository(session)

    async def operation():
        async with repo.approved_transaction():
            assert [call[0] for call in session.calls] == [
                APPROVAL_LOCK_TIMEOUT,
                LOCK_APPROVAL_CONTEXT,
            ]
            session.events.append("write")
            raise RuntimeError("slot failure")

    with pytest.raises(RuntimeError):
        run(operation())
    assert session.events == ["begin", "query", "query", "write", "rollback"]
    guard = str(LOCK_APPROVAL_CONTEXT)
    assert "SHARE ROW EXCLUSIVE MODE" in guard
    for table in (
        "Task",
        "ScheduleSlot",
        "FocusSession",
        "GroupFocusSession",
        "GoogleCalendarEvent",
        "User",
    ):
        assert f'"{table}"' in guard


def test_approved_slot_has_owner_guard_real_minutes_k_and_no_unrelated_proposal_changes():
    from datetime import timedelta

    session = Session()
    repo = SqlExcelPlanRepository(session)
    user, task, slot = uuid4(), uuid4(), uuid4()

    async def operation():
        async with repo.approved_transaction():
            await repo.approve_imported_task(user, task)
            await repo.add_approved_slot(
                user,
                slot,
                task,
                NOW,
                NOW + timedelta(minutes=90),
                Decimal("1.5"),
                "Approved import",
            )

    run(operation())
    task_query, task_params = session.calls[2]
    query, params = session.calls[3]
    assert (
        task_query is APPROVE_IMPORTED_TASK and task_params["task_type"] == "Flexible"
    )
    assert query is INSERT_APPROVED_IMPORT_SLOT
    assert params["minutes"] == 90 and params["k_bias"] == Decimal("1.5")
    assert params["user_id"] == user and params["task_id"] == task
    assert "'Approved'" in str(query) and 'p."UserId" = :user_id' in str(query)
    assert "ScheduleProposal" not in str(query) and '"GoogleEventId"' not in str(query)
    assert "'Scheduled'" in str(task_query) and 'p."UserId" = :user_id' in str(
        task_query
    )
    assert session.events[-1] == "commit"


def test_fixed_task_fields_and_owner_failure_roll_back():
    from datetime import timedelta

    session = Session()
    repo = SqlExcelPlanRepository(session)

    async def operation():
        async with repo.approved_transaction():
            await repo.approve_imported_task(
                uuid4(), uuid4(), NOW, NOW + timedelta(hours=1)
            )

    run(operation())
    assert session.calls[2][1]["task_type"] == "Fixed"
    assert session.calls[2][1]["fixed_start"] == NOW
    session.owned = False
    with pytest.raises(NotOwnedError):
        run(operation())
    assert session.events[-1] == "rollback"
