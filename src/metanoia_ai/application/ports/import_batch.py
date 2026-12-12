"""Read-only import context and client-held draft integrity contracts."""

from datetime import datetime
from typing import Protocol
from uuid import UUID

from metanoia_ai.domain.import_batch import BatchDraft
from metanoia_ai.domain.import_schedule import ImportContext


class ImportContextReader(Protocol):
    async def read(
        self, user_id: UUID, start: datetime, end: datetime, now: datetime
    ) -> ImportContext: ...


class DraftSigner(Protocol):
    def sign(self, user_id: UUID, draft: BatchDraft) -> str: ...

    def verify(
        self, user_id: UUID, draft: BatchDraft, token: str, now: datetime
    ) -> bool: ...
