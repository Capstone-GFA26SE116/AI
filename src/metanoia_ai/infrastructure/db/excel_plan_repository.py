"""Persist structured imports using the existing project and planning writes."""

from asyncio import timeout
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import bindparam, text

from metanoia_ai.application.ports.project_import_repository import NewProject
from metanoia_ai.infrastructure.db.chat_repository import NotOwnedError
from metanoia_ai.infrastructure.db.project_chat_repository import (
    SqlProjectChatRepository,
)
from metanoia_ai.infrastructure.db.project_import_repository import (
    SqlProjectImportRepository,
)

EXISTING_PROJECTS = text("""
    SELECT "Id" FROM "Project" WHERE "UserId" = :user_id AND "Id" IN :ids
""").bindparams(bindparam("ids", expanding=True))

INSERT_PLAN_PROJECT = text("""
    INSERT INTO "Project" ("Id", "UserId", "Name", "Description", "StartDate", "Deadline",
                           "Status", "IsDefault", "AllowAiDocumentAccess")
    SELECT :id, u."Id", :name, :description, :start_date, :deadline, 'Active', false, false
    FROM "User" u
    WHERE u."Id" = :user_id
    RETURNING "Id"
""")

# Import approval is explicitly authorized by the user. Runtime table locks cover
# writers that do not use an AI-specific advisory lock, including Core/manual/group
# and focus writes. No DDL or persisted locks are introduced. Contention fails fast.
APPROVAL_LOCK_TIMEOUT = text("SET LOCAL lock_timeout = '2s'")
LOCK_APPROVAL_CONTEXT = text("""
    LOCK TABLE "User", "UserSubscription", "SubscriptionPlan", "Domain",
      "Project", "Milestone", "Task", "ScheduleSlot", "FocusSession",
      "GroupFocusSession", "GoogleCalendarEvent", "GoogleConnection",
      "UserDomainProfile", "UserCircadianProfile" IN SHARE ROW EXCLUSIVE MODE
""")

APPROVE_IMPORTED_TASK = text("""
    UPDATE "Task" t
    SET "Status" = 'Scheduled', "TaskType" = :task_type,
        "FixedStart" = :fixed_start, "FixedEnd" = :fixed_end
    FROM "Project" p
    WHERE t."Id" = :task_id AND t."ProjectId" = p."Id"
      AND p."UserId" = :user_id AND t."Status" = 'ToDo'
    RETURNING t."Id"
""")

INSERT_APPROVED_IMPORT_SLOT = text("""
    INSERT INTO "ScheduleSlot" ("Id", "TaskId", "StartTime", "EndTime", "Status",
                                "ProposedMinutes", "KBiasUsed", "Explanation")
    SELECT :slot_id, t."Id", :start, :end, 'Approved', :minutes, :k_bias, :explanation
    FROM "Task" t JOIN "Project" p ON p."Id" = t."ProjectId"
    WHERE t."Id" = :task_id AND p."UserId" = :user_id AND t."Status" = 'Scheduled'
    RETURNING "Id"
""")


class SqlExcelPlanRepository(SqlProjectImportRepository, SqlProjectChatRepository):
    """All operations share the import repository's transaction and session."""

    @asynccontextmanager
    async def approved_transaction(self) -> AsyncIterator[None]:
        # Coarse cross-service guards must never hold the calendar indefinitely.
        async with timeout(15):
            async with self.transaction():
                await self.session.execute(APPROVAL_LOCK_TIMEOUT)
                await self.session.execute(LOCK_APPROVAL_CONTEXT)
                yield

    async def approve_imported_task(
        self,
        user_id: UUID,
        task_id: UUID,
        fixed_start: datetime | None = None,
        fixed_end: datetime | None = None,
    ) -> None:
        result = await self.session.execute(
            APPROVE_IMPORTED_TASK,
            {
                "user_id": user_id,
                "task_id": task_id,
                "task_type": "Fixed" if fixed_start is not None else "Flexible",
                "fixed_start": fixed_start,
                "fixed_end": fixed_end,
            },
        )
        if result.scalar_one_or_none() is None:
            raise NotOwnedError(str(task_id))

    async def add_approved_slot(
        self,
        user_id: UUID,
        slot_id: UUID,
        task_id: UUID,
        start: datetime,
        end: datetime,
        k_bias_used: Decimal | None,
        explanation: str,
    ) -> None:
        result = await self.session.execute(
            INSERT_APPROVED_IMPORT_SLOT,
            {
                "user_id": user_id,
                "slot_id": slot_id,
                "task_id": task_id,
                "start": start,
                "end": end,
                "minutes": int((end - start).total_seconds() // 60),
                "k_bias": k_bias_used,
                "explanation": explanation[:500],
            },
        )
        if result.scalar_one_or_none() is None:
            raise NotOwnedError(str(task_id))

    async def existing_projects(self, user_id: UUID, ids: list[UUID]) -> set[UUID]:
        result = await self.session.execute(
            EXISTING_PROJECTS, {"user_id": user_id, "ids": ids}
        )
        return set(result.scalars())

    async def create_plan_project(
        self, user_id: UUID, project_id: UUID, project: NewProject
    ) -> None:
        result = await self.session.execute(
            INSERT_PLAN_PROJECT,
            {
                "id": project_id,
                "user_id": user_id,
                "name": project.name,
                "description": project.description,
                "start_date": project.start_date,
                "deadline": project.deadline,
            },
        )
        if result.scalar_one_or_none() is None:
            raise NotOwnedError(str(user_id))
