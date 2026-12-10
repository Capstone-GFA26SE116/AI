"""Read models for the personal work profile."""

from dataclasses import dataclass
from datetime import datetime, time
from enum import StrEnum
from uuid import UUID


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


@dataclass(frozen=True)
class WorkPeriodStats:
    period: WorkPeriod
    sessions: int
    successful_sessions: int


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
