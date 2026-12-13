"""Project facts explicitly confirmed by the user and transient web answers."""

from dataclasses import dataclass
from enum import StrEnum

CONTEXT_VERSION = "project_context_v1"


class ContextTopic(StrEnum):
    GOAL = "goal"
    SCOPE = "scope"
    REQUIREMENTS = "requirements"
    DEADLINE = "deadline"
    OTHER = "other"


@dataclass(frozen=True)
class ConfirmedFact:
    topic: ContextTopic
    statement: str


@dataclass(frozen=True)
class WebCitation:
    number: int
    url: str


@dataclass(frozen=True)
class ProjectWebAnswer:
    summary: str
    sources: tuple[WebCitation, ...]
