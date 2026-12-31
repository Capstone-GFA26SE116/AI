"""Wiring: builds the objects each request needs (DB session, use cases)."""

import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal
from functools import cache, partial
from typing import Annotated, Any
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from metanoia_ai.application.assignee_reason_writer import AssigneeReasonWriter
from metanoia_ai.application.chat_writer import ChatWriter
from metanoia_ai.application.import_writer import ImportWriter
from metanoia_ai.application.llm_chat import CheckedLLMCaller
from metanoia_ai.application.ports.account_repository import AccountRepository
from metanoia_ai.application.ports.embedding_client import EmbeddingClient
from metanoia_ai.application.ports.llm_client import LLMClient
from metanoia_ai.application.project_chat_writer import ProjectChatWriter
from metanoia_ai.application.project_planning_context import LoadProjectPlanningContext
from metanoia_ai.application.project_revision_preview import PreviewProjectRevision
from metanoia_ai.application.reason_writer import (
    ReasonWriter,
    SlotReasonWriter,
    TemplateReasonWriter,
)
from metanoia_ai.application.use_cases.analyze_workload import AnalyzeWorkload
from metanoia_ai.application.use_cases.apply_and_schedule import ApplyAndSchedule
from metanoia_ai.application.use_cases.apply_project_breakdown import (
    ApplyProjectBreakdown,
)
from metanoia_ai.application.use_cases.apply_task_breakdown import (
    ApplyTaskBreakdown,
)
from metanoia_ai.application.use_cases.assistant_turn import (
    AssistantSettings,
    AssistantTurn,
    Reshufflers,
)
from metanoia_ai.application.use_cases.embed_pending_memories import (
    EmbedPendingMemories,
)
from metanoia_ai.application.use_cases.find_similar_tasks import (
    FindSimilarTasks,
    SearchMode,
    SimilarTasksResult,
)
from metanoia_ai.application.use_cases.get_analytics_breakdown import (
    GetAnalyticsBreakdown,
)
from metanoia_ai.application.use_cases.get_analytics_overview import (
    AnalyticsSettings,
    GetAnalyticsOverview,
)
from metanoia_ai.application.use_cases.get_daily_briefing import (
    BriefingSettings,
    GetDailyBriefing,
    SimilarFinder,
)
from metanoia_ai.application.use_cases.get_productive_hours import GetProductiveHours
from metanoia_ai.application.use_cases.get_project_chat import GetProjectChat
from metanoia_ai.application.use_cases.get_task_chat import GetTaskChat
from metanoia_ai.application.use_cases.get_work_profile import GetWorkProfile
from metanoia_ai.application.use_cases.group_chat import GroupChat
from metanoia_ai.application.use_cases.import_batch import ImportBatch
from metanoia_ai.application.use_cases.import_excel_plan import ImportExcelPlan
from metanoia_ai.application.use_cases.import_projects import ImportProjects
from metanoia_ai.application.use_cases.list_chat_history import ListChatHistory
from metanoia_ai.application.use_cases.plan_overrun import (
    OverrunSettings,
    PlanOverrun,
)
from metanoia_ai.application.use_cases.preview_project_import import (
    PreviewProjectImport,
)
from metanoia_ai.application.use_cases.propose_schedule import ProposeSchedule
from metanoia_ai.application.use_cases.recompute_productive_hours import (
    RecomputeProductiveHours,
)
from metanoia_ai.application.use_cases.record_task_completion import (
    RecordTaskCompletion,
)
from metanoia_ai.application.use_cases.reshuffle import (
    CatchUp,
    InsertBlock,
    PostponeSlot,
    ReshuffleSettings,
)
from metanoia_ai.application.use_cases.review_schedule import ReviewSchedule
from metanoia_ai.application.use_cases.save_task_memory import SaveTaskMemory
from metanoia_ai.application.use_cases.send_project_chat_message import (
    DocumentLimits,
    SendProjectChatMessage,
)
from metanoia_ai.application.use_cases.send_task_chat_message import (
    SendTaskChatMessage,
)
from metanoia_ai.application.use_cases.set_onboarding_hours import SetOnboardingHours
from metanoia_ai.application.use_cases.start_project_chat import (
    ListProjectChats,
    StartProjectChat,
)
from metanoia_ai.application.use_cases.suggest_group_assignee import (
    SuggestGroupAssignee,
)
from metanoia_ai.application.use_cases.suggest_group_slots import (
    GroupSlotSettings,
    SuggestGroupSlots,
)
from metanoia_ai.config import MissingLlmSettingError, Settings, get_settings
from metanoia_ai.domain.analytics import AnalyticsRange
from metanoia_ai.domain.briefing import BiasRule
from metanoia_ai.domain.excel_plan import PlanRows
from metanoia_ai.domain.local_router import LocalRouter, LocalSettings, load_examples
from metanoia_ai.domain.models import Language
from metanoia_ai.domain.project_breakdown import ProjectLimits
from metanoia_ai.domain.task_breakdown import DraftLimits
from metanoia_ai.infrastructure.backend.document_client import BackendDocumentClient
from metanoia_ai.infrastructure.backend.reader_client import BackendReaderClient
from metanoia_ai.infrastructure.db.account_repository import SqlAccountRepository
from metanoia_ai.infrastructure.db.analytics_repository import SqlAnalyticsRepository
from metanoia_ai.infrastructure.db.assistant_repository import SqlAssistantRepository
from metanoia_ai.infrastructure.db.briefing_repository import SqlBriefingRepository
from metanoia_ai.infrastructure.db.chat_history_repository import (
    SqlChatHistoryRepository,
)
from metanoia_ai.infrastructure.db.chat_repository import SqlChatRepository
from metanoia_ai.infrastructure.db.excel_plan_repository import SqlExcelPlanRepository
from metanoia_ai.infrastructure.db.group_assignee_repository import (
    SqlGroupAssigneeRepository,
)
from metanoia_ai.infrastructure.db.group_chat_repository import SqlGroupChatRepository
from metanoia_ai.infrastructure.db.group_slot_repository import SqlGroupSlotRepository
from metanoia_ai.infrastructure.db.learning_repository import SqlLearningRepository
from metanoia_ai.infrastructure.db.memory_repository import SqlMemoryRepository
from metanoia_ai.infrastructure.db.overrun_repository import SqlOverrunRepository
from metanoia_ai.infrastructure.db.productive_hours_repository import (
    SqlProductiveHoursRepository,
)
from metanoia_ai.infrastructure.db.project_chat_repository import (
    SqlProjectChatRepository,
)
from metanoia_ai.infrastructure.db.project_context_repository import (
    SqlProjectContextStore,
)
from metanoia_ai.infrastructure.db.project_import_repository import (
    SqlProjectImportRepository,
)
from metanoia_ai.infrastructure.db.quota_repository import SqlQuotaRepository
from metanoia_ai.infrastructure.db.reshuffle_repository import SqlReshuffleRepository
from metanoia_ai.infrastructure.db.schedule_repository import SqlScheduleRepository
from metanoia_ai.infrastructure.db.similar_task_repository import (
    SqlSimilarTaskRepository,
)
from metanoia_ai.infrastructure.db.work_profile_repository import (
    SqlWorkProfileRepository,
)
from metanoia_ai.infrastructure.db.workload_repository import SqlWorkloadRepository
from metanoia_ai.infrastructure.files.excel_plan import read_plan
from metanoia_ai.infrastructure.llm.fallback_client import FallbackLLMClient
from metanoia_ai.infrastructure.llm.gemini_client import (
    DEFAULT_TIMEOUT_SECONDS,
    GeminiClient,
)
from metanoia_ai.infrastructure.llm.gemini_embedding_client import (
    GeminiEmbeddingClient,
)
from metanoia_ai.infrastructure.llm.openai_compatible_client import (
    OpenAICompatibleClient,
)
from metanoia_ai.prompts import load_data

