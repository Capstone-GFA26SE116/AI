"""Read work history and the current scheduling profile."""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

from metanoia_ai.application.ports.quota_repository import QuotaRepository, Subscription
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
from metanoia_ai.domain.schedule_duration import minutes_to_schedule
from metanoia_ai.domain.work_profile import (
    DailyRhythm,
    DurationExample,
    LearningUpdate,
    SchedulingExample,
    SchedulingImpact,
    SchedulingSource,
    WorkDomain,
    WorkPeriod,
    WorkPeriodStats,
    WorkSettings,
    daily_rhythm,
    period_for_hour,
)

MIN_PERIOD_SAMPLES = 5
MIN_RHYTHM_DAYS = 5
EXAMPLE_MINUTES = 60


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
    recent_duration_examples: tuple[DurationExample, ...]
    daily_rhythm: DailyRhythm


class GetWorkProfile:
    def __init__(
        self,
        repo: WorkProfileRepository,
        productive_hours: GetProductiveHours,
        quota: QuotaRepository,
        *,
        now: Callable[[], datetime],
        breaks: tuple[DailyBreak, ...],
        min_session_minutes: int,
        initial_k: Decimal,
    ) -> None:
        self.repo = repo
        self.productive_hours = productive_hours
        self.quota = quota
        self.initial_k = initial_k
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
        subscription = await self.quota.get_subscription(user_id, until)
        domains = tuple(
            replace(
                domain, scheduling_example=self.example(domain, subscription, until)
            )
            for domain in await self.repo.domains(user_id, since, until)
        )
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
        latest = await self.repo.latest_update(user_id, domain_id)
        if latest is not None:
            latest = replace(
                latest,
                scheduling_impact=SchedulingImpact(
                    EXAMPLE_MINUTES,
                    self.example_minutes(Decimal(str(latest.previous_k)), until),
                    self.example_minutes(Decimal(str(latest.current_k)), until),
                    subscription is not None and not subscription.is_free,
                ),
            )
        examples = (
            await self.repo.recent_durations(user_id, since, until, domain_id)
            if domain_id is not None
            else ()
        )
        midnight = datetime.combine(until.date(), time.min, zone)
        intervals = await self.repo.rhythm_intervals(user_id, since, midnight)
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
            latest,
            examples,
            daily_rhythm(intervals, since, midnight, zone, MIN_RHYTHM_DAYS),
        )

    @staticmethod
    def example_minutes(k: Decimal | None, now: datetime) -> int:
        return minutes_to_schedule(EXAMPLE_MINUTES, (), k, now)

    def example(
        self, domain: WorkDomain, subscription: Subscription | None, now: datetime
    ) -> SchedulingExample:
        if subscription is None:
            return SchedulingExample(
                EXAMPLE_MINUTES, None, SchedulingSource.UNAVAILABLE
            )
        if subscription.is_free:
            return SchedulingExample(
                EXAMPLE_MINUTES,
                self.example_minutes(None, now),
                SchedulingSource.REFERENCE_ONLY,
            )
        k = self.initial_k if domain.k is None else Decimal(str(domain.k))
        source = (
            SchedulingSource.DEFAULT if domain.k is None else SchedulingSource.LEARNED
        )
        return SchedulingExample(EXAMPLE_MINUTES, self.example_minutes(k, now), source)
