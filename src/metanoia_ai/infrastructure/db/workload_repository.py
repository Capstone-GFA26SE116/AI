"""Read a workspace snapshot without creating or replacing a schedule proposal."""

from uuid import UUID

from sqlalchemy import text

from metanoia_ai.application.ports.briefing_repository import BriefingData
from metanoia_ai.application.ports.workload_repository import GroupCommitment
from metanoia_ai.domain.models import TimeRange
from metanoia_ai.infrastructure.db.briefing_repository import SqlBriefingRepository

# A parent without subtasks counts once. Otherwise only my open subtasks count.
GET_MY_WORK = text("""
    SELECT t."Id", t."Title", g."Name", t."Deadline", t."FixedStart", t."FixedEnd",
           CASE WHEN count(s."Id") = 0 THEN t."EstimatedMinutes"
                WHEN count(s."EstimatedMinutes") = count(s."Id")
                     AND min(s."EstimatedMinutes") > 0 THEN sum(s."EstimatedMinutes")
           END AS "Minutes"
    FROM "GroupTask" t
    JOIN "WorkGroup" g ON g."Id" = t."GroupId"
    JOIN "GroupMember" m ON m."GroupId" = g."Id" AND m."UserId" = :user_id
    LEFT JOIN "GroupSubTask" s ON s."GroupTaskId" = t."Id"
    WHERE g."Status" = 'Active' AND t."Status" IN ('ToDo', 'InProgress')
      AND ((s."Id" IS NULL AND t."AssigneeId" = :user_id)
           OR (s."AssigneeId" = :user_id AND s."Status" IN ('ToDo', 'InProgress')))
      AND (t."Deadline" IS NULL OR t."Deadline" < :window_end OR t."FixedStart" < :window_end)
    GROUP BY t."Id", g."Name"
""")


class SqlWorkloadRepository(SqlBriefingRepository):
    async def workload(
        self, user_id: UUID, window: TimeRange
    ) -> tuple[BriefingData, tuple[GroupCommitment, ...]] | None:
        async with self._read_only():
            data = await self._load(user_id, window.start, window.end, window.end)
            if data is None:
                return None
            rows = await self.session.execute(
                GET_MY_WORK, {"user_id": user_id, "window_end": window.end}
            )
            return data, tuple(
                GroupCommitment(
                    r.Id,
                    r.Title,
                    r.Name,
                    r.Deadline,
                    r.Minutes,
                    TimeRange(r.FixedStart, r.FixedEnd)
                    if r.FixedStart and r.FixedEnd and r.FixedEnd > r.FixedStart
                    else None,
                )
                for r in rows
            )
