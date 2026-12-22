"""Personal work plus the caller's own share of active group tasks."""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from metanoia_ai.application.ports.briefing_repository import BriefingData
from metanoia_ai.domain.models import TimeRange


@dataclass(frozen=True)
class GroupCommitment:
    task_id: UUID
    title: str
    project: str
    deadline: datetime | None
    minutes: int | None
    fixed: TimeRange | None


class WorkloadRepository(Protocol):
    async def workload(
        self, user_id: UUID, window: TimeRange
    ) -> tuple[BriefingData, tuple[GroupCommitment, ...]] | None: ...
