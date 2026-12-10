"""Owner-scoped reads for the personal work profile."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from metanoia_ai.domain.free_time import TimeRange
from metanoia_ai.domain.models import TaskType
from metanoia_ai.domain.productive_hours import FocusSample
from metanoia_ai.domain.work_profile import (
    DurationExample,
    LearningUpdate,
    WorkDomain,
    WorkSettings,
)
from metanoia_ai.infrastructure.db.productive_hours_repository import (
    STOP_REASON_FROM_DB,
)

GET_SETTINGS = text("""
    SELECT "TimeZone", "WorkDayStart", "WorkDayEnd", "WorksOnWeekend",
           "DefaultBufferMinutes"
    FROM "User"
    WHERE "Id" = :user_id AND "DeletedAt" IS NULL
""")

GET_DOMAINS = text("""
    WITH durations AS (
        SELECT p."DomainId", count(*) AS samples,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY l."EstimatedMinutes") AS est,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY l."ActualMinutes") AS actual,
               percentile_cont(0.5) WITHIN GROUP (
                   ORDER BY l."ActualMinutes" - l."EstimatedMinutes"
               ) AS delta
        FROM "KBiasUpdateLog" l
        JOIN "UserDomainProfile" p ON p."Id" = l."UserDomainProfileId"
        WHERE p."UserId" = :user_id
          AND l."CreatedAt" >= :since AND l."CreatedAt" < :until
        GROUP BY p."DomainId"
    )
    SELECT d."Id", d."Name", p."KBias", coalesce(p."SampleCount", 0) AS learning_samples,
           coalesce(x.samples, 0) AS duration_samples, x.est, x.actual, x.delta
    FROM "Domain" d
    LEFT JOIN "UserDomainProfile" p ON p."DomainId" = d."Id" AND p."UserId" = :user_id
    LEFT JOIN durations x ON x."DomainId" = d."Id"
    ORDER BY d."Name", d."Id"
""")

GET_SESSIONS = text("""
    SELECT fs."StartedAt", fs."EndedAt", fs."StopReason", t."DomainId"
    FROM "FocusSession" fs
    JOIN "Task" t ON t."Id" = fs."TaskId"
    JOIN "Project" p ON p."Id" = t."ProjectId"
    WHERE p."UserId" = :user_id
      AND (CAST(:domain_id AS uuid) IS NULL OR t."DomainId" = :domain_id)
      AND t."TaskType" = 'Flexible'
      AND fs."IsConfirmed" AND fs."EndedAt" <= :until
      AND fs."StartedAt" >= :since AND fs."StartedAt" < :until
""")

LEARNING_ROWS = """
    SELECT l."TaskId", t."Title", p."DomainId", d."Name", l."CreatedAt",
           l."EstimatedMinutes", l."ActualMinutes", l."OldKBias", l."NewKBias"
    FROM "KBiasUpdateLog" l
    JOIN "UserDomainProfile" p ON p."Id" = l."UserDomainProfileId"
    JOIN "Domain" d ON d."Id" = p."DomainId"
    LEFT JOIN LATERAL (
        SELECT task."Title"
        FROM "Task" task
        JOIN "Project" owner ON owner."Id" = task."ProjectId"
        WHERE task."Id" = l."TaskId" AND owner."UserId" = p."UserId"
    ) t ON true
    WHERE p."UserId" = :user_id
      AND (CAST(:domain_id AS uuid) IS NULL OR p."DomainId" = :domain_id)
"""

ORDER_LEARNING = ' ORDER BY l."CreatedAt" DESC, l."TaskId" DESC'
GET_LATEST_UPDATE = text(LEARNING_ROWS + ORDER_LEARNING + " LIMIT 1")
GET_RECENT_DURATIONS = text(
    LEARNING_ROWS
    + ' AND l."CreatedAt" >= :since AND l."CreatedAt" < :until'
    + ORDER_LEARNING
    + " LIMIT 3"
)

GET_RHYTHM = text("""
    SELECT fs."StartedAt", fs."EndedAt"
    FROM "FocusSession" fs
    JOIN "Task" t ON t."Id" = fs."TaskId"
    JOIN "Project" p ON p."Id" = t."ProjectId"
    WHERE p."UserId" = :user_id AND t."TaskType" = 'Flexible'
      AND fs."IsConfirmed" AND fs."EndedAt" > fs."StartedAt"
      AND fs."EndedAt" > :since AND fs."StartedAt" < :until
""")


class SqlWorkProfileRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def settings(self, user_id: UUID) -> WorkSettings | None:
        row = (
            await self.session.execute(GET_SETTINGS, {"user_id": user_id})
        ).one_or_none()
        if row is None:
            return None
        return WorkSettings(
            row.TimeZone,
            row.WorkDayStart,
            row.WorkDayEnd,
            row.WorksOnWeekend,
            row.DefaultBufferMinutes,
        )

    async def domains(
        self, user_id: UUID, since: datetime, until: datetime
    ) -> tuple[WorkDomain, ...]:
        rows = await self.session.execute(
            GET_DOMAINS, {"user_id": user_id, "since": since, "until": until}
        )
        return tuple(
            WorkDomain(
                r.Id,
                r.Name,
                float(r.KBias) if r.learning_samples else None,
                r.learning_samples,
                r.duration_samples,
                r.est,
                r.actual,
                r.delta,
            )
            for r in rows
        )

    async def sessions(
        self, user_id: UUID, since: datetime, until: datetime, domain_id: UUID | None
    ) -> list[tuple[UUID, FocusSample]]:
        rows = await self.session.execute(
            GET_SESSIONS,
            {
                "user_id": user_id,
                "since": since,
                "until": until,
                "domain_id": domain_id,
            },
        )
        return [
            (
                r.DomainId,
                FocusSample(
                    r.StartedAt,
                    r.EndedAt,
                    STOP_REASON_FROM_DB.get(r.StopReason),
                    True,
                    TaskType.FLEXIBLE,
                ),
            )
            for r in rows
        ]

    async def latest_update(
        self, user_id: UUID, domain_id: UUID | None
    ) -> LearningUpdate | None:
        row = (
            await self.session.execute(
                GET_LATEST_UPDATE, {"user_id": user_id, "domain_id": domain_id}
            )
        ).one_or_none()
        if row is None:
            return None
        return LearningUpdate(
            row.TaskId,
            row.Title,
            row.DomainId,
            row.Name,
            row.CreatedAt,
            row.EstimatedMinutes,
            row.ActualMinutes,
            float(row.OldKBias),
            float(row.NewKBias),
        )

    async def recent_durations(
        self, user_id: UUID, since: datetime, until: datetime, domain_id: UUID
    ) -> tuple[DurationExample, ...]:
        rows = await self.session.execute(
            GET_RECENT_DURATIONS,
            {
                "user_id": user_id,
                "since": since,
                "until": until,
                "domain_id": domain_id,
            },
        )
        return tuple(
            DurationExample(
                r.TaskId, r.Title, r.CreatedAt, r.EstimatedMinutes, r.ActualMinutes
            )
            for r in rows
        )

    async def rhythm_intervals(
        self, user_id: UUID, since: datetime, until: datetime
    ) -> tuple[TimeRange, ...]:
        rows = await self.session.execute(
            GET_RHYTHM, {"user_id": user_id, "since": since, "until": until}
        )
        return tuple(TimeRange(r.StartedAt, r.EndedAt) for r in rows)
