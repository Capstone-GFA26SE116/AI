"""HMAC integrity for bounded, expiring client-held drafts, separate from JWT."""

import hmac
import json
from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
from uuid import UUID

from metanoia_ai.domain.import_batch import BatchDraft

MAX_DRAFT_BYTES = 16 * 1024 * 1024


def canonical(value: object) -> bytes:
    return json.dumps(
        value, default=str, sort_keys=True, ensure_ascii=True, separators=(",", ":")
    ).encode()


class HmacDraftSigner:
    def __init__(self, secret: str) -> None:
        if len(secret.encode()) < 32:
            raise ValueError("Import signing key requires at least 32 bytes.")
        self.secret = secret.encode()

    def sign(self, user_id: UUID, draft: BatchDraft) -> str:
        content = canonical(
            {"purpose": "import-batch-v2", "user": str(user_id), "draft": asdict(draft)}
        )
        if len(content) > MAX_DRAFT_BYTES:
            raise ValueError("DRAFT_SIZE_LIMIT")
        return hmac.new(self.secret, content, sha256).hexdigest()

    def verify(
        self, user_id: UUID, draft: BatchDraft, token: str, now: datetime
    ) -> bool:
        if draft.expires_at.tzinfo is None or draft.expires_at <= now:
            return False
        try:
            return hmac.compare_digest(self.sign(user_id, draft), token)
        except ValueError:
            return False
