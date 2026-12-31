"""FR-08b-1: the user sends a message (usually a client brief) in a project chat;
the AI asks back or answers with a draft of milestones + tasks.

1 message = 1 AI call from the quota, charged only for a valid answer (#12).
The LLM call runs outside any transaction; everything is saved in one at the end.

FR-08b-3: a message in "discuss" mode gets a checklist instead (no plan); it is
charged, logged and saved the same way.

FR-08b-2: a message may carry up to 3 documents (picked from the project's
library, only when the project allows it, or uploaded). Their text is read
before the LLM call; any document problem stops the message before it, so
nothing is charged (#19).
"""

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
from itertools import pairwise
from uuid import UUID
from zoneinfo import ZoneInfo

from metanoia_ai.application.llm_chat import ChatQuota
from metanoia_ai.application.ports.document_source import (
    DocumentNotFoundError,
    DocumentSource,
)
from metanoia_ai.application.ports.project_chat_repository import (
    AttachmentSource,
    ChatAttachment,
    ChatProject,
    ChatRole,
    ConversationStatus,
    DocumentSourceType,
    ExistingWork,
    NewAttachment,
    ProjectChatMessage,
    ProjectChatRepository,
    ProjectConversation,
    ProjectDocument,
    SavedProjectDraft,
)
from metanoia_ai.application.ports.project_context import ProjectContextStore
from metanoia_ai.application.ports.quota_repository import (
    QuotaRepository,
    Subscription,
)
from metanoia_ai.application.project_chat_writer import (
    PLAN_BUTTON,
    UPDATE_PLAN_BUTTON,
    DraftContext,
    ProjectChatLine,
    ProjectChatWriter,
    ProjectReply,
    PromptDocument,
    PromptDomain,
    PromptProject,
)
from metanoia_ai.application.project_planning_context import (
    LoadProjectPlanningContext,
    ProjectPlanningContext,
)
from metanoia_ai.application.project_revision_preview import PreviewProjectRevision
from metanoia_ai.application.reason_writer import LLMCall
from metanoia_ai.application.use_cases.propose_schedule import QuotaExceededError
from metanoia_ai.application.use_cases.send_task_chat_message import (
    AIUnavailableError,
    InvalidMessageError,
    extra_percent,
)
from metanoia_ai.application.use_cases.start_project_chat import (
    ConversationAppliedError,
    ConversationNotFoundError,
    open_project,
)
from metanoia_ai.domain.document_text import (
    DocumentError,
    DocumentErrorCode,
    cut_text,
    extract_text,
    fit_to_budget,
    truncation_warning,
)
from metanoia_ai.domain.memory_text import mask_contact
from metanoia_ai.domain.models import Language
from metanoia_ai.domain.project_breakdown import (
    project_numbers,
    reply_language,
    restore_client_in_notes,
    same_title_key,
)
from metanoia_ai.domain.project_chat_context import (
    MAX_DECISION_CHARS,
    MAX_DIGEST_INPUT_CHARS,
    MAX_TOPIC_CHARS,
    ContextCommand,
    ContextEntry,
    context_command,
    context_key,
)
from metanoia_ai.domain.project_chat_intent import (
    ProjectChatIntent,
    project_chat_intent,
)
from metanoia_ai.domain.project_context import ConfirmedFact
from metanoia_ai.domain.project_discussion import (
    ChatMode,
    DiscussionNotes,
    latest_notes,
    shorten,
)
from metanoia_ai.domain.task_breakdown import ReplyKind


class _LostLastCallError(Exception):
    """Another request used the last call while this one was running."""


class DocumentAccessOffError(Exception):
    """Library documents asked for, but the project does not allow it (AC1). → 409."""


# ChatMessage.Content when the user sends documents without a text (API, FR-08b-2).
DOCUMENTS_ONLY_TEXT = {
    Language.VI: "(Gửi tài liệu)",
    Language.EN: "(Sent documents)",
}


@dataclass(frozen=True)
class DocumentLimits:
    """Config for attached documents (CHAT_DOCUMENT_*); defaults as in config."""

    max_files: int = 3
    max_file_bytes: int = 20 * 1024 * 1024
    max_chars: int = 80_000
    max_pdf_pages: int = 100


