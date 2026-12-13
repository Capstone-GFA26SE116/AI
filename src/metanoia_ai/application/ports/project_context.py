"""Persistence for project-owned confirmations."""

from typing import Protocol
from uuid import UUID

from metanoia_ai.domain.project_context import ConfirmedFact


class ProjectContextStore(Protocol):
    async def facts(
        self, user_id: UUID, project_id: UUID
    ) -> tuple[ConfirmedFact, ...]: ...

    async def record(
        self, user_id: UUID, conversation_id: UUID, fact: ConfirmedFact
    ) -> None: ...
