"""Build read-only cross-project context for a bounded period, without an LLM."""

from datetime import datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from metanoia_ai.application.ports.assistant_repository import AssistantRepository
from metanoia_ai.domain.agenda import AgendaContext, deadlines_in_window
from metanoia_ai.domain.briefing import schedule_between
from metanoia_ai.domain.models import TimeRange


class AgendaContextBuilder:
    def __init__(self, repo: AssistantRepository) -> None:
        self.repo = repo

    async def build(
        self, user_id: UUID, window: TimeRange, now: datetime, zone: ZoneInfo
    ) -> AgendaContext:
        rows = await self.repo.schedule(
            user_id, window.start, window.end, include_deadlines=True
        )
        return AgendaContext(
            window=window,
            zone=zone,
            calendar=schedule_between(
                rows.slots, rows.fixed_tasks, rows.events, window, now, zone
            ),
            deadlines=deadlines_in_window(rows.deadlines, window, zone),
        )
