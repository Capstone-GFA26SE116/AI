"""A user's calendar and due work. A deadline never occupies a time slot."""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from metanoia_ai.domain.briefing import ScheduleKind, TodaySchedule
from metanoia_ai.domain.models import TimeRange


@dataclass(frozen=True)
class DeadlineEntry:
    """One open task. For group work the project fields identify the group."""

    task_id: UUID
    title: str
    deadline: datetime
    project_id: UUID
    project_name: str
    is_group: bool = False

    @property
    def key(self) -> tuple[bool, UUID]:
        return self.is_group, self.task_id


@dataclass(frozen=True)
class AgendaContext:
    window: TimeRange
    zone: ZoneInfo
    calendar: TodaySchedule
    deadlines: tuple[DeadlineEntry, ...]

    def split_deadlines(
        self,
    ) -> tuple[dict[int, DeadlineEntry], tuple[DeadlineEntry, ...]]:
        """Link each deadline to its first calendar item in this window, if any.

        Multiple sessions of one task remain distinct calendar items. A task with
        no matching item here may still have a session outside the requested range.
        """
        remaining = {d.key: d for d in self.deadlines}
        linked = {}
        for index, item in enumerate(self.calendar.items):
            if item.kind not in (ScheduleKind.SLOT, ScheduleKind.GROUP):
                continue
            key = (item.kind is ScheduleKind.GROUP, item.task_id)
            if key in remaining:
                linked[index] = remaining.pop(key)
        return linked, tuple(remaining.values())


def deadlines_in_window(
    entries: Iterable[DeadlineEntry], window: TimeRange, zone: ZoneInfo
) -> tuple[DeadlineEntry, ...]:
    """Use the same half-open range as the calendar, including across midnight."""
    due = {
        d.key: replace(d, deadline=d.deadline.astimezone(zone))
        for d in entries
        if window.start <= d.deadline < window.end
    }
    return tuple(sorted(due.values(), key=lambda d: (d.deadline, d.title, d.key)))
