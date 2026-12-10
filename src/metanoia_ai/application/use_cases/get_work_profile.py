"""Read work history and the current scheduling profile."""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from metanoia_ai.application.ports.work_profile_repository import WorkProfileRepository
from metanoia_ai.application.use_cases.get_productive_hours import (
    GetProductiveHours,
    ProductiveHoursView,
)
from metanoia_ai.application.use_cases.recompute_productive_hours import (
    UserNotFoundError,
)
from metanoia_ai.domain.free_time import DailyBreak
from metanoia_ai.domain.productive_hours import is_good_session, session_hour
from metanoia_ai.domain.work_profile import (
    LearningUpdate,
    WorkDomain,
    WorkPeriod,
    WorkPeriodStats,
    WorkSettings,
    period_for_hour,
)

MIN_PERIOD_SAMPLES = 5


@dataclass(frozen=True)
class WorkProfile:
    days: int
    since: datetime
    until: datetime
    settings: WorkSettings
    breaks: tuple[DailyBreak, ...]
    productive_hours: ProductiveHoursView
    domains: tuple[WorkDomain, ...]
    periods_by_domain: dict[UUID, tuple[WorkPeriodStats, ...]]
    minimum_period_samples: int
    latest_update: LearningUpdate | None


class GetWorkProfile:
    def __init__(
        self,
        repo: WorkProfileRepository,
        productive_hours: GetProductiveHours,
        *,
        now: Callable[[], datetime],
        breaks: tuple[DailyBreak, ...],
        min_session_minutes: int,
    ) -> None:
        self.repo = repo
        self.productive_hours = productive_hours
        self.now = now
        self.breaks = breaks
        self.min_session_minutes = min_session_minutes

    async def execute(
        self, user_id: UUID, days: int, domain_id: UUID | None
    ) -> WorkProfile:
        settings = await self.repo.settings(user_id)
        if settings is None:
            raise UserNotFoundError(str(user_id))
        zone = ZoneInfo(settings.time_zone)
        until = self.now().astimezone(zone)
        since = datetime.combine(
            until.date() - timedelta(days=days - 1), time.min, zone
        )
        domains = await self.repo.domains(user_id, since, until)
        sessions = await self.repo.sessions(user_id, since, until, domain_id)
        counts: Counter[tuple[UUID, WorkPeriod]] = Counter()
        successful: Counter[tuple[UUID, WorkPeriod]] = Counter()
        for session_domain, session in sessions:
            period = period_for_hour(session_hour(session.started_at, zone))
            key = (session_domain, period)
            counts[key] += 1
            successful[key] += is_good_session(session, self.min_session_minutes)

        periods = {
            domain.domain_id: tuple(
                WorkPeriodStats(
                    period,
                    counts[domain.domain_id, period],
                    successful[domain.domain_id, period],
                )
                for period in WorkPeriod
            )
            for domain in domains
            if domain_id is None or domain.domain_id == domain_id
        }
        return WorkProfile(
            days,
            since,
            until,
            settings,
            self.breaks,
            await self.productive_hours.execute(user_id),
            domains,
            periods,
            MIN_PERIOD_SAMPLES,
            await self.repo.latest_update(user_id, domain_id),
        )
