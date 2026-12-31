"""What the project chat (FR-08b-1, FR-08b-2) needs from storage. The database code
implements it."""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Protocol
from uuid import UUID
from zoneinfo import ZoneInfo

from metanoia_ai.application.ports.chat_repository import ChatRole
from metanoia_ai.domain.project_breakdown import ProjectDraft, ProjectNumbers
from metanoia_ai.domain.project_chat_context import ContextEntry
from metanoia_ai.domain.project_discussion import DiscussionNotes

# Project.Status values that mean the project is closed (#28).
CLOSED_PROJECT_STATUSES = frozenset({"Completed", "Archived"})


class ConversationStatus(StrEnum):
    """ChatConversation.Status (DB: Open / Applied / Closed). Values are sent in the API."""

    OPEN = "open"
    APPLIED = "applied"
    CLOSED = "closed"


@dataclass(frozen=True)
class ChatProject:
    """The project being planned, with what the chat needs to know about it."""

    project_id: UUID
    name: str
    description: str | None
    deadline: date | None  # Project.Deadline is a date
    status: str  # as in the DB: Active, OnHold, Completed, Archived
    client_name: str | None  # for masking only
    time_zone: ZoneInfo  # the user's
    # Project.AllowAiDocumentAccess: may the AI read files from the project's
    # library (FR-08b-2, B1)? Uploads in the chat do not need it.
    allow_ai_documents: bool = False

    @property
    def is_closed(self) -> bool:
        return self.status in CLOSED_PROJECT_STATUSES


@dataclass(frozen=True)
class ProjectConversation:
    conversation_id: UUID
    project_id: UUID
    title: str
    status: ConversationStatus
    created_at: datetime


@dataclass(frozen=True)
class SavedProjectDraft:
    """A draft as stored with its AI message, numbers included (#8)."""

    draft: ProjectDraft
    numbers: ProjectNumbers


@dataclass(frozen=True)
class ProjectChatMessage:
    message_id: UUID
    role: ChatRole
    content: str  # user text as written / AI reply
    created_at: datetime
    draft: SavedProjectDraft | None = None  # AI drafts only
    is_applied: bool = False
    notes: DiscussionNotes | None = None  # FR-08b-3: AI discussion answers only
    context_entry: ContextEntry | None = None  # receipt of an explicit command


@dataclass(frozen=True)
class SavedTaskInfo:
    title: str
    deadline: datetime | None
    estimated_minutes: int | None
    status: str


@dataclass(frozen=True)
class ExistingWork:
    """Titles already in the project, newest first (#3, #9)."""

    milestone_titles: tuple[str, ...]
    task_titles: tuple[str, ...]
    task_details: tuple[SavedTaskInfo, ...] = ()


@dataclass(frozen=True)
class RevisionTask:
    task_id: UUID
    title: str
    task_type: str
    status: str
    deadline: datetime | None
    scheduled_until: tuple[datetime, ...]


@dataclass(frozen=True)
class ExistingMilestone:
    """FR-08b-9: a milestone the project already has (a draft may add tasks to it)."""

    milestone_id: UUID
    title: str
    due_date: date | None = None


@dataclass(frozen=True)
class NewMilestone:
    title: str  # Milestone.Name
    due_date: date | None  # Milestone.DueDate
    order_index: int


@dataclass(frozen=True)
class NewSubtask:
    """FR-08b-8: a ToDo SubTask created with its task at Apply."""

    title: str
    estimated_minutes: int
    order_index: int  # 1, 2, … in draft order


@dataclass(frozen=True)
class NewTask:
    """A Flexible ToDo task to create at Apply (#10)."""

    milestone_id: UUID
    title: str
    domain_id: UUID
    deadline: datetime  # 23:59 of the milestone day, user's zone (#16)
    estimated_minutes: int
    ai_estimated_minutes: int | None  # the AI's number; None for user-added (#11)
    subtasks: tuple[NewSubtask, ...] = ()  # FR-08b-8: written with the task


class DocumentSourceType(StrEnum):
    """ProjectDocument.SourceType (DB: File / Link). Only files can be read."""

    FILE = "file"
    LINK = "link"


@dataclass(frozen=True)
class ProjectDocument:
    """A document in the project's library (ProjectDocument row)."""

    document_id: UUID
    project_id: UUID
    name: str  # shown to the user; may have lost its extension (#11)
    source_type: DocumentSourceType
    storage_path: str | None  # files only; gives the extension
    size_bytes: int | None


class AttachmentSource(StrEnum):
    """ChatAttachment.Source (DB: Hub / Upload). Values are sent in the API."""

    HUB = "hub"  # picked from the project's library
    UPLOAD = "upload"  # uploaded straight into the chat


