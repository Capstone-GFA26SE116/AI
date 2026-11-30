"""FR-08b-3: talk the project through with the AI before planning. Pure rules, no I/O.

The AI answers a discussion message with a reply and a short checklist: what is
clear, what is still missing, and the risks it sees. No milestones, no tasks.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from metanoia_ai.domain.forbidden_terms import has_internal_name
from metanoia_ai.domain.task_breakdown import BadDraftError

MAX_NOTE_LINES = 8  # per list
MAX_NOTE_CHARS = 200  # per line
MAX_REPLY_CHARS = 4000  # FR-08b-5: room for an email or a comparison
HISTORY_AI_TEXT_CHARS = 500  # FR-08b-6: AI texts in the history sent to the plan


class ChatMode(StrEnum):
    """What a project chat message asks for. Values are sent in the API."""

    DISCUSS = "discuss"  # talk it through: a checklist, never a plan
    PLAN = "plan"  # FR-08b-1: a question or a draft (the default)


class ProjectUpdateField(StrEnum):
    SCOPE = "scope"
    DEADLINE = "deadline"


@dataclass(frozen=True)
class ProjectUpdate:
    field: ProjectUpdateField
    value: str
    evidence: str


def checked_project_updates(
    candidates: Iterable[ProjectUpdate], message: str
) -> tuple[ProjectUpdate, ...]:
    """Keep grounded updates without failing the discussion reply."""
    normalized_message = " ".join(message.split())
    updates: dict[ProjectUpdateField, ProjectUpdate] = {}
    for candidate in candidates:
        evidence = " ".join(candidate.evidence.split())
        value = " ".join(candidate.value.split())
        if (
            not evidence
            or len(evidence) > 400
            or evidence not in normalized_message
            or "?" in evidence
            or normalized_message.endswith("?")
            or re.search(
                r"\b(chỉ lần này|chỉ bản nháp này|cho bản nháp|for this draft|just this once)\b",
                evidence,
                re.IGNORECASE,
            )
            or not value
            or len(value) > 300
            or has_internal_name(value)
            or re.search(r"\[(client|email|phone)\]", value)
        ):
            continue
        if candidate.field is ProjectUpdateField.DEADLINE:
            try:
                if date.fromisoformat(value).isoformat() != value:
                    continue
            except ValueError:
                continue
        updates.setdefault(
            candidate.field, ProjectUpdate(candidate.field, value, evidence)
        )
    return tuple(updates.values())


@dataclass(frozen=True)
class DiscussionNotes:
    """The checklist of one discussion answer."""

    clear: tuple[str, ...]  # what the AI understood
    missing: tuple[str, ...]  # unknown AND blocks the plan: deliverables, deadline
    risks: tuple[str, ...]  # what could go wrong
    ready_to_plan: bool  # the AI's hint; the user may plan anyway
    questions: tuple[str, ...] = ()  # worth asking, but the plan can be made without
    project_updates: tuple[ProjectUpdate, ...] = ()


def clean_lines(lines: Iterable[object], name: str) -> tuple[str, ...]:
    """Trimmed, non-empty lines. Too many, too long or internal names → BadDraftError."""
    kept = []
    for line in lines:
        if not isinstance(line, str):
            raise BadDraftError(f"{name}: every line must be text")
        text = " ".join(line.split())
        if not text:
            continue
        if len(text) > MAX_NOTE_CHARS:
            raise BadDraftError(
                f"{name}: a line is longer than {MAX_NOTE_CHARS} characters"
            )
        if has_internal_name(text):
            raise BadDraftError(f"{name}: shows an internal name")
        kept.append(text)
    if len(kept) > MAX_NOTE_LINES:
        raise BadDraftError(f"{name}: more than {MAX_NOTE_LINES} lines")
    return tuple(kept)


def check_notes(
    clear: Iterable[object],
    missing: Iterable[object],
    risks: Iterable[object],
    ready_to_plan: bool,
    questions: Iterable[object] = (),
) -> DiscussionNotes:
    """The checked checklist. Something blocking still missing → not ready (plan #5)."""
    missing_lines = clean_lines(missing, "missing")
    return DiscussionNotes(
        clear=clean_lines(clear, "clear"),
        missing=missing_lines,
        risks=clean_lines(risks, "risks"),
        ready_to_plan=ready_to_plan and not missing_lines,
        questions=clean_lines(questions, "questions"),
    )


def shorten(text: str, limit: int = HISTORY_AI_TEXT_CHARS) -> str:
    """FR-08b-6: the text on one line, cut to `limit` characters with "…"."""
    line = " ".join(text.split())
    if len(line) <= limit:
        return line
    return line[: limit - 1].rstrip() + "…"


def latest_notes(
    notes_newest_last: Iterable[DiscussionNotes | None],
) -> DiscussionNotes | None:
    """FR-08b-6: the newest checklist of the chat (the AI rewrites it in full each time)."""
    found = None
    for notes in notes_newest_last:
        if notes is not None:
            found = notes
    return found