logger = logging.getLogger(__name__)

# Background job of one memory: (user id, memory id). Never raises.
EmbedMemory = Callable[[UUID, UUID], Awaitable[None]]


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """One DB session per request, closed when the request ends."""
    async with request.app.state.session_factory() as session:
        yield session


def get_account_repository(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> AccountRepository:
    """Checks that the token's user still has an account (plans/auth-active-user.md)."""
    return SqlAccountRepository(session)


def get_record_task_completion(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> RecordTaskCompletion:
    """FR-17 use case on the real database, with values from config."""
    return RecordTaskCompletion(
        SqlLearningRepository(session),
        alpha=settings.kbias_alpha,
        initial_k=settings.kbias_initial,
        outlier_ratio=settings.kbias_outlier_ratio,
    )


def with_fallback(
    settings: Settings,
    primary: LLMClient,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> LLMClient:
    """Gemini alone, or Gemini then the second provider when FALLBACK_LLM_* are set."""
    fallback = settings.fallback_llm()
    if fallback is None:
        return primary
    secondary = OpenAICompatibleClient(
        fallback.base_url, fallback.api_key, fallback.model, timeout_seconds
    )
    return FallbackLLMClient(primary, secondary)


def get_llm_client(
    request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> LLMClient:
    """One Gemini client for the whole app, made on first use.

    Missing LLM settings fail here (MissingLlmSettingError), not at startup,
    so features without the LLM keep working.
    """
    client = getattr(request.app.state, "llm_client", None)
    if client is None:
        llm = settings.llm_config()
        client = with_fallback(settings, GeminiClient(llm.api_key, llm.model))
        request.app.state.llm_client = client
    return client


def get_propose_schedule(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    llm_client: Annotated[LLMClient, Depends(get_llm_client)],
) -> ProposeSchedule:
    """FR-10 use case on the real database, with values from config.
    FR-10g: reasons by code (default, no AI call) or by Gemini."""
    return ProposeSchedule(
        SqlScheduleRepository(session),
        SqlQuotaRepository(session),  # same session → same transaction
        schedule_reason_writer(settings, llm_client),
        initial_k=Decimal(str(settings.kbias_initial)),
        window_days=settings.schedule_window_days,
        min_chunk_minutes=settings.schedule_min_chunk_minutes,
        round_minutes=settings.schedule_round_minutes,
        top_productive_hours=settings.schedule_top_productive_hours,
        clock=lambda: datetime.now(UTC),
        breaks=settings.lunch_breaks(),
        spread=settings.schedule_spread,
        engine=settings.schedule_engine,
        max_block_minutes=settings.schedule_max_block_minutes,
        work_profile=SqlWorkProfileRepository(session),
        productive_learning_plans=settings.productive_learning_plans,
        min_focus_session_minutes=settings.productive_min_session_minutes,
    )


def get_suggest_group_assignee(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    llm_client: Annotated[LLMClient, Depends(get_llm_client)],
) -> SuggestGroupAssignee:
    """FR-23 use case on the real database and Gemini, with values from config."""
    llm = settings.llm_config()
    return SuggestGroupAssignee(
        SqlGroupAssigneeRepository(session),
        SqlScheduleRepository(session),
        SqlQuotaRepository(session),  # same session → same transaction
        AssigneeReasonWriter(
            llm_client,
            max_retries=llm.max_retries,
            input_price_per_1m=llm.input_price_per_1m,
            output_price_per_1m=llm.output_price_per_1m,
        ),
        initial_k=Decimal(str(settings.kbias_initial)),
        window_days=settings.assignee_window_days,
        max_candidates=settings.assignee_max_candidates,
        reason_count=settings.assignee_reason_count,
        clock=lambda: datetime.now(UTC),
        breaks=settings.lunch_breaks(),
    )


def get_suggest_group_slots(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> SuggestGroupSlots:
    """FR-25 use case on the real database. Reads only; no LLM, same planner config as FR-10."""
    return SuggestGroupSlots(
        SqlGroupSlotRepository(session),
        SqlScheduleRepository(session),
        GroupSlotSettings(
            window_days=settings.schedule_window_days,
            min_chunk_minutes=settings.schedule_min_chunk_minutes,
            round_minutes=settings.schedule_round_minutes,
            top_productive_hours=settings.schedule_top_productive_hours,
            breaks=tuple(settings.lunch_breaks()),
            spread=settings.schedule_spread,
            max_block_minutes=settings.schedule_max_block_minutes or None,
        ),
        clock=lambda: datetime.now(UTC),
    )


def schedule_reason_writer(
    settings: Settings, llm_client: LLMClient
) -> SlotReasonWriter:
    """FR-10g: SCHEDULE_REASONS=template (default) writes reasons by code."""
    if settings.schedule_reasons == "template":
        return TemplateReasonWriter()
    llm = settings.llm_config()
    return ReasonWriter(
        llm_client,
        max_retries=llm.max_retries,
        input_price_per_1m=llm.input_price_per_1m,
        output_price_per_1m=llm.output_price_per_1m,
    )


def get_plan_overrun(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> PlanOverrun:
    """FR-16b use case on the real database. Reads only; no LLM."""
    return PlanOverrun(
        SqlOverrunRepository(session),
        OverrunSettings(
            round_minutes=settings.schedule_round_minutes,
            window_days=settings.schedule_window_days,
            breaks=settings.lunch_breaks(),
        ),
        now=lambda: datetime.now(UTC),
    )


def reshuffle_settings(settings: Settings) -> ReshuffleSettings:
    return ReshuffleSettings(
        round_minutes=settings.schedule_round_minutes,
        window_days=settings.schedule_window_days,
        breaks=settings.lunch_breaks(),
        max_block_minutes=settings.insert_block_max_minutes,
        look_back_days=settings.catch_up_look_back_days,
    )


def get_insert_block(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> InsertBlock:
    """FR-22d M3 / M4 on the real database. Reads only; no LLM."""
    return InsertBlock(
        SqlReshuffleRepository(session),
        reshuffle_settings(settings),
        now=lambda: datetime.now(UTC),
    )


def get_postpone_slot(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> PostponeSlot:
    """FR-22d M7 on the real database. Reads only; no LLM."""
    return PostponeSlot(
        SqlReshuffleRepository(session),
        reshuffle_settings(settings),
        now=lambda: datetime.now(UTC),
    )


def get_catch_up(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> CatchUp:
    """FR-22d M10 on the real database. Reads only; no LLM."""
    return CatchUp(
        SqlReshuffleRepository(session),
        reshuffle_settings(settings),
        now=lambda: datetime.now(UTC),
    )


def get_save_task_memory(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> SaveTaskMemory:
    """FR-19: save the memory row. Works without embedding settings (plan #19)."""
    return SaveTaskMemory(
        SqlMemoryRepository(session),
        model=settings.embedding_model,
        max_chars=settings.memory_text_max_chars,
    )


def get_embedding_client(app_state: Any, settings: Settings) -> EmbeddingClient:
    """One Gemini embedding client for the whole app, made on first use.

    Missing settings raise MissingLlmSettingError (names only, never values).
    """
    client = getattr(app_state, "embedding_client", None)
    if client is None:
        config = settings.embedding_config()
        client = GeminiEmbeddingClient(
            config.api_key, config.model, dimensions=config.dimensions
        )
        app_state.embedding_client = client
    return client


def build_embedder(
    session: AsyncSession, settings: Settings, client: EmbeddingClient
) -> EmbedPendingMemories:
    config = settings.embedding_config()
    return EmbedPendingMemories(
        SqlMemoryRepository(session),
        SqlQuotaRepository(session),  # same session, its own short transactions
        client,
        dimensions=config.dimensions,
        price_per_1m=config.price_per_1m,
        now=lambda: datetime.now(UTC),
    )


async def embed_memory(
    app_state: Any, settings: Settings, user_id: UUID, memory_id: UUID
) -> None:
    """Background job after a request. Opens its own session (plan #17); never raises."""
    try:
        client = get_embedding_client(app_state, settings)
        async with app_state.session_factory() as session:
            await build_embedder(session, settings, client).embed_one(
                user_id, memory_id
            )
    except MissingLlmSettingError as error:
        logger.warning("Missing %s: memory %s stays Pending", error, memory_id)
    except Exception:
        logger.exception("Embedding memory %s failed", memory_id)


async def embed_waiting_memories(app_state: Any, settings: Settings) -> None:
    """Startup scan (plan #20): embed Pending/Failed rows. Never raises."""
    try:
        client = get_embedding_client(app_state, settings)
        async with app_state.session_factory() as session:
            outcomes = await build_embedder(session, settings, client).embed_waiting()
        logger.info("Startup memory scan: %d rows handled", len(outcomes))
    except MissingLlmSettingError as error:
        logger.warning("Missing %s: startup memory scan skipped", error)
    except Exception:
        logger.exception("Startup memory scan failed")


def get_memory_embedder(
    request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> EmbedMemory:
    """The background job, bound to this app (not to the request's session)."""
    return partial(embed_memory, request.app.state, settings)


def optional_embedding_client(
    app_state: Any, settings: Settings
) -> EmbeddingClient | None:
    """The embedding client, or None without embedding settings (FR-09 plan #6)."""
    try:
        return get_embedding_client(app_state, settings)
    except MissingLlmSettingError as error:
        logger.warning("Missing %s: similar task search uses text only", error)
        return None


def get_find_similar_tasks(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FindSimilarTasks:
    """FR-09 use case. Without embedding settings it searches text only (plan #6)."""
    client = optional_embedding_client(request.app.state, settings)
    return build_find_similar_tasks(session, settings, client)


def build_find_similar_tasks(
    session: AsyncSession, settings: Settings, client: EmbeddingClient | None
) -> FindSimilarTasks:
    return FindSimilarTasks(
        SqlSimilarTaskRepository(session),
        SqlQuotaRepository(session),  # same session, its own short transaction
        client,
        dimensions=settings.embedding_dimensions,
        price_per_1m=settings.embedding_price_per_1m,
        min_similarity=settings.similar_min_similarity,
        rrf_k=settings.similar_rrf_k,
        branch_limit=settings.similar_branch_limit,
        embed_timeout_seconds=settings.similar_embed_timeout_seconds,
        now=lambda: datetime.now(UTC),
    )


def ai_draft_limits(settings: Settings) -> DraftLimits:
    """Plan #9: what an AI draft may contain."""
    return DraftLimits(
        min_subtasks=settings.breakdown_min_subtasks,
        max_subtasks=settings.breakdown_max_subtasks,
        min_minutes=settings.breakdown_min_minutes,
        max_minutes=settings.breakdown_max_minutes,
    )


def manual_draft_limits(settings: Settings) -> DraftLimits:
    """Plan #19: a list edited by hand at Apply may be looser (1 subtask, 1 minute)."""
    return DraftLimits(
        min_subtasks=1,
        max_subtasks=settings.breakdown_max_subtasks,
        min_minutes=1,
        max_minutes=settings.breakdown_manual_max_minutes,
    )


def get_chat_llm_client(
    request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> LLMClient:
    """Gemini for the task chat: same model, longer wait than FR-10 (plan #31)."""
    client = getattr(request.app.state, "chat_llm_client", None)
    if client is None:
        llm = settings.llm_config()
        client = with_fallback(
            settings,
            GeminiClient(
                llm.api_key,
                llm.model,
                timeout_seconds=settings.chat_llm_timeout_seconds,
            ),
            settings.chat_llm_timeout_seconds,
        )
        request.app.state.chat_llm_client = client
    return client


def get_send_task_chat_message(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    llm_client: Annotated[LLMClient, Depends(get_chat_llm_client)],
    find_similar: Annotated[FindSimilarTasks, Depends(get_find_similar_tasks)],
) -> SendTaskChatMessage:
    """FR-08a: one chat message → Gemini. Shares the request's session."""
    llm = settings.llm_config()
    return SendTaskChatMessage(
        SqlChatRepository(session),
        SqlQuotaRepository(session),
        ChatWriter(
            llm_client,
            limits=ai_draft_limits(settings),
            max_retries=llm.max_retries,
            input_price_per_1m=llm.input_price_per_1m,
            output_price_per_1m=llm.output_price_per_1m,
        ),
        find_similar,
        initial_k=Decimal(str(settings.kbias_initial)),
        history_limit=settings.chat_history_limit,
        max_message_chars=settings.chat_message_max_chars,
        similar_limit=settings.similar_default_limit,
        warning_ratio=settings.breakdown_warning_ratio,
        now=lambda: datetime.now(UTC),
    )


def get_task_chat(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> GetTaskChat:
    return GetTaskChat(SqlChatRepository(session))


def get_apply_task_breakdown(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ApplyTaskBreakdown:
    return ApplyTaskBreakdown(SqlChatRepository(session), manual_draft_limits(settings))


# --- project chat (FR-08b-1) ---


def project_limits(settings: Settings, *, manual: bool) -> ProjectLimits:
    """#7 for AI drafts; #21 (more minutes allowed) for edits at Apply."""
    return ProjectLimits(
        max_milestones=settings.project_max_milestones,
        max_tasks_per_milestone=settings.project_max_tasks_per_milestone,
        max_tasks=settings.project_max_tasks,
        min_minutes=settings.project_manual_min_minutes
        if manual
        else settings.project_task_min_minutes,
        max_minutes=settings.project_manual_max_minutes
        if manual
        else settings.project_task_max_minutes,
        max_milestone_title_chars=settings.project_milestone_title_max_chars,
    )


def get_project_chat_llm_client(
    request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> LLMClient:
    """Gemini for the project chat: same model, longer wait for big drafts (#23)."""
    client = getattr(request.app.state, "project_chat_llm_client", None)
    if client is None:
        llm = settings.llm_config()
        client = with_fallback(
            settings,
            GeminiClient(
                llm.api_key,
                llm.model,
                timeout_seconds=settings.chat_project_llm_timeout_seconds,
            ),
            settings.chat_project_llm_timeout_seconds,
        )
        request.app.state.project_chat_llm_client = client
    return client


def get_start_project_chat(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> StartProjectChat:
    return StartProjectChat(
        SqlProjectChatRepository(session), now=lambda: datetime.now(UTC)
    )


def get_list_chat_history(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ListChatHistory:
    """Chat history page: read only, no LLM (plans/chat-history.md)."""
    return ListChatHistory(SqlChatHistoryRepository(session))


def get_list_project_chats(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ListProjectChats:
    return ListProjectChats(SqlProjectChatRepository(session))


def get_group_chat(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    llm_client: Annotated[LLMClient, Depends(get_project_chat_llm_client)],
) -> GroupChat:
    """FR-24: the Leader's plan chat in a work group, same writer as the project chat."""
    llm = settings.llm_config()
    return GroupChat(
        SqlGroupChatRepository(session),
        SqlGroupAssigneeRepository(session),
        SqlScheduleRepository(session),
        SqlQuotaRepository(session),  # same session → same transaction
        ProjectChatWriter(
            llm_client,
            limits=project_limits(settings, manual=False),
            max_retries=settings.chat_project_max_retries,
            input_price_per_1m=llm.input_price_per_1m,
            output_price_per_1m=llm.output_price_per_1m,
            retry_budget_seconds=settings.chat_project_retry_budget_seconds,
        ),
        initial_k=Decimal(str(settings.kbias_initial)),
        history_limit=settings.chat_project_history_limit,
        max_message_chars=settings.chat_project_message_max_chars,
        existing_titles_limit=settings.chat_project_existing_titles_limit,
        daily_work_hours=settings.chat_daily_work_hours,
        window_days=settings.assignee_window_days,
        max_candidates=settings.assignee_max_candidates,
        now=lambda: datetime.now(UTC),
        breaks=settings.lunch_breaks(),
    )


def get_send_project_chat_message(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    llm_client: Annotated[LLMClient, Depends(get_project_chat_llm_client)],
) -> SendProjectChatMessage:
    """FR-08b-1: one chat message → Gemini. Shares the request's session.
    FR-08b-2: library files come from the Backend with the user's token."""
    llm = settings.llm_config()
    return SendProjectChatMessage(
        SqlProjectChatRepository(session),
        SqlQuotaRepository(session),
        ProjectChatWriter(
            llm_client,
            limits=project_limits(settings, manual=False),
            max_retries=settings.chat_project_max_retries,
            input_price_per_1m=llm.input_price_per_1m,
            output_price_per_1m=llm.output_price_per_1m,
            retry_budget_seconds=settings.chat_project_retry_budget_seconds,
        ),
        initial_k=Decimal(str(settings.kbias_initial)),
        history_limit=settings.chat_project_history_limit,
        max_message_chars=settings.chat_project_message_max_chars,
        max_prompt_chars=settings.chat_project_prompt_max_chars,
        existing_titles_limit=settings.chat_project_existing_titles_limit,
        daily_work_hours=settings.chat_daily_work_hours,
        now=lambda: datetime.now(UTC),
        document_source=BackendDocumentClient(
            settings.backend_base_url,
            timeout_seconds=settings.backend_download_timeout_seconds,
            max_bytes=settings.chat_document_max_file_bytes,
        ),
        document_limits=document_limits(settings),
        planning_context=LoadProjectPlanningContext(
            SqlScheduleRepository(session),
            SqlSimilarTaskRepository(session),
            default_days=settings.schedule_window_days,
            round_minutes=settings.schedule_round_minutes,
            productive_top_count=settings.schedule_top_productive_hours,
            breaks=settings.lunch_breaks(),
        ),
        revision_preview=PreviewProjectRevision(
            SqlProjectChatRepository(session),
            SqlReshuffleRepository(session),
            reshuffle_settings(settings),
        ),
        context_store=SqlProjectContextStore(session),
    )


def document_limits(settings: Settings) -> DocumentLimits:
    """FR-08b-2 config for attached documents."""
    return DocumentLimits(
        max_files=settings.chat_document_max_files,
        max_file_bytes=settings.chat_document_max_file_bytes,
        max_chars=settings.chat_document_max_chars,
        max_pdf_pages=settings.chat_document_max_pdf_pages,
    )


def get_get_project_chat(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> GetProjectChat:
    return GetProjectChat(SqlProjectChatRepository(session))


def get_apply_project_breakdown(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ApplyProjectBreakdown:
    return ApplyProjectBreakdown(
        SqlProjectChatRepository(session),
        project_limits(settings, manual=True),
        now=lambda: datetime.now(UTC),
    )


# --- productive hours (FR-18) ---


def get_apply_and_schedule(
    apply: Annotated[ApplyProjectBreakdown, Depends(get_apply_project_breakdown)],
    scheduler: Annotated[ProposeSchedule, Depends(get_propose_schedule)],
) -> ApplyAndSchedule:
    """FR-08b-7: Apply, then FR-10 for the new tasks. Same session, one after the other."""
    return ApplyAndSchedule(apply, scheduler)


def get_recompute_productive_hours(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> RecomputeProductiveHours:
    return RecomputeProductiveHours(
        SqlProductiveHoursRepository(session),
        prior_weight=Decimal(str(settings.productive_prior_weight)),
        min_session_minutes=settings.productive_min_session_minutes,
        window_days=settings.productive_hours_window_days,
        learning_plans=settings.productive_learning_plans,
        now=lambda: datetime.now(UTC),
    )


def get_set_onboarding_hours(
    recompute: Annotated[
        RecomputeProductiveHours, Depends(get_recompute_productive_hours)
    ],
    settings: Annotated[Settings, Depends(get_settings)],
) -> SetOnboardingHours:
    return SetOnboardingHours(
        recompute,
        selected_score=Decimal(str(settings.onboarding_selected_score)),
        unselected_score=Decimal(str(settings.onboarding_unselected_score)),
        top_count=settings.schedule_top_productive_hours,
    )


def get_get_productive_hours(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> GetProductiveHours:
    # Same count as FR-10, so top_hours = the hours the schedule prefers (AC6).
    return GetProductiveHours(
        SqlProductiveHoursRepository(session),
        top_count=settings.schedule_top_productive_hours,
    )


def get_work_profile_use_case(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    productive_hours: Annotated[GetProductiveHours, Depends(get_get_productive_hours)],
) -> GetWorkProfile:
    return GetWorkProfile(
        SqlWorkProfileRepository(session),
        productive_hours,
        SqlQuotaRepository(session),
        now=lambda: datetime.now(UTC),
        breaks=settings.lunch_breaks(),
        min_session_minutes=settings.productive_min_session_minutes,
        initial_k=Decimal(str(settings.kbias_initial)),
    )


# --- daily briefing (FR-12) ---


def get_similar_finder(
    request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> SimilarFinder:
    """FR-09 search for one task, on its own DB session.

    One AsyncSession cannot run two queries at once, so each parallel search
    gets a session of its own (plan #12). Closed even when the search is cancelled.
    """
    app_state = request.app.state
    client = optional_embedding_client(app_state, settings)

    async def find(user_id: UUID, task_id: UUID) -> SimilarTasksResult:
        async with app_state.session_factory() as session:
            use_case = build_find_similar_tasks(session, settings, client)
            return await use_case.execute(
                user_id, task_id, settings.similar_default_limit
            )

    return find


def briefing_settings(settings: Settings) -> BriefingSettings:
    return BriefingSettings(
        initial_k=Decimal(str(settings.kbias_initial)),
        top_count=settings.briefing_top_count,
        risk_window_days=settings.briefing_risk_window_days,
        at_risk_limit=settings.briefing_at_risk_limit,
        bias_rule=BiasRule(
            min_k=Decimal(str(settings.briefing_bias_min_k)),
            min_samples=settings.briefing_bias_min_samples,
        ),
        similar_min_count=settings.briefing_similar_min_count,
        similar_min_ratio=settings.briefing_similar_min_ratio,
        similar_timeout_seconds=settings.briefing_similar_timeout_seconds,
        productive_top_hours=settings.briefing_productive_top_hours,
        round_minutes=settings.schedule_round_minutes,
    )


def get_get_daily_briefing(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    find_similar: Annotated[SimilarFinder, Depends(get_similar_finder)],
) -> GetDailyBriefing:
    """FR-12: no LLM, no quota. Reads on the request's session (read-only)."""
    return GetDailyBriefing(
        SqlBriefingRepository(session),
        find_similar,
        briefing_settings(settings),
        now=lambda: datetime.now(UTC),
    )


# --- personal analytics (FR-20) ---


def analytics_settings(settings: Settings) -> AnalyticsSettings:
    return AnalyticsSettings(
        bias_min_samples=settings.analytics_bias_min_samples,
        bias_confident_samples=settings.analytics_bias_confident_samples,
        bias_neutral_band=Decimal(str(settings.analytics_bias_neutral_band)),
        project_insight_min_percent=settings.analytics_project_insight_min_percent,
        project_insight_min_tasks=settings.analytics_project_insight_min_tasks,
        insight_limit=settings.analytics_insight_limit,
    )


def get_get_analytics_overview(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> GetAnalyticsOverview:
    """FR-20: no LLM, no quota, read-only."""
    return GetAnalyticsOverview(
        SqlAnalyticsRepository(session),
        analytics_settings(settings),
        now=lambda: datetime.now(UTC),
    )


def get_get_analytics_breakdown(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> GetAnalyticsBreakdown:
    """FR-20: no LLM, no quota, read-only."""
    return GetAnalyticsBreakdown(
        SqlAnalyticsRepository(session), now=lambda: datetime.now(UTC)
    )


# --- voice assistant, phase 1 (FR-22) ---


def get_assistant_llm_client(
    request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> LLMClient:
    """Gemini for picking a tool: same model, short wait, no retry (plan §5)."""
    client = getattr(request.app.state, "assistant_llm_client", None)
    if client is None:
        llm = settings.llm_config()
        client = with_fallback(
            settings,
            GeminiClient(
                llm.api_key,
                llm.model,
                timeout_seconds=settings.assistant_llm_timeout_seconds,
            ),
            settings.assistant_llm_timeout_seconds,
        )
        request.app.state.assistant_llm_client = client
    return client


async def _no_similar_search(user_id: UUID, task_id: UUID) -> SimilarTasksResult:
    """The briefing read by voice skips FR-09 (no embedding, faster; plan §5 #4)."""
    return SimilarTasksResult(task_id, SearchMode.NONE, ZoneInfo("UTC"))


def assistant_settings(settings: Settings) -> AssistantSettings:
    local = None
    if settings.assistant_local_router:
        local = LocalSettings(
            min_score=settings.assistant_local_min_score,
            min_gap=settings.assistant_local_min_gap,
        )
    return AssistantSettings(
        min_confidence=settings.assistant_min_confidence,
        match_min_score=settings.assistant_match_min_score,
        match_min_gap=settings.assistant_match_min_gap,
        local=local,
        plans=frozenset(settings.assistant_plans),
    )


@cache
def local_router() -> LocalRouter:
    """FR-22b: built once from the examples file (about 250 sentences, a few ms)."""
    return LocalRouter(
        load_examples(json.loads(load_data("assistant_router_examples")))
    )


def get_assistant_turn(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    llm_client: Annotated[LLMClient, Depends(get_assistant_llm_client)],
) -> AssistantTurn:
    """FR-22: one LLM call + read-only sources, all on the request's session in turn."""
    llm = settings.llm_config()
    now = lambda: datetime.now(UTC)
    briefing = GetDailyBriefing(
        SqlBriefingRepository(session),
        _no_similar_search,
        briefing_settings(settings),
        now,
    )
    overview = GetAnalyticsOverview(
        SqlAnalyticsRepository(session), analytics_settings(settings), now
    )
    hours = GetProductiveHours(
        SqlProductiveHoursRepository(session),
        top_count=settings.schedule_top_productive_hours,
    )
    find_similar = build_find_similar_tasks(
        session, settings, optional_embedding_client(request.app.state, settings)
    )

    async def habits(user_id: UUID, language: Language) -> list[str]:
        result = await overview.execute(user_id, AnalyticsRange.LAST_30_DAYS, language)
        return [i.text for i in result.insights]

    async def top_hours(user_id: UUID) -> tuple[int, ...]:
        return (await hours.execute(user_id)).top_hours

    async def similar(user_id: UUID, task_id: UUID) -> SimilarTasksResult:
        return await find_similar.execute(
            user_id, task_id, settings.similar_default_limit
        )

    return AssistantTurn(
        SqlAssistantRepository(session),
        SqlQuotaRepository(session),
        CheckedLLMCaller(
            llm_client,
            max_retries=0,
            input_price_per_1m=llm.input_price_per_1m,
            output_price_per_1m=llm.output_price_per_1m,
        ),
        BackendReaderClient(
            settings.backend_base_url,
            timeout_seconds=settings.assistant_backend_timeout_seconds,
        ),
        briefing=briefing.execute,
        habits=habits,
        hours=top_hours,
        similar=similar,
        settings=assistant_settings(settings),
        now=now,
        router=local_router() if settings.assistant_local_router else None,
        review=ReviewSchedule(
            SqlReshuffleRepository(session), reshuffle_settings(settings), now
        ),
        workload=AnalyzeWorkload(
            SqlWorkloadRepository(session),
            Decimal(str(settings.kbias_initial)),
            settings.schedule_round_minutes,
            tuple(settings.lunch_breaks()),
        ),
        reshuffle=Reshufflers(
            InsertBlock(
                SqlReshuffleRepository(session), reshuffle_settings(settings), now
            ),
            PostponeSlot(
                SqlReshuffleRepository(session), reshuffle_settings(settings), now
            ),
            CatchUp(SqlReshuffleRepository(session), reshuffle_settings(settings), now),
        ),
    )


def get_preview_project_import(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    llm_client: Annotated[LLMClient, Depends(get_project_chat_llm_client)],
) -> PreviewProjectImport:
    """FR-08c step 1: the project chat's model and limits, 1 AI call."""
    llm = settings.llm_config()
    return PreviewProjectImport(
        SqlProjectImportRepository(session),
        SqlQuotaRepository(session),
        ImportWriter(
            llm_client,
            max_retries=settings.chat_project_max_retries,
            input_price_per_1m=llm.input_price_per_1m,
            output_price_per_1m=llm.output_price_per_1m,
            retry_budget_seconds=settings.chat_project_retry_budget_seconds,
        ),
        limits=document_limits(settings),
        now=lambda: datetime.now(UTC),
    )


def get_import_projects(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ImportProjects:
    """FR-08c step 2: create projects + chats. No AI call."""
    return ImportProjects(
        SqlProjectImportRepository(session), now=lambda: datetime.now(UTC)
    )


def get_import_excel_plan(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ImportExcelPlan:
    return ImportExcelPlan(
        SqlExcelPlanRepository(session),
        now=lambda: datetime.now(UTC),
        batch_factory=lambda: get_import_batch(session, settings),
    )


def get_excel_plan_reader() -> Callable[[bytes], PlanRows]:
    return read_plan


def get_import_batch(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ImportBatch:
    from fastapi import HTTPException

    from metanoia_ai.domain.import_schedule import ImportSchedulingPolicy
    from metanoia_ai.infrastructure.db.import_batch_context import (
        SqlImportContextReader,
    )
    from metanoia_ai.infrastructure.files.import_draft import HmacDraftSigner

    secret = settings.import_draft_signing_key
    if (
        secret is None
        or secret.get_secret_value() == settings.jwt_secret.get_secret_value()
    ):
        raise HTTPException(503, detail={"code": "IMPORT_SIGNING_KEY_REQUIRED"})
    try:
        signer = HmacDraftSigner(secret.get_secret_value())
    except ValueError as error:
        raise HTTPException(
            503, detail={"code": "IMPORT_SIGNING_KEY_REQUIRED"}
        ) from error
    return ImportBatch(
        SqlExcelPlanRepository(session),
        SqlImportContextReader(session),
        signer,
        now=lambda: datetime.now(UTC),
        ttl_minutes=settings.import_draft_ttl_minutes,
        policy=ImportSchedulingPolicy(
            window_days=settings.schedule_window_days,
            round_minutes=settings.schedule_round_minutes,
            min_chunk_minutes=settings.schedule_min_chunk_minutes,
            top_hours=settings.schedule_top_productive_hours,
            initial_k=Decimal(str(settings.kbias_initial)),
            breaks=tuple(settings.lunch_breaks()),
            max_block_minutes=settings.schedule_max_block_minutes,
        ),
    )