DEFAULT_DOCUMENT_LIMITS = DocumentLimits()


@dataclass(frozen=True)
class UploadedFile:
    name: str  # as uploaded; gives the extension (#11)
    data: bytes


@dataclass(frozen=True)
class AttachedDocuments:
    """What a message carries besides its text."""

    document_ids: tuple[UUID, ...] = ()  # from the project's library
    uploads: tuple[UploadedFile, ...] = ()
    auth_header: str = ""  # the user's Authorization header, for the Backend (#18)

    @property
    def count(self) -> int:
        return len(self.document_ids) + len(self.uploads)


NO_DOCUMENTS = AttachedDocuments()


@dataclass(frozen=True)
class ProjectChatTurn:
    conversation_id: UUID
    user_message: ProjectChatMessage
    ai_message: ProjectChatMessage  # its `draft` holds the numbers
    time_zone: ZoneInfo  # the user's, for created_at in the answer
    attachments: tuple[ChatAttachment, ...] = ()  # of the user message


def pick_history(
    messages: Sequence[ProjectChatMessage], recent: int
) -> list[ProjectChatMessage]:
    """The first message (the brief) + the `recent` newest ones, oldest first (#18)."""
    if len(messages) <= recent + 1:
        return list(messages)
    return [messages[0], *messages[-recent:]]


