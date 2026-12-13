"""Read models for the personal work profile."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from fractions import Fraction
from statistics import median
from uuid import UUID
from zoneinfo import ZoneInfo

from metanoia_ai.domain.free_time import TimeRange
from metanoia_ai.domain.productive_hours import (
    FocusSample,
    is_good_session,
    session_hour,
)

WORK_PROFILE_DEFAULT_DAYS = 90
MIN_PERIOD_SAMPLES = 5


class WorkPeriod(StrEnum):
    MORNING = "morning"
    AFTERNOON = "afternoon"
    NIGHT = "night"


def period_for_hour(hour: int) -> WorkPeriod:
    if 6 <= hour < 12:
        return WorkPeriod.MORNING
    if 12 <= hour < 18:
        return WorkPeriod.AFTERNOON
    return WorkPeriod.NIGHT


@dataclass(frozen=True)
class WorkSettings:
    time_zone: str
    workday_start: time
    workday_end: time
    works_on_weekend: bool
    buffer_minutes: int


@dataclass(frozen=True)
class WorkDomain:
    domain_id: UUID
    name: str
    k: float | None
    learning_samples: int
    duration_samples: int
    median_estimated_minutes: float | None
    median_actual_minutes: float | None
    median_duration_delta_minutes: float | None = None
    scheduling_example: SchedulingExample | None = None


@dataclass(frozen=True)
class WorkPeriodStats:
    period: WorkPeriod
    sessions: int
    successful_sessions: int


EMPTY_PERIOD_STATS = tuple(WorkPeriodStats(period, 0, 0) for period in WorkPeriod)


def work_period_stats(
    sessions: Iterable[tuple[UUID, FocusSample]],
    zone: ZoneInfo,
    min_session_minutes: int,
) -> dict[UUID, tuple[WorkPeriodStats, ...]]:
    counts: Counter[tuple[UUID, WorkPeriod]] = Counter()
    successful: Counter[tuple[UUID, WorkPeriod]] = Counter()
    domains = set()
    for domain_id, session in sessions:
        domains.add(domain_id)
        key = domain_id, period_for_hour(session_hour(session.started_at, zone))
        counts[key] += 1
        successful[key] += is_good_session(session, min_session_minutes)
    return {
        domain_id: tuple(
            WorkPeriodStats(
                period, counts[domain_id, period], successful[domain_id, period]
            )
            for period in WorkPeriod
        )
        for domain_id in domains
    }


def preferred_work_hours(stats: Iterable[WorkPeriodStats]) -> frozenset[int]:
    """Hours in the unique best period with enough samples and a majority of good sessions."""
    rates = {
        sample.period: Fraction(sample.successful_sessions, sample.sessions)
        for sample in stats
        if sample.sessions >= MIN_PERIOD_SAMPLES
        and 2 * sample.successful_sessions > sample.sessions
    }
    if not rates:
        return frozenset()
    highest = max(rates.values())
    winners = [period for period, rate in rates.items() if rate == highest]
    if len(winners) != 1:
        return frozenset()
    return frozenset(hour for hour in range(24) if period_for_hour(hour) == winners[0])


@dataclass(frozen=True)
class LearningUpdate:
    task_id: UUID
    task_title: str | None
    domain_id: UUID
    domain_name: str
    learned_at: datetime
    estimated_minutes: int
    actual_minutes: int
    previous_k: float
    current_k: float
    scheduling_impact: SchedulingImpact | None = None


@dataclass(frozen=True)
class SchedulingExample:
    estimate_minutes: int
    work_minutes: int | None
    source: SchedulingSource


class SchedulingSource(StrEnum):
    LEARNED = "learned"
    DEFAULT = "default"
    REFERENCE_ONLY = "reference_only"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class SchedulingImpact:
    estimate_minutes: int
    previous_work_minutes: int
    current_work_minutes: int
    applies_to_schedule: bool


@dataclass(frozen=True)
class DurationExample:
    task_id: UUID
    task_title: str | None
    learned_at: datetime
    estimated_minutes: int
    actual_minutes: int


@dataclass(frozen=True)
class DailyRhythm:
    first_start: str | None
    last_end: str | None
    sample_days: int
    minimum_days: int


def clock_label(minutes: float) -> str:
    hour, minute = divmod(round(minutes), 60)
    return f"{hour:02d}:{minute:02d}"


def daily_rhythm(
    intervals: Iterable[TimeRange],
    since: datetime,
    until: datetime,
    zone: ZoneInfo,
    minimum_days: int,
) -> DailyRhythm:
    first: dict[date, int] = {}
    last: dict[date, int] = {}
    lower, upper = since.astimezone(UTC), until.astimezone(UTC)
    for interval in intervals:
        start = max(lower, interval.start.astimezone(UTC))
        end = min(upper, interval.end.astimezone(UTC))
        while start < end:
            local = start.astimezone(zone)
            day = local.date()
            midnight = datetime.combine(day + timedelta(days=1), time.min, zone)
            boundary = midnight.astimezone(UTC)
            part_end = min(end, boundary)
            local_end = part_end.astimezone(zone)
            start_minutes = local.hour * 60 + local.minute
            end_minutes = (
                1440 if part_end == boundary else local_end.hour * 60 + local_end.minute
            )
            first[day] = min(first.get(day, 1440), start_minutes)
            last[day] = max(last.get(day, 0), end_minutes)
            start = part_end
    if len(first) < minimum_days:
        return DailyRhythm(None, None, len(first), minimum_days)
    return DailyRhythm(
        clock_label(median(first.values())),
        clock_label(median(last.values())),
        len(first),
        minimum_days,
    )
