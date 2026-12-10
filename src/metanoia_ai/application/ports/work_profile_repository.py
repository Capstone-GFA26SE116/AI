"""Read-only storage port for the personal work profile."""

from datetime import datetime
from typing import Protocol
from uuid import UUID

from metanoia_ai.domain.free_time import TimeRange
from metanoia_ai.domain.productive_hours import FocusSample
from metanoia_ai.domain.work_profile import (
    DurationExample,
    LearningUpdate,
    WorkDomain,
    WorkSettings,
)


class WorkProfileRepository(Protocol):
    async def settings(self, user_id: UUID) -> WorkSettings | None: ...

    async def domains(
        self, user_id: UUID, since: datetime, until: datetime
    ) -> tuple[WorkDomain, ...]: ...

    async def sessions(
        self, user_id: UUID, since: datetime, until: datetime, domain_id: UUID | None
    ) -> list[tuple[UUID, FocusSample]]: ...

    async def latest_update(
        self, user_id: UUID, domain_id: UUID | None
    ) -> LearningUpdate | None: ...

    async def recent_durations(
        self, user_id: UUID, since: datetime, until: datetime, domain_id: UUID
    ) -> tuple[DurationExample, ...]: ...

    async def rhythm_intervals(
        self, user_id: UUID, since: datetime, until: datetime
    ) -> tuple[TimeRange, ...]: ...