def mask_notes(
    notes: DiscussionNotes | None, client: str | None
) -> DiscussionNotes | None:
    """A checklist as it may go into a prompt: contact details masked (FR-08b-6 AC4)."""
    if notes is None:
        return None

    def masked(lines: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(mask_contact(line, client) for line in lines)

    return replace(
        notes,
        clear=masked(notes.clear),
        missing=masked(notes.missing),
        questions=masked(notes.questions),
        risks=masked(notes.risks),
        project_updates=(),
    )


def check_open(conversation: ProjectConversation) -> None:
    """FR-08b-4: a chat stays open after Apply; only a Closed chat takes no message."""
    if conversation.status is ConversationStatus.CLOSED:
        raise ConversationAppliedError(str(conversation.conversation_id))


@dataclass(frozen=True)
class _Prepared:
    """Everything read before the LLM call."""

    project: ChatProject
    subscription: Subscription
    history: list[ProjectChatMessage]
    domains: dict[UUID, str]
    k_bias: dict[UUID, Decimal]
    sample_counts: dict[UUID, int]
    work: ExistingWork
    library: list[ProjectDocument] = field(default_factory=list)  # asked for, checked
    agreed: DiscussionNotes | None = None  # FR-08b-6: newest checklist of the chat
    earlier: list[ChatAttachment] = field(default_factory=list)  # of this chat
    context: list[ContextEntry] = field(default_factory=list)
    planning: ProjectPlanningContext | None = None
    latest_draft: ProjectChatMessage | None = None
    confirmed: tuple[ConfirmedFact, ...] = ()


class SendProjectChatMessage:
    def __init__(
        self,
        repo: ProjectChatRepository,
        quota_repo: QuotaRepository,
        writer: ProjectChatWriter,
        *,
        initial_k: Decimal,
        history_limit: int,
        max_message_chars: int,
        max_prompt_chars: int,
        existing_titles_limit: int,
        daily_work_hours: float,
        now: Callable[[], datetime],
        document_source: DocumentSource | None = None,
        document_limits: DocumentLimits = DEFAULT_DOCUMENT_LIMITS,
        planning_context: LoadProjectPlanningContext | None = None,
        revision_preview: PreviewProjectRevision | None = None,
        context_store: ProjectContextStore | None = None,
    ) -> None:
        self.repo = repo
        self.quota_repo = quota_repo  # shares the repo's session
        self.writer = writer
        self.initial_k = initial_k
        self.history_limit = history_limit
        self.max_message_chars = max_message_chars
        self.max_prompt_chars = max_prompt_chars
        self.existing_titles_limit = existing_titles_limit
        self.daily_work_hours = daily_work_hours
        self.now = now
        self.quota = ChatQuota(quota_repo, now=now)
        self.documents = document_source
        self.planning_context = planning_context
        self.revision_preview = revision_preview
        self.limits = document_limits
        self.context_store = context_store

    async def execute(
        self,
        user_id: UUID,
        conversation_id: UUID,
        message: str,
        attached: AttachedDocuments = NO_DOCUMENTS,
        mode: ChatMode = ChatMode.PLAN,
    ) -> ProjectChatTurn:
        text = message.strip()
        self._check_input(text, attached, mode)

        # 1-3. Read everything in one short transaction. No LLM yet.
        async with self.repo.transaction():
            prepared = await self._prepare(user_id, conversation_id, attached)
        project = prepared.project
        today = self.now().astimezone(project.time_zone).date()
        command = context_command(text)
        if command:
            kind, _ = command
            if kind is ContextCommand.SHARE:
                if len(attached.uploads) != 1 or attached.document_ids:
                    raise InvalidMessageError(
                        "Attach one uploaded file to share with the project."
                    )
            elif attached.count:
                raise InvalidMessageError(
                    "Send this project context command without files."
                )

        # FR-08b-2: read the new documents (Backend + uploads). Errors stop here.
        new_attachments = await self._read_documents(prepared.library, attached)
        if command:
            return await self._save_context_command(
                user_id,
                conversation_id,
                text,
                command,
                prepared,
                today,
                new_attachments,
            )
        if (
            self.revision_preview is not None
            and mode is ChatMode.DISCUSS
            and not new_attachments
        ):
            async with self.repo.transaction():
                preview = await self.revision_preview.execute(
                    user_id, project, text, self.now()
                )
            if preview is not None:
                return await self._save_turn(
                    user_id,
                    conversation_id,
                    text,
                    ProjectReply(ReplyKind.QUESTION, Language.VI, preview, None),
                    (),
                    prepared,
                    today,
                    (),
                )
        # #35; a message with documents only takes the language of the documents.
        latest = text or "\n".join(a.extracted_text for a in new_attachments)
        brief = self._brief(prepared.history)
        if not latest and not brief:  # FR-08b-4: plan button in an empty chat
            brief = " ".join(t for t in (project.name, project.description) if t)
        language = reply_language(latest, brief)
        intent = project_chat_intent(text)
        if (
            mode is ChatMode.DISCUSS
            and intent is ProjectChatIntent.SCHEDULE
            and not new_attachments
        ):
            reply = self._schedule_guidance(prepared, language)
            return await self._save_turn(
                user_id,
                conversation_id,
                text,
                reply,
                (),
                prepared,
                today,
                new_attachments,
            )
        preliminary = intent is ProjectChatIntent.PRELIMINARY
        if mode is ChatMode.DISCUSS and (
            preliminary or intent is ProjectChatIntent.PLAN
        ):
            mode = ChatMode.PLAN
        if not text and new_attachments:
            text = DOCUMENTS_ONLY_TEXT[language]
        elif not text:  # FR-08b-4: the plan button, without a text
            has_draft = prepared.latest_draft is not None
            text = (UPDATE_PLAN_BUTTON if has_draft else PLAN_BUTTON)[language]
        documents = self._prompt_documents(
            new_attachments, prepared.earlier, project, prepared.context
        )
        if self.planning_context is not None:
            search_brief = " ".join(
                part[:800] for part in (text, brief or "", project.description or "")
            )
            async with self.repo.transaction():
                planning = await self.planning_context.load(
                    user_id,
                    self.now(),
                    project.time_zone,
                    project.deadline,
                    search_brief,
                    project.client_name,
                )
            prepared = replace(prepared, planning=planning)

        # 4. One LLM call (plus a retry), outside any transaction.
        client = project.client_name
        prompt_project = replace(
            self._prompt_project(project, prepared.work, prepared.confirmed),
            confirmed_requirements=tuple(
                mask_contact(f"{entry.label}: {entry.text}", client)
                for entry in prepared.context
                if entry.attachment_id is None
            ),
            planning_context=prepared.planning.as_prompt_data()
            if prepared.planning
            else None,
            preliminary=preliminary,
        )
        domains = self._prompt_domains(prepared.domains, prepared.k_bias)
        masked_text = mask_contact(text, client)
        agreed = mask_notes(prepared.agreed, client)  # FR-08b-6 (AC4)
        history = self._fit_history(
            prepared.history,
            prompt_project,
            domains,
            masked_text,
            client,
            today,
            language,
            mode,
            agreed,
        )
        if mode is ChatMode.DISCUSS:
            result = await self.writer.discuss(
                replace(prompt_project, suggest_updates=True),
                history,
                masked_text,
                today,
                language,
                documents,
            )
        else:
            context = DraftContext(
                domains=prepared.domains,
                project_deadline=project.deadline,
                today=today,
                existing_titles=tuple(
                    mask_contact(t, client) for t in prepared.work.task_titles
                ),
                language=language,
                preliminary=preliminary,
            )
            result = await self.writer.write(
                prompt_project,
                domains,
                history,
                masked_text,
                context,
                documents,
                agreed,
            )
        if result.reply is None:
            async with self.repo.transaction():
                await self.quota.log(prepared.subscription, result.calls, charged=False)
            raise AIUnavailableError(str(conversation_id))

        # 5. Save both messages, charge, log: all or nothing.
        return await self._save_turn(
            user_id,
            conversation_id,
            text,
            result.reply,
            result.calls,
            prepared,
            today,
            new_attachments,
        )

    @staticmethod
    def _schedule_guidance(prepared: _Prepared, language: Language) -> ProjectReply:
        pending = prepared.latest_draft
        vi = language is Language.VI
        if pending is not None and pending.draft is not None and not pending.is_applied:
            if prepared.project.deadline is None and any(
                milestone.deadline is None
                for milestone in pending.draft.draft.milestones
            ):
                text = (
                    "Bản nháp còn thiếu hạn chót. Hãy lưu hạn chót dự án rồi bấm Áp dụng & xếp lịch."
                    if vi
                    else "Save the project deadline, then select Apply & schedule on the draft."
                )
            else:
                text = (
                    "Bạn có thể duyệt bản nháp rồi bấm Áp dụng & xếp lịch để xem các khung giờ đề xuất."
                    if vi
                    else "Review the draft, then select Apply & schedule to see suggested times."
                )
        elif prepared.work.task_titles:
            text = (
                "Mở Schedule & Tasks rồi chọn Auto-schedule để xem gợi ý cho những việc còn cần xếp."
                if vi
                else "Open Schedule & Tasks and select Auto-schedule to see suggestions for work that still needs a slot."
            )
        else:
            text = (
                "Dự án chưa có công việc để xếp. Bạn có thể nhắn “Lên kế hoạch” để tạo bản nháp trước."
                if vi
                else 'There is no work to schedule yet. Send "Plan this project" to create a draft first.'
            )
        return ProjectReply(ReplyKind.QUESTION, language, text, None)

    async def _save_turn(
        self,
        user_id: UUID,
        conversation_id: UUID,
        text: str,
        reply: ProjectReply,
        calls: Sequence[LLMCall],
        prepared: _Prepared,
        today: date,
        new_attachments: Sequence[NewAttachment],
        context_entry: ContextEntry | None = None,
    ) -> ProjectChatTurn:
        try:
            return await self._save(
                user_id,
                conversation_id,
                text,
                self._with_truncation_warnings(reply, new_attachments),
                calls,
                prepared,
                today,
                new_attachments,
                context_entry,
            )
        except (_LostLastCallError, ConversationAppliedError) as error:
            async with self.repo.transaction():
                await self.quota.log(prepared.subscription, calls, charged=False)
            if isinstance(error, ConversationAppliedError):
                raise
            raise QuotaExceededError("plan limit reached") from None

    async def _save_context_command(
        self,
        user_id: UUID,
        conversation_id: UUID,
        text: str,
        command: tuple[ContextCommand, str],
        prepared: _Prepared,
        today: date,
        attachments: Sequence[NewAttachment],
    ) -> ProjectChatTurn:
        kind, payload = command
        calls: Sequence[LLMCall] = ()
        language = reply_language(text, None)
        vi = language is Language.VI
        if kind is ContextCommand.DECISION:
            topic, separator, decision = payload.partition("=")
            topic, decision = topic.strip(), decision.strip()
            if not (
                separator
                and 0 < len(topic) <= MAX_TOPIC_CHARS
                and 0 < len(decision) <= MAX_DECISION_CHARS
            ):
                raise InvalidMessageError(
                    "Use: Chốt: chủ đề = quyết định (or Remember: topic = decision)."
                )
            entry = ContextEntry(context_key("decision", topic), topic, decision)
            reply = (
                f"Đã lưu quyết định cho mục {topic}."
                if vi
                else f"Saved the decision for {topic}."
            )
        elif kind is ContextCommand.UNSHARE:
            if not payload or len(payload) > 255:
                raise InvalidMessageError(
                    "Use: Ngừng chia sẻ file: tên file (or Unshare file: filename)."
                )
            entry = ContextEntry(context_key("file", payload), payload, "")
            reply = (
                f"Đã ngừng dùng chung bản tóm tắt của {payload}."
                if vi
                else f"Stopped sharing the summary of {payload}."
            )
        else:
            attachment = attachments[0]
            client = prepared.project.client_name
            document = PromptDocument(
                mask_contact(attachment.name, client),
                mask_contact(attachment.extracted_text, client),
                attachment.is_truncated,
            )
            key = context_key("file", attachment.name)
            fingerprint = sha256(
                f"digest-v1:{document.is_truncated}:{document.text}".encode()
            ).hexdigest()
            cached = next(
                (
                    entry
                    for entry in prepared.context
                    if entry.key == key and entry.fingerprint == fingerprint
                ),
                None,
            )
            excerpt = len(document.text) > MAX_DIGEST_INPUT_CHARS
            if cached is None:
                result = await self.writer.summarize_document(
                    replace(
                        document,
                        text=cut_text(document.text, MAX_DIGEST_INPUT_CHARS),
                        is_truncated=True,
                    )
                    if excerpt
                    else document
                )
                calls = result.calls
                if result.value is None:
                    async with self.repo.transaction():
                        await self.quota.log(
                            prepared.subscription, calls, charged=False
                        )
                    raise AIUnavailableError(str(conversation_id))
                digest = mask_contact(result.value, client)
            else:
                digest = cached.text
            entry = ContextEntry(
                key,
                attachment.name,
                digest,
                fingerprint=fingerprint,
            )
            reply = (
                f"Đã chia sẻ bản tóm tắt của {attachment.name} cho dự án."
                if vi
                else f"Shared the summary of {attachment.name} with the project."
            )
            if excerpt and not attachment.is_truncated:
                reply += (
                    " File dài nên bản tóm tắt dựa trên phần trích giới hạn."
                    if vi
                    else " The file was long, so the summary is based on an excerpt."
                )
        return await self._save_turn(
            user_id,
            conversation_id,
            text,
            ProjectReply(ReplyKind.QUESTION, language, reply, None),
            calls,
            prepared,
            today,
            attachments,
            entry,
        )

    def _check_input(
        self, text: str, attached: AttachedDocuments, mode: ChatMode = ChatMode.PLAN
    ) -> None:
        # FR-08b-4: the plan button may send no text; a discussion needs one.
        empty_ok = attached.count > 0 or mode is ChatMode.PLAN
        if len(text) > self.max_message_chars or (not text and not empty_ok):
            raise InvalidMessageError(
                f"message must be 1-{self.max_message_chars} characters; "
                "paste the main part of the brief"
            )
        if attached.count > self.limits.max_files:
            raise InvalidMessageError(
                f"at most {self.limits.max_files} documents per message"
            )
        if len(set(attached.document_ids)) != len(attached.document_ids):
            raise InvalidMessageError("the same document was attached twice")

    async def _prepare(
        self, user_id: UUID, conversation_id: UUID, attached: AttachedDocuments
    ) -> _Prepared:
        conversation = await self.repo.get_conversation(user_id, conversation_id)
        if conversation is None:
            raise ConversationNotFoundError(str(conversation_id))
        check_open(conversation)
        project = await open_project(self.repo, user_id, conversation.project_id)
        # FR-08b-2 step 3: library documents are checked before the quota (AC1, AC2).
        library = await self._library_documents(user_id, project, attached)
        subscription = await self.quota.check_paid(user_id, "chat")
        messages = await self.repo.list_messages(user_id, conversation_id)
        command_ids = {
            previous.message_id
            for previous, current in pairwise(messages)
            if current.context_entry is not None and previous.role is ChatRole.USER
        }
        messages = [
            m
            for m in messages
            if m.context_entry is None and m.message_id not in command_ids
        ]
        profiles = await self.repo.get_k_profiles(user_id)
        return _Prepared(
            project=project,
            subscription=subscription,
            history=pick_history(messages, self.history_limit),
            domains=await self.repo.active_domains(),
            k_bias={d: k for d, (k, _) in profiles.items()},
            sample_counts={d: n for d, (_, n) in profiles.items()},
            work=await self.repo.existing_work(user_id, project.project_id),
            library=library,
            earlier=await self.repo.list_attachments(user_id, conversation_id),
            agreed=latest_notes(m.notes for m in messages),
            context=await self.repo.list_project_context(user_id, project.project_id),
            latest_draft=next(
                (m for m in reversed(messages) if m.draft is not None), None
            ),
            confirmed=await self.context_store.facts(user_id, project.project_id)
            if self.context_store
            else (),
        )

    async def _library_documents(
        self, user_id: UUID, project: ChatProject, attached: AttachedDocuments
    ) -> list[ProjectDocument]:
        """The asked library files: this project's, files (not links). AC1, AC2."""
        if not attached.document_ids:
            return []
        if not project.allow_ai_documents:
            raise DocumentAccessOffError(str(project.project_id))
        found = []
        for document_id in attached.document_ids:
            document = await self.repo.get_document(user_id, document_id)
            if (
                document is None
                or document.project_id != project.project_id
                or document.source_type is not DocumentSourceType.FILE
            ):
                raise DocumentNotFoundError(str(document_id))
            size = document.size_bytes
            if size is not None and size > self.limits.max_file_bytes:
                raise DocumentError(DocumentErrorCode.TOO_LARGE, document.name)
            found.append(document)
        return found

    async def _read_documents(
        self, library: list[ProjectDocument], attached: AttachedDocuments
    ) -> list[NewAttachment]:
        """Download (in parallel) and read every new document, then share the
        text budget between them (#13). Any problem raises before the LLM."""
        if not library and not attached.uploads:
            return []
        if library and self.documents is None:
            raise RuntimeError("no DocumentSource wired for library documents")
        source = self.documents
        downloads = (
            await asyncio.gather(
                *(source.download(d.document_id, attached.auth_header) for d in library)
            )
            if library
            else []
        )
        files = [
            (
                AttachmentSource.HUB,
                d.document_id,
                d.name,
                d.storage_path or d.name,
                data,
            )
            for d, data in zip(library, downloads, strict=True)
        ] + [
            (AttachmentSource.UPLOAD, None, f.name, f.name, f.data)
            for f in attached.uploads
        ]
        texts = await asyncio.gather(
            *(
                asyncio.to_thread(
                    extract_text,
                    data,
                    name=name,
                    path=path,
                    max_bytes=self.limits.max_file_bytes,
                    max_pdf_pages=self.limits.max_pdf_pages,
                    enough_chars=self.limits.max_chars,
                )
                for _, _, name, path, data in files
            )
        )
        fitted = fit_to_budget(texts, self.limits.max_chars)
        return [
            NewAttachment(source, document_id, name[:255], f.text, f.is_truncated)
            for (source, document_id, name, _, _), f in zip(files, fitted, strict=True)
        ]

    def _prompt_documents(
        self,
        new: list[NewAttachment],
        earlier: list[ChatAttachment],
        project: ChatProject,
        context: Sequence[ContextEntry] = (),
    ) -> list[PromptDocument]:
        """This message's documents, then earlier ones newest first, until the
        budget is used (#14). Library files are left out once access is off or
        the file was deleted. Names and texts are masked (#15, AC5)."""
        kept = [(a.name, a.extracted_text, a.is_truncated) for a in new]
        shared = {
            entry.key: entry for entry in context if entry.attachment_id is not None
        }
        kept.extend((entry.label, entry.text, False) for entry in shared.values())
        for old in reversed(earlier):
            if (
                old.source is AttachmentSource.UPLOAD
                and context_key("file", old.name) in shared
            ):
                continue
            if old.source is AttachmentSource.HUB and (
                old.document_id is None or not project.allow_ai_documents
            ):
                continue
            kept.append((old.name, old.extracted_text, old.is_truncated))
        documents = []
        left = self.limits.max_chars
        for name, text, truncated in kept:
            if left <= 0:
                break
            if len(text) > left:
                text, truncated = cut_text(text, left), True
            left -= len(text)
            client = project.client_name
            documents.append(
                PromptDocument(
                    mask_contact(name, client), mask_contact(text, client), truncated
                )
            )
        return documents

    @staticmethod
    def _with_truncation_warnings(
        reply: ProjectReply, new: list[NewAttachment]
    ) -> ProjectReply:
        """#17: tell the user which of their new documents were cut."""
        warnings = [
            truncation_warning(a.name, reply.language) for a in new if a.is_truncated
        ]
        if not warnings:
            return reply
        if reply.draft is not None:
            draft = replace(reply.draft, warnings=(*reply.draft.warnings, *warnings))
            return replace(reply, draft=draft)
        return replace(reply, text="\n\n".join([reply.text, *warnings]))

    def _prompt_project(
        self,
        project: ChatProject,
        work: ExistingWork,
        confirmed: tuple[ConfirmedFact, ...] = (),
    ) -> PromptProject:
        """What the LLM may see (#3, #19): masked texts, no client name or contacts."""
        client = project.client_name
        limit = self.existing_titles_limit
        return PromptProject(
            name=mask_contact(project.name, client),
            description=mask_contact(project.description, client)
            if project.description
            else None,
            deadline=project.deadline,
            saved_tasks=tuple(
                {
                    "title": mask_contact(task.title, client),
                    "deadline": task.deadline.astimezone(project.time_zone)
                    .date()
                    .isoformat()
                    if task.deadline is not None
                    else None,
                    "estimated_minutes": task.estimated_minutes,
                    "status": task.status,
                }
                for task in work.task_details[:limit]
            ),
            saved_task_count=len(work.task_details) if work.task_details else None,
            existing_milestones=tuple(
                mask_contact(t, client) for t in work.milestone_titles[:limit]
            ),
            existing_tasks=tuple(
                mask_contact(t, client) for t in work.task_titles[:limit]
            ),
            confirmed=tuple(
                ConfirmedFact(f.topic, mask_contact(f.statement, client))
                for f in confirmed
            ),
        )

    def _prompt_domains(
        self, domains: dict[UUID, str], k_bias: dict[UUID, Decimal]
    ) -> list[PromptDomain]:
        return [
            PromptDomain(
                domain_id, name, extra_percent(k_bias.get(domain_id, self.initial_k))
            )
            for domain_id, name in domains.items()
        ]

    @staticmethod
    def _brief(history: Sequence[ProjectChatMessage]) -> str | None:
        """The first message of the chat when the user wrote it (#18, #35)."""
        if history and history[0].role is ChatRole.USER:
            return history[0].content
        return None

    @staticmethod
    def _line(
        message: ProjectChatMessage, client: str | None, short: bool = False
    ) -> ProjectChatLine:
        """short (FR-08b-6, plan): long AI answers (emails...) leave room for more messages."""
        if message.role is ChatRole.USER:
            return ProjectChatLine("user", mask_contact(message.content, client))
        draft = message.draft.draft.milestones if message.draft else ()
        text = shorten(message.content) if short else message.content
        return ProjectChatLine(
            "assistant", text, draft, mask_notes(message.notes, client)
        )

    def _fit_history(
        self,
        history: list[ProjectChatMessage],
        project: PromptProject,
        domains: list[PromptDomain],
        message: str,
        client: str | None,
        today: date,
        language: Language,
        mode: ChatMode = ChatMode.PLAN,
        agreed: DiscussionNotes | None = None,
    ) -> list[ProjectChatLine]:
        """Keep the brief; drop the oldest of the others until the prompt fits (#18)."""
        short = mode is ChatMode.PLAN
        lines = [self._line(m, client, short) for m in history]
        while len(lines) > 1:
            if mode is ChatMode.DISCUSS:
                prompt = self.writer.render_discuss(
                    project, lines, message, today, language
                )
            else:
                prompt = self.writer.render(
                    project, domains, lines, message, today, language, agreed=agreed
                )
            if len(prompt) <= self.max_prompt_chars:
                break
            del lines[1]  # lines[0] is the brief
        return lines

    async def _save(
        self,
        user_id: UUID,
        conversation_id: UUID,
        text: str,
        reply: ProjectReply,
        calls: Sequence[LLMCall],
        prepared: _Prepared,
        today: date,
        new_attachments: Sequence[NewAttachment] = (),
        context_entry: ContextEntry | None = None,
    ) -> ProjectChatTurn:
        project = prepared.project
        async with self.repo.transaction():
            # Lock the chat: an Apply in another tab meanwhile wins (#5 of the flow).
            conversation = await self.repo.get_conversation(
                user_id, conversation_id, lock=True
            )
            if conversation is None:
                raise ConversationNotFoundError(str(conversation_id))
            check_open(conversation)

            saved_draft = None
            if reply.draft is not None:
                rows = await self.repo.list_milestones(user_id, project.project_id)
                limits = {same_title_key(row.title): row.due_date for row in rows}
                milestones = []
                for milestone in reply.draft.milestones:
                    limit = limits.get(same_title_key(milestone.title))
                    due = min(
                        (
                            d
                            for d in (limit, project.deadline, milestone.deadline)
                            if d is not None
                        ),
                        default=None,
                    )
                    milestones.append(replace(milestone, deadline=due))
                draft = replace(reply.draft, milestones=tuple(milestones))
                deadline = project.deadline or max(
                    (m.deadline for m in draft.milestones if m.deadline is not None),
                    default=None,
                )
                numbers = project_numbers(
                    draft,
                    prepared.k_bias,
                    self.initial_k,
                    project.deadline,
                    today,
                    prepared.subscription.is_free,
                    self.daily_work_hours,
                    reply.language,
                    sample_counts=prepared.sample_counts,
                    available_minutes=prepared.planning.minutes_through(deadline)
                    if prepared.planning is not None and deadline is not None
                    else None,
                )
                if numbers.warning:
                    draft = replace(draft, warnings=(*draft.warnings, numbers.warning))
                draft = restore_client_in_notes(draft, project.client_name)  # #36
                saved_draft = SavedProjectDraft(draft, numbers)
            user_message = await self.repo.add_message(
                user_id,
                conversation_id,
                ChatRole.USER,
                text,  # as written
            )
            attachments = [
                await self.repo.add_attachment(user_id, user_message.message_id, a)
                for a in new_attachments
            ]
            ai_message = await self.repo.add_message(
                user_id,
                conversation_id,
                ChatRole.ASSISTANT,
                reply.text,
                saved_draft,
                reply.notes,
                replace(context_entry, attachment_id=attachments[0].attachment_id)
                if context_entry is not None and attachments
                else context_entry,
            )
            if self.context_store is not None and reply.correction is not None:
                await self.context_store.record(
                    user_id, conversation_id, reply.correction
                )
            if calls and not await self.quota_repo.try_charge(prepared.subscription):
                raise _LostLastCallError
            await self.quota.log(prepared.subscription, calls, charged=True)
        return ProjectChatTurn(
            conversation_id,
            user_message,
            ai_message,
            project.time_zone,
            tuple(attachments),
        )
