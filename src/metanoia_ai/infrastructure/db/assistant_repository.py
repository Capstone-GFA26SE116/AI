"""Voice assistant (FR-22) reads on the shared Supabase Postgres. Read-only.

Every query is limited to one user. The schedule reuses the FR-12 statements,
so the "Today" screen and the assistant read the same rows.
"""

from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from metanoia_ai.application.ports.assistant_repository import ScheduleRows
from metanoia_ai.domain.agenda import DeadlineEntry
from metanoia_ai.domain.briefing import FixedEntry, GoogleEntry, SlotEntry
from metanoia_ai.domain.name_matching import NamedItem
from metanoia_ai.infrastructure.db.briefing_repository import (
    GET_CALENDAR_EVENTS,
    GET_FIXED_TASKS,
    GET_SLOTS,
    OPEN_TASK_FILTER,
    SLOT_STATUS_FROM_DB,
)

GET_TIME_ZONE = text("""
    SELECT "TimeZone"
    FROM "User"
    WHERE "Id" = :user_id AND "DeletedAt" IS NULL
""")

GET_OPEN_TASKS = text("""
    SELECT t."Id", t."Title"
    FROM "Task" t
    JOIN "Project" p ON p."Id" = t."ProjectId"
    WHERE p."UserId" = :user_id
      AND t."TaskType" = 'Flexible'
      AND t."Status" IN ('ToDo', 'Scheduled', 'InProgress')
    ORDER BY t."Title", t."Id"
""")

GET_PROJECTS = text("""
    SELECT p."Id", p."Name"
    FROM "Project" p
    WHERE p."UserId" = :user_id AND p."Status" <> 'Archived'
    ORDER BY p."Name", p."Id"
""")

# A deadline is a point in time, even when no calendar slot exists. A group
# task has one deadline regardless of how many of its subtasks belong to me.
GET_DEADLINES = text(f"""
    SELECT t."Id" AS "TaskId", t."Title", t."Deadline",
           p."Id" AS "ProjectId", p."Name" AS "ProjectName", FALSE AS "IsGroup"
    FROM "Task" t
    JOIN "Project" p ON p."Id" = t."ProjectId"
    WHERE {OPEN_TASK_FILTER}
      AND t."Deadline" >= :day_start AND t."Deadline" < :day_end
    UNION ALL
    SELECT gt."Id", gt."Title", gt."Deadline", g."Id", g."Name", TRUE
    FROM "GroupTask" gt
    JOIN "WorkGroup" g ON g."Id" = gt."GroupId"
    JOIN "GroupMember" m ON m."GroupId" = g."Id" AND m."UserId" = :user_id
    WHERE g."Status" = 'Active'
      AND gt."Status" IN ('ToDo', 'InProgress')
      AND gt."Deadline" >= :day_start AND gt."Deadline" < :day_end
      AND (gt."AssigneeId" = :user_id OR EXISTS (
          SELECT 1 FROM "GroupSubTask" st
          WHERE st."GroupTaskId" = gt."Id"
            AND st."AssigneeId" = :user_id
            AND st."Status" IN ('ToDo', 'InProgress')
      ))
    ORDER BY "Deadline", "Title", "TaskId"
""")


# FR-22c #4: the slot to attach a voice-started timer to — the task's Approved / Due
# slot running now or starting soon, earliest first (the Backend accepts only these).
GET_STARTABLE_SLOT = text("""
    SELECT s."Id"
    FROM "ScheduleSlot" s
    JOIN "Task" t ON t."Id" = s."TaskId"
    JOIN "Project" p ON p."Id" = t."ProjectId"
    WHERE p."UserId" = :user_id
      AND s."TaskId" = :task_id
      AND s."Status" IN ('Approved', 'Due')
      AND s."EndTime" > :now
      AND s."StartTime" <= :latest_start
    ORDER BY s."StartTime"
    LIMIT 1
""")


class SqlAssistantRepository:
    """AssistantRepository on Postgres. One instance per session."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def transaction(self) -> AbstractAsyncContextManager[object]:
        if self.session.in_transaction():
            # A read left open by autobegin: close it so begin() can start fresh.
            return _after_commit(self.session)
        return self.session.begin()

    @asynccontextmanager
    async def _read_only(self) -> AsyncIterator[None]:
        if self.session.in_transaction():
            await self.session.commit()
        async with self.session.begin():
            await self.session.execute(text("SET TRANSACTION READ ONLY"))
            yield

    async def get_time_zone(self, user_id: UUID) -> ZoneInfo | None:
        async with self._read_only():
            row = (
                await self.session.execute(GET_TIME_ZONE, {"user_id": user_id})
            ).one_or_none()
        return None if row is None else ZoneInfo(row.TimeZone)

    async def _names(self, statement, user_id: UUID) -> list[NamedItem]:
        async with self._read_only():
            rows = await self.session.execute(statement, {"user_id": user_id})
            return [NamedItem(r[0], r[1]) for r in rows]

    async def open_tasks(self, user_id: UUID) -> list[NamedItem]:
        return await self._names(GET_OPEN_TASKS, user_id)

    async def projects(self, user_id: UUID) -> list[NamedItem]:
        return await self._names(GET_PROJECTS, user_id)

    async def startable_slot(
        self, user_id: UUID, task_id: UUID, now: datetime, ahead_minutes: int
    ) -> UUID | None:
        params = {
            "user_id": user_id,
            "task_id": task_id,
            "now": now,
            "latest_start": now + timedelta(minutes=ahead_minutes),
        }
        async with self._read_only():
            return (
                await self.session.execute(GET_STARTABLE_SLOT, params)
            ).scalar_one_or_none()

    async def schedule(
        self,
        user_id: UUID,
        start: datetime,
        end: datetime,
        *,
        include_deadlines: bool = False,
    ) -> ScheduleRows:
        # The FR-12 statements name the range day_start / day_end / window_end.
        slot_params = {"user_id": user_id, "day_start": start, "day_end": end}
        params = {"user_id": user_id, "day_start": start, "window_end": end}
        async with self._read_only():
            execute = self.session.execute
            return ScheduleRows(
                slots=tuple(
                    SlotEntry(
                        r.TaskId,
                        r.Title,
                        r.StartTime,
                        r.EndTime,
                        SLOT_STATUS_FROM_DB[r.Status],
                        r.IsGroup,
                    )
                    for r in await execute(GET_SLOTS, slot_params)
                ),
                fixed_tasks=tuple(
                    FixedEntry(
                        r.Id, r.Title, r.FixedStart, r.FixedEnd, r.Status == "Skipped"
                    )
                    for r in await execute(GET_FIXED_TASKS, params)
                ),
                events=tuple(
                    GoogleEntry(
                        r.Title,
                        r.StartTime,
                        r.EndTime,
                        r.IsAllDay,
                        r.IsCancelled,
                        r.IsCreatedByMetanoia,
                    )
                    for r in await execute(GET_CALENDAR_EVENTS, params)
                ),
                deadlines=tuple(
                    DeadlineEntry(
                        task_id=r.TaskId,
                        title=r.Title,
                        deadline=r.Deadline,
                        project_id=r.ProjectId,
                        project_name=r.ProjectName,
                        is_group=r.IsGroup,
                    )
                    for r in await execute(GET_DEADLINES, slot_params)
                )
                if include_deadlines
                else (),
            )


@asynccontextmanager
async def _after_commit(session: AsyncSession) -> AsyncIterator[None]:
    await session.commit()
    async with session.begin():
        yield
