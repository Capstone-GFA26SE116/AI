"""FR-22 endpoint: the voice assistant, phase 1 (read only). Mobile / Frontend → AI.

POST because of the body and because it uses one AI call; it changes no business
data (AC3): it only writes AIUsageLog and the AI call counter.
"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, StrictBool

from metanoia_ai.api.auth import get_current_user_id
from metanoia_ai.api.deps import get_assistant_turn
from metanoia_ai.api.routes.schedule import (
    CatchUpResponse,
    InsertResponse,
    PostponeResponse,
    to_catch_up_response,
    to_insert_response,
    to_postpone_response,
)
from metanoia_ai.application.use_cases.analyze_workload import WorkloadReport
from metanoia_ai.application.use_cases.assistant_turn import (
    ActionType,
    AssistantTurn,
    FocusStop,
    HistoryLine,
    PendingAction,
    Turn,
    TurnKind,
    TurnRequest,
)
from metanoia_ai.application.use_cases.propose_schedule import (
    NoSubscriptionError,
    PlanFeatureError,
    QuotaExceededError,
)
from metanoia_ai.application.use_cases.recompute_productive_hours import (
    UserNotFoundError,
)
from metanoia_ai.application.use_cases.reshuffle import (
    CatchUpResult,
    InsertResult,
    PostponeResult,
)
from metanoia_ai.application.use_cases.send_task_chat_message import (
    AIUnavailableError,
)
from metanoia_ai.config import Settings, get_settings
from metanoia_ai.domain.assistant_text import Emotion
from metanoia_ai.domain.assistant_tools import ToolName
from metanoia_ai.domain.models import Language
from metanoia_ai.domain.schedule_review import PeriodFeedback, ScheduleReview
from metanoia_ai.domain.work_profile import WorkPeriod

router = APIRouter(prefix="/assistant", tags=["assistant"])


class HistoryItem(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(min_length=1)


class ReviewFeedback(BaseModel, extra="forbid"):
    period: WorkPeriod
    accepted: StrictBool


class TurnBody(BaseModel):
    text: str = Field(min_length=1)
    language: Language = Language.VI
    workspace: bool = False
    review_feedback: list[ReviewFeedback] = Field(default_factory=list, max_length=20)
    history: list[HistoryItem] = Field(default_factory=list)
    selected_id: UUID | None = None  # the option picked after a "clarify" turn


class OptionResponse(BaseModel):
    id: UUID
    title: str


class ActionResponse(BaseModel):
    """FR-22c: what the app runs on the Backend after the user says yes."""

    type: ActionType
    task_id: UUID | None = None
    task_title: str | None = None
    slot_id: UUID | None = None
    session_id: UUID | None = None
    stop_reason: FocusStop | None = None  # "Completed" / "Interrupted" (Backend names)
    minutes: int | None = None
    proposal_id: UUID | None = None
    appointment_start: datetime | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    appointment_end: datetime | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    previous_start: datetime | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    previous_end: datetime | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    # FR-22d: the same body as /schedule/insert-block, /postpone or /catch-up
    preview: InsertResponse | PostponeResponse | CatchUpResponse | None = None


class TurnResponse(BaseModel):
    kind: TurnKind
    tool: ToolName | Literal["workload", "schedule_review"] | None
    review: ScheduleReview | None = Field(default=None, exclude_if=lambda v: v is None)
    workload: WorkloadReport | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    reply: str  # read aloud and shown; at most 60 words
    emotion: Emotion
    options: list[OptionResponse]  # only for "clarify", at most 3
    suggestions: list[str]  # for "unsupported" and smalltalk "help"
    action: ActionResponse | None = None  # only for "confirm" (FR-22c)


def _bad_body(message: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=message
    )


def check_limits(body: TurnBody, settings: Settings) -> None:
    """Size limits from config (#10): text, number of turns, total history length."""
    if len(body.text.strip()) == 0:
        raise _bad_body("text is empty")
    if len(body.text) > settings.assistant_text_max_chars:
        raise _bad_body(
            f"text is longer than {settings.assistant_text_max_chars} characters"
        )
    if len(body.history) > settings.assistant_history_max_turns:
        raise _bad_body(
            f"history has more than {settings.assistant_history_max_turns} turns"
        )
    if sum(len(h.text) for h in body.history) > settings.assistant_history_max_chars:
        raise _bad_body(
            f"history is longer than {settings.assistant_history_max_chars} characters"
        )


def to_response(turn: Turn) -> TurnResponse:
    return TurnResponse(
        kind=turn.kind,
        tool=turn.tool,
        workload=turn.workload,
        review=turn.review,
        reply=turn.reply,
        emotion=turn.emotion,
        options=[OptionResponse(id=o.id, title=o.title) for o in turn.options],
        suggestions=list(turn.suggestions),
        action=None if turn.action is None else to_action(turn.action),
    )


def to_action(action: PendingAction) -> ActionResponse:
    fields = {k: v for k, v in vars(action).items() if k != "preview"}
    preview = action.preview
    if isinstance(preview, InsertResult):
        fields["preview"] = to_insert_response(preview)
    elif isinstance(preview, PostponeResult):
        fields["preview"] = to_postpone_response(preview)
    elif isinstance(preview, CatchUpResult):
        fields["preview"] = to_catch_up_response(preview)
    return ActionResponse(**fields)


class ScheduleHint(BaseModel):
    conflicts: int
    missed: int


@router.get("/schedule-hint")
async def schedule_hint(
    response: Response,
    user_id: Annotated[UUID, Depends(get_current_user_id)],
    use_case: Annotated[AssistantTurn, Depends(get_assistant_turn)],
) -> ScheduleHint:
    """Only counts, never calendar details or changes."""
    response.headers["Cache-Control"] = "private, no-store"
    try:
        conflicts, missed = await use_case.review_counts(user_id)
    except (PlanFeatureError, NoSubscriptionError) as error:
        raise HTTPException(
            status_code=403,
            detail={"code": "plan_feature_locked", "feature": "assistant"},
        ) from error
    except UserNotFoundError as error:
        raise HTTPException(status_code=404, detail="User not found") from error
    return ScheduleHint(conflicts=conflicts, missed=missed)


@router.post("/turn")
async def post_turn(
    body: TurnBody,
    request: Request,
    user_id: Annotated[UUID, Depends(get_current_user_id)],
    settings: Annotated[Settings, Depends(get_settings)],
    use_case: Annotated[AssistantTurn, Depends(get_assistant_turn)],
) -> TurnResponse:
    """One spoken question → one reply. Uses 1 AI call when the LLM answers well."""
    check_limits(body, settings)
    turn_request = TurnRequest(
        user_id=user_id,
        text=body.text.strip(),
        language=body.language,
        history=tuple(HistoryLine(h.role, h.text) for h in body.history),
        auth_header=request.headers.get("Authorization", ""),  # passed on only
        selected_id=body.selected_id,
        workspace=body.workspace,
        review_feedback=tuple(
            PeriodFeedback(f.period, f.accepted) for f in body.review_feedback
        )
        if body.workspace
        else (),
    )
    try:
        turn = await use_case.execute(turn_request)
    except NoSubscriptionError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail={"code": "no_active_plan"}
        ) from error
    except PlanFeatureError as error:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "plan_feature_locked", "feature": error.feature},
        ) from error
    except QuotaExceededError as error:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="AI quota exceeded"
        ) from error
    except UserNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        ) from error
    except AIUnavailableError as error:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail="AI is not available"
        ) from error
    return to_response(turn)