@dataclass(frozen=True)
class NewAttachment:
    """Text read from one attached file, cut to the budget but not masked (#2)."""

    source: AttachmentSource
    document_id: UUID | None  # hub only
    name: str
    extracted_text: str
    is_truncated: bool


@dataclass(frozen=True)
class ChatAttachment:
    attachment_id: UUID
    message_id: UUID  # the user message it came with
    source: AttachmentSource
    document_id: UUID | None  # None for uploads, or once the hub file is deleted
    name: str
    extracted_text: str
    is_truncated: bool
    created_at: datetime


class ProjectChatRepository(Protocol):
    """Storage for project chats. Every call is limited to the given user."""

    def transaction(self) -> AbstractAsyncContextManager[object]:
        """Calls inside run in one DB transaction: all saved, or nothing."""
        ...

    async def get_project(
        self, user_id: UUID, project_id: UUID, lock: bool = False
    ) -> ChatProject | None:
        """The project, or None if missing or not this user's.

        lock=True: lock the project row until the transaction ends (Apply, #22).
        """
        ...

    async def get_conversation(
        self, user_id: UUID, conversation_id: UUID, lock: bool = False
    ) -> ProjectConversation | None:
        """A project chat (Scope Project) of this user, or None.

        Task chats (FR-08a) are never returned. lock=True: lock the chat row.
        """
        ...

    async def list_conversations(
        self, user_id: UUID, project_id: UUID
    ) -> list[ProjectConversation]:
        """The project chats of this project, newest first."""
        ...

    async def create_conversation(
        self, user_id: UUID, project_id: UUID, title: str
    ) -> ProjectConversation:
        """A new project chat (Scope Project, Status Open)."""
        ...

    async def list_messages(
        self, user_id: UUID, conversation_id: UUID
    ) -> list[ProjectChatMessage]:
        """Every message of the chat, oldest first."""
        ...

    async def latest_draft(
        self, user_id: UUID, conversation_id: UUID
    ) -> ProjectChatMessage | None:
        """The newest AI message that has a draft, or None. Checklists are not drafts."""
        ...

    async def add_message(
        self,
        user_id: UUID,
        conversation_id: UUID,
        role: ChatRole,
        content: str,
        draft: SavedProjectDraft | None = None,
        notes: DiscussionNotes | None = None,
        context_entry: ContextEntry | None = None,
    ) -> ProjectChatMessage:
        """At most one structured payload, and only on an AI message."""
        ...

    async def list_project_context(
        self, user_id: UUID, project_id: UUID
    ) -> list[ContextEntry]:
        """Latest confirmed entries across this user's project chats, newest first."""
        ...

    async def get_document(
        self, user_id: UUID, document_id: UUID
    ) -> ProjectDocument | None:
        """A library document of one of this user's projects, or None (AC2)."""
        ...

    async def add_attachment(
        self, user_id: UUID, message_id: UUID, attachment: NewAttachment
    ) -> ChatAttachment:
        """Save one ChatAttachment for a user message of this user's chat."""
        ...

    async def list_attachments(
        self, user_id: UUID, conversation_id: UUID
    ) -> list[ChatAttachment]:
        """Every attachment of the chat, oldest first."""
        ...

    async def active_domains(self) -> dict[UUID, str]:
        """Domains with IsActive, id → name. Domain is shared by every user."""
        ...

    async def get_k_profiles(self, user_id: UUID) -> dict[UUID, tuple[Decimal, int]]:
        """K and sample count from the same profile row, indexed by domain."""
        ...

    async def existing_work(self, user_id: UUID, project_id: UUID) -> ExistingWork:
        """Every milestone and task title of the project, newest first."""
        ...

    async def revision_tasks(
        self, user_id: UUID, project_id: UUID
    ) -> list[RevisionTask]:
        """Read task states and live slot end times for a project revision preview."""
        ...

    async def next_milestone_order(self, user_id: UUID, project_id: UUID) -> int:
        """max(Milestone.OrderIndex) + 1 for the project, 1 when it has none (#27)."""
        ...

    async def list_milestones(
        self, user_id: UUID, project_id: UUID
    ) -> list[ExistingMilestone]:
        """FR-08b-9: the project's milestones, in order."""
        ...

    async def add_milestone(
        self, user_id: UUID, project_id: UUID, milestone: NewMilestone
    ) -> UUID: ...

    async def add_task(self, user_id: UUID, project_id: UUID, task: NewTask) -> UUID:
        """The task and its subtasks (FR-08b-8)."""
        ...

    async def mark_applied(
        self,
        user_id: UUID,
        conversation_id: UUID,
        message_id: UUID,
        task_ids: tuple[UUID, ...] = (),
    ) -> None:
        """Message IsApplied = true and chat Status = Applied (#1)."""
        ...
