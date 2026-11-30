"""Project-owned confirmations and an explicit, transient web lookup."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession

from metanoia_ai.api.auth import get_current_user_id
from metanoia_ai.api.deps import get_project_chat_llm_client, get_session
from metanoia_ai.application.llm_chat import ChatQuota, CheckedLLMCaller
from metanoia_ai.application.ports.llm_client import LLMError
from metanoia_ai.application.ports.project_chat_repository import ConversationStatus
from metanoia_ai.application.project_research import summarize_research
from metanoia_ai.application.reason_writer import LLMCall
from metanoia_ai.application.use_cases.propose_schedule import (
    NoSubscriptionError,
    PlanFeatureError,
    QuotaExceededError,
)
from metanoia_ai.application.use_cases.start_project_chat import (
    ProjectClosedError,
    ProjectNotFoundError,
    chat_title,
    open_project,
)
from metanoia_ai.config import Settings, get_settings
from metanoia_ai.domain.memory_text import mask_contact
from metanoia_ai.domain.project_context import (
    ConfirmedFact,
    ContextTopic,
    ProjectWebAnswer,
)
from metanoia_ai.infrastructure.db.project_chat_repository import (
    SqlProjectChatRepository,
)
from metanoia_ai.infrastructure.db.project_context_repository import (
    SqlProjectContextStore,
)
from metanoia_ai.infrastructure.db.quota_repository import SqlQuotaRepository
from metanoia_ai.infrastructure.llm.brave_search import BraveSearch

router = APIRouter(prefix="/chat/projects/{project_id}", tags=["project context"])
UserId = Annotated[UUID, Depends(get_current_user_id)]
Session = Annotated[AsyncSession, Depends(get_session)]


class CorrectionRequest(BaseModel):
    topic: ContextTopic
    statement: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)
    ]


class ResearchRequest(BaseModel):
    keywords: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=2, max_length=180)
    ]


class ContextResponse(BaseModel):
    confirmed: list[ConfirmedFact] = Field(default_factory=list)


@router.get("/context")
async def read_context(
    project_id: UUID, user_id: UserId, session: Session
) -> ContextResponse:
    repo = SqlProjectChatRepository(session)
    async with repo.transaction():
        if await repo.get_project(user_id, project_id) is None:
            raise HTTPException(404, "Project not found")
        return ContextResponse(
            confirmed=list(
                await SqlProjectContextStore(session).facts(user_id, project_id)
            )
        )


@router.post("/context/confirmations")
async def confirm_context(
    project_id: UUID, body: CorrectionRequest, user_id: UserId, session: Session
) -> ContextResponse:
    repo = SqlProjectChatRepository(session)
    store = SqlProjectContextStore(session)
    try:
        async with repo.transaction():
            project = await open_project(repo, user_id, project_id, lock=True)
            chats = await repo.list_conversations(user_id, project_id)
            chat = next(
                (c for c in chats if c.status is not ConversationStatus.CLOSED), None
            )
            if chat is None:
                today = datetime.now(UTC).astimezone(project.time_zone).date()
                chat = await repo.create_conversation(
                    user_id, project_id, chat_title(today)
                )
            await store.record(
                user_id, chat.conversation_id, ConfirmedFact(body.topic, body.statement)
            )
            return ContextResponse(
                confirmed=list(await store.facts(user_id, project_id))
            )
    except ProjectNotFoundError as error:
        raise HTTPException(404, "Project not found") from error
    except ProjectClosedError as error:
        raise HTTPException(409, detail={"code": "project_closed"}) from error


@router.post("/research")
async def research_project(
    project_id: UUID,
    body: ResearchRequest,
    request: Request,
    user_id: UserId,
    session: Session,
    settings: Annotated[Settings, Depends(get_settings)],
) -> ProjectWebAnswer:
    repo = SqlProjectChatRepository(session)
    quota_repo = SqlQuotaRepository(session)
    quota = ChatQuota(quota_repo, now=lambda: datetime.now(UTC))
    search_key = settings.brave_search_api_key or settings.brave_answers_api_key
    try:
        async with repo.transaction():
            project = await open_project(repo, user_id, project_id)
            if not search_key or not search_key.get_secret_value().strip():
                raise HTTPException(503, detail={"code": "project_research_disabled"})
            subscription = await quota.check_paid(user_id, "chat")
        keywords = mask_contact(body.keywords, project.client_name)
        try:
            results = await BraveSearch(search_key).search(keywords)
        except LLMError as error:
            async with repo.transaction():
                await quota.log(
                    subscription,
                    [LLMCall(error.model, 0, 0, Decimal(0), 0, False)],
                    charged=False,
                )
            raise HTTPException(
                502, detail={"code": "project_research_failed"}
            ) from error
        if not results:
            return ProjectWebAnswer("", ())

        prices = settings.llm_config()
        caller = CheckedLLMCaller(
            get_project_chat_llm_client(request, settings),
            max_retries=0,
            input_price_per_1m=prices.input_price_per_1m,
            output_price_per_1m=prices.output_price_per_1m,
        )
        summary = await summarize_research(
            keywords, [(item.url, item.title, item.snippet) for item in results], caller
        )
        async with repo.transaction():
            charged = summary.value is not None and await quota_repo.try_charge(
                subscription
            )
            await quota.log(subscription, summary.calls, charged=charged)
        if summary.value is None:
            raise HTTPException(502, detail={"code": "project_research_failed"})
        if not charged:
            raise QuotaExceededError("AI quota exceeded")
        return summary.value
    except ProjectNotFoundError as error:
        raise HTTPException(404, "Project not found") from error
    except ProjectClosedError as error:
        raise HTTPException(409, detail={"code": "project_closed"}) from error
    except NoSubscriptionError as error:
        raise HTTPException(409, detail={"code": "no_active_plan"}) from error
    except PlanFeatureError as error:
        raise HTTPException(
            403, detail={"code": "plan_feature_locked", "feature": "chat"}
        ) from error
    except QuotaExceededError as error:
        raise HTTPException(429, "AI quota exceeded") from error
