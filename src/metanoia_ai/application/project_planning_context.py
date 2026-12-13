"""Read-only availability and historical examples for personal project chat."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from metanoia_ai.application.ports.schedule_repository import ScheduleAvailabilityReader
from metanoia_ai.application.ports.similar_task_repository import SimilarTaskRepository
from metanoia_ai.domain.free_time import (
    DailyBreak,
    break_ranges,
    busy_ranges,
    free_ranges,
)
from metanoia_ai.domain.models import TimeRange
from metanoia_ai.domain.planner import free_minutes_before, top_productive_hours
from metanoia_ai.domain.similar_tasks import SimilarOutcome, search_terms

MAX_LOOKAHEAD_DAYS = 90
MAX_HISTORY_EXAMPLES = 3


@dataclass(frozen=True)
class ProjectPlanningContext:
    project_deadline: date | None
    through: date
    time_zone: ZoneInfo
    free: tuple[TimeRange, ...]
    productive_hours: tuple[int, ...]
    calendar_synced: bool
    examples: tuple[tuple[str, int, int], ...]

    def minutes_through(self, day: date) -> int | None:
        if day > self.through:
            return None
        end = datetime.combine(day + timedelta(days=1), time.min, self.time_zone)
        return free_minutes_before(self.free, end)

    def as_prompt_data(self) -> dict[str, object]:
        return {
            "time_zone": self.time_zone.key,
            "calendar_window_through": self.through.isoformat(),
            "free_work_minutes_in_window": self.minutes_through(self.through),
            "window_reaches_project_deadline": (
                self.project_deadline is not None
                and self.project_deadline <= self.through
            ),
            "saved_calendar_may_be_stale": not self.calendar_synced,
            "productive_start_hours": list(self.productive_hours),
            "past_work_examples": [
                {
                    "work_category": domain,
                    "estimated_minutes": estimate,
                    "actual_minutes": actual,
                }
                for domain, estimate, actual in self.examples
            ],
        }


class LoadProjectPlanningContext:
    def __init__(
        self,
        availability: ScheduleAvailabilityReader,
        history: SimilarTaskRepository,
        *,
        default_days: int,
        round_minutes: int,
        productive_top_count: int,
        breaks: tuple[DailyBreak, ...],
    ) -> None:
        self.availability = availability
        self.history = history
        self.default_days = default_days
        self.round_minutes = round_minutes
        self.productive_top_count = productive_top_count
        self.breaks = breaks

    async def load(
        self,
        user_id: UUID,
        now: datetime,
        time_zone: ZoneInfo,
        deadline: date | None,
        brief: str,
        client_name: str | None,
    ) -> ProjectPlanningContext:
        now = now.astimezone(time_zone)
        today = now.date()
        horizon = today + timedelta(days=MAX_LOOKAHEAD_DAYS - 1)
        default_end = today + timedelta(
            days=min(self.default_days, MAX_LOOKAHEAD_DAYS) - 1
        )
        through = min(horizon, max(today, deadline or default_end))
        end = datetime.combine(through + timedelta(days=1), time.min, time_zone)
        days = (through - today).days + 1
        data = await self.availability.get_availability(user_id, now, end)
        busy = busy_ranges(data.fixed_tasks, data.calendar_events, data.approved_slots)
        busy.extend(break_ranges(data.hours, now, days, self.breaks))
        gaps = free_ranges(data.hours, now, days, busy, self.round_minutes)

        query = search_terms(brief[:2500], "", client_name)
        matches = (
            await self.history.text_search(
                user_id, None, " | ".join(query.split(" | ")[:20]), 12
            )
            if query
            else []
        )
        examples = tuple(
            (task.domain_name, task.estimated_minutes, task.actual_minutes)
            for task in matches
            if task.outcome is SimilarOutcome.DONE and task.actual_minutes > 0
        )[:MAX_HISTORY_EXAMPLES]
        productive = top_productive_hours(
            data.productive_scores, self.productive_top_count
        )
        return ProjectPlanningContext(
            deadline,
            through,
            time_zone,
            tuple(gaps),
            tuple(sorted(productive)),
            data.calendar_synced,
            examples,
        )
