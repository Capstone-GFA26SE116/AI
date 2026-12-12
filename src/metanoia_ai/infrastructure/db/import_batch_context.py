"""Import-specific read model: stable busy IDs and all active focus sessions."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from metanoia_ai.domain.import_batch import Interval, SourceRef
from metanoia_ai.domain.import_schedule import ImportContext
from metanoia_ai.infrastructure.db.quota_repository import SqlQuotaRepository
from metanoia_ai.infrastructure.db.schedule_repository import (
    ON_CALENDAR_SLOTS,
    SqlScheduleRepository,
)

BUSY = text(
    """
    SELECT s."Id"::text AS ref, s."StartTime" AS start, s."EndTime" AS finish,
           'calendar' AS kind
    FROM "ScheduleSlot" s JOIN "Task" t ON t."Id" = s."TaskId"
    JOIN "Project" p ON p."Id" = t."ProjectId"
    WHERE p."UserId" = :user_id AND s."Status" IN """
    + ON_CALENDAR_SLOTS
    + """
      AND s."StartTime" < :end AND s."EndTime" > :start
    UNION ALL
    SELECT s."Id"::text, s."StartTime", s."EndTime", 'group'
    FROM "ScheduleSlot" s
    WHERE s."GroupTaskId" IS NOT NULL AND s."UserId" = :user_id
      AND s."Status" IN """
    + ON_CALENDAR_SLOTS
    + """
      AND s."StartTime" < :end AND s."EndTime" > :start
    UNION ALL
    SELECT t."Id"::text, t."FixedStart", t."FixedEnd", 'fixed'
    FROM "Task" t JOIN "Project" p ON p."Id" = t."ProjectId"
    WHERE p."UserId" = :user_id AND t."TaskType" = 'Fixed' AND t."Status" <> 'Skipped'
      AND t."FixedStart" < :end AND t."FixedEnd" > :start
      AND NOT EXISTS (SELECT 1 FROM "ScheduleSlot" s WHERE s."TaskId" = t."Id"
        AND s."Status" IN """
    + ON_CALENDAR_SLOTS
    + """
        AND s."StartTime" = t."FixedStart" AND s."EndTime" = t."FixedEnd")
    UNION ALL
    SELECT e."Id"::text, e."StartTime", e."EndTime", 'external'
    FROM "GoogleCalendarEvent" e JOIN "GoogleConnection" c ON c."Id" = e."GoogleConnectionId"
    WHERE c."UserId" = :user_id AND NOT e."IsAllDay" AND NOT e."IsCancelled"
      AND NOT e."IsCreatedByMetanoia" AND e."StartTime" < :end AND e."EndTime" > :start
"""
)

RUNNING = text("""
    SELECT fs."Id"::text AS ref, 'personal' AS kind
    FROM "FocusSession" fs JOIN "Task" t ON t."Id" = fs."TaskId"
    JOIN "Project" p ON p."Id" = t."ProjectId"
    WHERE p."UserId" = :user_id AND fs."EndedAt" IS NULL
    UNION ALL
    SELECT fs."Id"::text, 'group' FROM "GroupFocusSession" fs
    WHERE fs."UserId" = :user_id AND fs."EndedAt" IS NULL
""")


class SqlImportContextReader:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def read(
        self, user_id: UUID, start: datetime, end: datetime, now: datetime
    ) -> ImportContext:
        data = await SqlScheduleRepository(self.session).get_planning_data(
            user_id, start, end
        )
        subscription = await SqlQuotaRepository(self.session).get_subscription(
            user_id, now
        )
        if subscription is None:
            from metanoia_ai.application.use_cases.propose_schedule import (
                NoSubscriptionError,
            )

            raise NoSubscriptionError(str(user_id))
        source = SourceRef("", "", "system", 0)
        busy = [
            Interval(
                f"system:{r.kind}:{r.ref}",
                "",
                "",
                r.start,
                r.finish,
                "Fixed",
                source,
                (r.kind,),
            )
            for r in await self.session.execute(
                BUSY, {"user_id": user_id, "start": start, "end": end}
            )
        ]
        running = tuple(
            sorted(
                f"session:{r.kind}:{r.ref}"
                for r in await self.session.execute(RUNNING, {"user_id": user_id})
            )
        )
        # A running timer has no guaranteed stop time. Defer schedule recommendations
        # until it ends; do not assume a remaining estimate is a hard upper bound.
        busy += [
            Interval(
                ref,
                "",
                "",
                now,
                end,
                "Fixed",
                source,
                ("ACTIVE_SESSION_CONFLICT", "UNCERTAIN_END"),
            )
            for ref in running
        ]
        return ImportContext(
            data.hours,
            sorted(busy, key=lambda s: s.ref),
            data.k_by_domain,
            data.productive_scores,
            data.calendar_synced,
            subscription.is_free,
            running,
        )
