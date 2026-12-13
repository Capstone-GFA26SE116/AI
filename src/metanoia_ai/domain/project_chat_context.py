"""Explicit project-memory commands handled by the chat service."""

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

MAX_CONTEXT_ITEMS = 12
MAX_TOPIC_CHARS = 100
MAX_DECISION_CHARS = 400
MAX_DIGEST_CHARS = 1200
MAX_DIGEST_INPUT_CHARS = 12000


class ContextCommand(StrEnum):
    DECISION = "decision"
    SHARE = "share"
    UNSHARE = "unshare"


@dataclass(frozen=True)
class ContextEntry:
    key: str
    label: str
    text: str
    attachment_id: UUID | None = None
    fingerprint: str | None = None


def context_key(kind: str, label: str) -> str:
    return f"{kind}:{' '.join(label.casefold().split())}"


def context_command(text: str) -> tuple[ContextCommand, str] | None:
    head, sep, tail = text.partition(":")
    if head.casefold() in {
        "dùng file này cho cả dự án",
        "share this file with the project",
    }:
        return (ContextCommand.SHARE, "") if not sep else None
    if sep and "=" in tail and head.strip().casefold() in {"chốt", "remember"}:
        return ContextCommand.DECISION, tail.strip()
    if sep and head.strip().casefold() in {"ngừng chia sẻ file", "unshare file"}:
        return ContextCommand.UNSHARE, tail.strip()
    return None
