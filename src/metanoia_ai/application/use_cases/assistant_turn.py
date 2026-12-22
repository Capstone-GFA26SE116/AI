"""FR-22 phase 1: one spoken question → one read-only tool → one spoken reply.

0. FR-22b: the local router tries first (no LLM). A sure pick runs the tool at once:
   no quota check, nothing charged, no AIUsageLog — so familiar questions still work
   when the plan or Gemini's free tier is used up. Anything unclear goes on below.
1. Quota check (nothing charged yet) and the user's time zone.
2. One LLM call picks the tool and copies words (#1, #2). No retry (plan §5).
   Bad answer or failure → AIUnavailableError (502), not charged (AC4).
3. Good answer → charge 1 call + AIUsageLog (Feature = Chat, #9), even for
   smalltalk or "unsupported" (#7).
4. Run the tool: AI-owned data through the use cases, Backend-owned data with GET
   only, the schedule from the DB like FR-12 (plan §5, D). Nothing else is written (AC3).
5. Reply from templates (vi / en) with an emotion for the 3D character.

The spoken text is masked before the prompt and never logged (#11).
"""

import asyncio
import json
import logging
import statistics
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from enum import StrEnum
from string import Template
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from metanoia_ai.application.agenda_context import AgendaContextBuilder
from metanoia_ai.application.llm_chat import ChatQuota, CheckedLLMCaller
from metanoia_ai.application.ports.assistant_repository import AssistantRepository
from metanoia_ai.application.ports.backend_reader import (
    BackendNotFoundError,
    BackendReader,
    MilestoneSummary,
)
from metanoia_ai.application.ports.quota_repository import (
    QuotaRepository,
    Subscription,
)
from metanoia_ai.application.reason_writer import BadAnswerError, LLMCall
from metanoia_ai.application.use_cases.analyze_workload import (
    AnalyzeWorkload,
    WorkloadReport,
    workload_reply,
)
from metanoia_ai.application.use_cases.find_similar_tasks import SimilarTasksResult
from metanoia_ai.application.use_cases.get_daily_briefing import Briefing
from metanoia_ai.application.use_cases.plan_overrun import SlotNotFoundError
from metanoia_ai.application.use_cases.propose_schedule import (
    NoSubscriptionError,
    PlanFeatureError,
    QuotaExceededError,
)
from metanoia_ai.application.use_cases.recompute_productive_hours import (
    UserNotFoundError,
)
from metanoia_ai.application.use_cases.reshuffle import (
    BlockInvalidError,
    CatchUp,
    InsertBlock,
    InsertResult,
    PostponeSlot,
)
from metanoia_ai.application.use_cases.review_schedule import (
    ReviewSchedule,
    asks_for_review,
    review_reply,
)
from metanoia_ai.application.use_cases.send_task_chat_message import (
    AIUnavailableError,
)
from metanoia_ai.domain import assistant_text as say
from metanoia_ai.domain.assistant_text import DueMilestone, Emotion, TimedLine
from metanoia_ai.domain.assistant_tools import (
    APPOINTMENT_TOOLS,
    DEFAULT_EXTRA_MINUTES,
    NAMED_TOOLS,
    RESHUFFLE_TOOLS,
    WRITE_TOOLS,
    BadToolChoiceError,
    SmalltalkKind,
    ToolChoice,
    ToolName,
    parse_choice,
    router_schema,
)
from metanoia_ai.domain.briefing import schedule_between
from metanoia_ai.domain.local_router import (
    LocalRouter,
    LocalSettings,
    asks_about_calendar_capabilities,
    asks_for_agenda,
    asks_for_deadlines_only,
    local_choice,
    spoken_period,
)
from metanoia_ai.domain.memory_text import mask_contact
from metanoia_ai.domain.models import Language, TimeRange
from metanoia_ai.domain.name_matching import MatchKind, NamedItem, match_name
from metanoia_ai.domain.reshuffle import InsertPlan
from metanoia_ai.domain.schedule_review import PeriodFeedback, ScheduleReview
from metanoia_ai.domain.similar_tasks import SimilarOutcome
from metanoia_ai.domain.spoken_appointment import (
    spoken_appointment,
    spoken_urgent_block,
)
from metanoia_ai.domain.spoken_period import (
    SpokenPeriod,
    agenda_query,
    explicit_calendar_query,
    period_range,
)
from metanoia_ai.domain.workload_query import resolve_followup, workload_query
from metanoia_ai.prompts import load_prompt

logger = logging.getLogger(__name__)

PROMPT_VERSION = "assistant_router_v7"
NOW_FORMAT = "%Y-%m-%d %H:%M"
# FR-22c #4: a voice-started timer is attached to the task's slot starting this soon.
SLOT_AHEAD_MINUTES = 30
DEFAULT_BLOCK_MINUTES = 60  # FR-22d #12: an urgent block said without an end
ACTIVE_PROJECT = "Active"
CALENDAR_DATE_QUESTION = {
    Language.VI: "Bạn muốn xem lịch ngày nào? Bạn có thể nói ngày 7 tháng 12, tuần này hoặc tuần sau.",
    Language.EN: "Which date do you mean? Give a date or say this week or next week.",
}

# Named tools whose name is a task (the others name a project).
TASK_NAMED_TOOLS = frozenset({ToolName.SIMILAR_TASK_TIME, ToolName.START_TIMER})
# Milestones still to deliver; Delivered / Approved ones are done for the user.
OPEN_MILESTONES = frozenset({"Planned", "InProgress", "InRevision"})

# Reads of AI-owned data, built in deps.py from the existing use cases.
BriefingReader = Callable[
    [UUID, Language], Awaitable[Briefing]
]  # FR-12, no FR-09 search
HabitsReader = Callable[[UUID, Language], Awaitable[Sequence[str]]]  # FR-20 insights
HoursReader = Callable[[UUID], Awaitable[Sequence[int]]]  # FR-18 top hours
SimilarReader = Callable[[UUID, UUID], Awaitable[SimilarTasksResult]]  # FR-09


@dataclass(frozen=True)
class Reshufflers:
    """FR-22d use cases (read only, no LLM), built in deps.py on the same session."""

    insert: InsertBlock
    postpone: PostponeSlot
    catch_up: CatchUp


class TurnKind(StrEnum):
    """Sent in the API."""

    ANSWER = "answer"
    CLARIFY = "clarify"
    UNSUPPORTED = "unsupported"
    SMALLTALK = "smalltalk"
    CONFIRM = "confirm"  # FR-22c: the app asks the user, then runs `action`


class ActionType(StrEnum):
    """FR-22c: what the app runs on the Backend after the user says yes. Sent in the API."""

    START_TIMER = "start_timer"  # POST /api/focus/start
    STOP_TIMER = "stop_timer"  # POST /api/focus/{session_id}/stop
    EXTEND_TIMER = "extend_timer"  # POST /schedule/overrun (FR-16b), then PUT slots
    APPROVE_PROPOSAL = "approve_proposal"  # POST /api/schedule/proposals/{id}/approve
    # FR-22d: `preview` holds the proposal; the app applies it (plan §1) and keeps undo.
    INSERT_BLOCK = "insert_block"  # create a Fixed task, PUT moved slots
    POSTPONE = "postpone"  # PUT the slot
    CATCH_UP = "catch_up"  # PUT each slot
    ADD_APPOINTMENT = "add_appointment"
    UPDATE_APPOINTMENT = "update_appointment"
    DELETE_APPOINTMENT = "delete_appointment"


class FocusStop(StrEnum):
    """FocusSession.StopReason values the app sends with stop_timer (Backend names)."""

    COMPLETED = "Completed"
    INTERRUPTED = "Interrupted"


@dataclass(frozen=True)
class PendingAction:
    """A command the user still has to confirm. The AI service never runs it (#1)."""

    type: ActionType
    task_id: UUID | None = None
    task_title: str | None = None
    slot_id: UUID | None = None
    session_id: UUID | None = None
    stop_reason: FocusStop | None = None
    minutes: int | None = None
    proposal_id: UUID | None = None
    # FR-22d: the proposal the app shows and applies (InsertResult / PostponeResult /
    # CatchUpResult); the API turns it into the same body as the /schedule endpoint.
    preview: object | None = None
    appointment_start: datetime | None = None
    appointment_end: datetime | None = None
    previous_start: datetime | None = None
    previous_end: datetime | None = None


@dataclass(frozen=True)
class HistoryLine:
    role: str  # "user" / "assistant"
    text: str


@dataclass(frozen=True)
class TurnOption:
    id: UUID
    title: str


@dataclass(frozen=True)
class Turn:
    kind: TurnKind
    tool: ToolName | Literal["workload", "schedule_review"] | None
    reply: str
    emotion: Emotion
    options: tuple[TurnOption, ...] = ()
    suggestions: tuple[str, ...] = ()
    action: PendingAction | None = None  # only for CONFIRM
    workload: WorkloadReport | None = None
    review: ScheduleReview | None = None


@dataclass(frozen=True)
class AssistantSettings:
    min_confidence: float
    match_min_score: float
    match_min_gap: float
    local: LocalSettings | None = None  # FR-22b; None: always ask the LLM
    plans: frozenset[str] = frozenset({"Premium"})  # plans that include the assistant


@dataclass(frozen=True)
class TurnRequest:
    user_id: UUID
    text: str
    language: Language
    history: tuple[HistoryLine, ...]
    auth_header: str  # the user's own token, passed on to the Backend; never logged
    selected_id: UUID | None = None  # a pick from the previous "clarify" turn
    workspace: bool = False
    review_feedback: tuple[PeriodFeedback, ...] = ()


def check_answer(text: str, min_confidence: float) -> ToolChoice:
    """LLM text → ToolChoice, or BadAnswerError (no retry here: AIUnavailableError)."""
    try:
        return parse_choice(json.loads(text), min_confidence)
    except (ValueError, BadToolChoiceError) as error:
        raise BadAnswerError(f"bad tool choice: {type(error).__name__}") from error


def build_prompt(text: str, history: Sequence[HistoryLine], now: datetime) -> str:
    """Rules + tools + local time + masked earlier turns + the masked question (#11)."""
    lines = [f"{h.role}: {mask_contact(h.text, None)}" for h in history]
    lines.append(f"latest question: {mask_contact(text, None)}")
    return Template(load_prompt(PROMPT_VERSION)).substitute(
        now=now.strftime(NOW_FORMAT), weekday=now.strftime("%A"), data="\n".join(lines)
    )


def hour_ranges(hours: Sequence[int]) -> list[tuple[int, int]]:
    """Top hours (any order) → [start, end) ranges of back-to-back hours, in time order."""
    ranges: list[tuple[int, int]] = []
    for hour in sorted(set(hours)):
        if ranges and ranges[-1][1] == hour:
            ranges[-1] = (ranges[-1][0], hour + 1)
        else:
            ranges.append((hour, hour + 1))
    return ranges


class _LostLastCallError(Exception):
    """Another request took the last AI call between the check and the charge."""


class AssistantTurn:
    def __init__(
        self,
        repo: AssistantRepository,
        quota_repo: QuotaRepository,
        caller: CheckedLLMCaller,  # built with max_retries = 0
        backend: BackendReader,
        *,
        briefing: BriefingReader,
        habits: HabitsReader,
        hours: HoursReader,
        similar: SimilarReader,
        settings: AssistantSettings,
        now: Callable[[], datetime],
        router: LocalRouter | None = None,
        reshuffle: Reshufflers | None = None,
        workload: AnalyzeWorkload | None = None,
        review: ReviewSchedule | None = None,
    ) -> None:
        self.review = review
        self.workload = workload
        self.router = router
        self.reshuffle = reshuffle
        self.repo = repo
        self.agenda = AgendaContextBuilder(repo)
        self.quota_repo = quota_repo
        self.quota = ChatQuota(quota_repo, now=now)
        self.caller = caller
        self.backend = backend
        self.briefing = briefing
        self.habits = habits
        self.hours = hours
        self.similar = similar
        self.settings = settings
        self.now = now

    async def review_counts(self, user_id: UUID) -> tuple[int, int]:
        """A private workspace hint. Never invoke the language model on page load."""
        await self._plan(user_id)
        if self.review is None:
            raise PlanFeatureError("assistant")
        review = await self.review.execute(user_id)
        missed = sum(c.item.reason == "missed" for c in review.changes)
        return len(review.changes) - missed, missed

    async def execute(self, request: TurnRequest) -> Turn:
        zone = await self.repo.get_time_zone(request.user_id)
        if zone is None:
            raise UserNotFoundError(str(request.user_id))
        now = self.now().astimezone(zone)
        plan = await self._plan(request.user_id)

        if request.workspace and self.review and asks_for_review(request.text):
            try:
                review = await self.review.execute(
                    request.user_id, feedback=request.review_feedback
                )
            except Exception:
                logger.exception("Schedule review failed")
                return Turn(
                    TurnKind.ANSWER,
                    "schedule_review",
                    say.source_error_text(request.language),
                    Emotion.SAD,
                )
            return Turn(
                TurnKind.ANSWER,
                "schedule_review",
                review_reply(review, request.language),
                Emotion.NEUTRAL,
                review=review,
            )

        if request.workspace and self.workload:
            previous = ""
            for line in request.history:
                if line.role == "user":
                    previous = resolve_followup(line.text, previous)
            query = workload_query(request.text, now, previous)
            if isinstance(query, str):
                vi = request.language == Language.VI
                if query == "hours":
                    question = (
                        "Việc mới cần khoảng bao nhiêu giờ? Ví dụ 20 giờ."
                        if vi
                        else "How many hours will it take? For example, 20 hours."
                    )
                else:
                    question = (
                        "Bạn ghi rõ ngày và buổi cần xem nhé. Ví dụ, nếu nghỉ sáng thứ Tư tuần sau thì sao?"
                        if vi
                        else "Please specify the date and time of day, for example, next Wednesday morning."
                    )
                return Turn(TurnKind.CLARIFY, "workload", question, Emotion.THINKING)
            if query:
                try:
                    report = await self.workload.execute(request.user_id, query, now)
                except Exception:
                    logger.exception("Workspace analysis failed")
                    return Turn(
                        TurnKind.ANSWER,
                        "workload",
                        say.source_error_text(request.language),
                        Emotion.SAD,
                    )
                review = None
                reply = workload_reply(report, request.language, explain=query.explain)
                if self.review and query.absence and not query.explain:
                    try:
                        review = await self.review.execute(
                            request.user_id,
                            query.absence,
                            feedback=request.review_feedback,
                        )
                    except Exception:
                        logger.exception("Could not review time off")
                        reply += (
                            " Chưa tải được đề xuất dời lịch."
                            if request.language == Language.VI
                            else " The move preview is unavailable."
                        )
                return Turn(
                    TurnKind.ANSWER,
                    "workload",
                    reply,
                    Emotion.NEUTRAL,
                    review=review,
                    workload=report,
                )

        if asks_about_calendar_capabilities(request.text):
            return await self._run(
                ToolChoice(ToolName.SMALLTALK, 1.0, smalltalk=SmalltalkKind.HELP),
                request,
                now,
                zone,
                self._calls_left(plan),
            )

        appointment = spoken_appointment(request.text, now)
        if appointment is not None:
            return await self._run(
                appointment, request, now, zone, self._calls_left(plan)
            )

        urgent_block = spoken_urgent_block(request.text, now)
        if urgent_block is not None:
            if urgent_block.appointment_date is None:
                return Turn(
                    TurnKind.CLARIFY,
                    ToolName.INSERT_BLOCK,
                    CALENDAR_DATE_QUESTION[request.language],
                    Emotion.THINKING,
                )
            return await self._run(
                urgent_block, request, now, zone, self._calls_left(plan)
            )

        explicit = explicit_calendar_query(request.text, now) is not None
        if (explicit or self.settings.local is not None) and asks_for_agenda(
            request.text,
            explicit=explicit,
            clarifying=bool(request.history)
            and request.history[-1].role == "assistant"
            and request.history[-1].text in CALENDAR_DATE_QUESTION.values(),
        ):
            return await self._run(
                ToolChoice(
                    ToolName.SCHEDULE_FOR, 1.0, period=spoken_period(request.text)
                ),
                request,
                now,
                zone,
                self._calls_left(plan),
            )

        local = await self._local_choice(request)
        if local is not None:
            return await self._run(local, request, now, zone, self._calls_left(plan))

        subscription = await self.quota.check(request.user_id)

        result = await self.caller.call(
            build_prompt(request.text, request.history, now),
            router_schema(),
            lambda text: check_answer(text, self.settings.min_confidence),
        )
        if result.value is None:
            await self._log(subscription, result.calls, charged=False)
            raise AIUnavailableError("assistant tool choice failed")
        await self._charge(subscription, result.calls)

        left = None
        if subscription.ai_call_limit is not None:
            left = subscription.ai_call_limit - subscription.ai_calls_used - 1
        return await self._run(result.value, request, now, zone, left)

    # --- FR-22b: local router ---

    async def _local_choice(self, request: TurnRequest) -> ToolChoice | None:
        """A sure pick without the LLM, or None. A spoken name must match one item."""
        if self.router is None or self.settings.local is None:
            return None
        choice = local_choice(
            self.router, request.text, bool(request.history), self.settings.local
        )
        if choice is None or choice.tool not in NAMED_TOOLS:
            return choice
        if choice.name is None or request.selected_id is not None:
            return choice  # milestones of every project; or the user picked from a list
        items = (
            await self.repo.open_tasks(request.user_id)
            if choice.tool in TASK_NAMED_TOOLS
            else await self.repo.projects(request.user_id)
        )
        match = match_name(
            choice.name,
            items,
            min_score=self.settings.match_min_score,
            min_gap=self.settings.match_min_gap,
        )
        if match.kind is not MatchKind.FOUND or match.found is None:
            return None  # the leftover words may not be a name: the LLM decides
        return ToolChoice(choice.tool, choice.confidence, name=match.found.name)

    async def _plan(self, user_id: UUID) -> Subscription:
        """The active plan; only some plans include the assistant, even local turns."""
        subscription = await self.quota_repo.get_subscription(user_id, self.now())
        if subscription is None:
            raise NoSubscriptionError(str(user_id))
        if subscription.plan_name not in self.settings.plans:
            raise PlanFeatureError("assistant")
        return subscription

    @staticmethod
    def _calls_left(subscription: Subscription) -> int | None:
        """For ai_quota on a local turn: nothing is charged, so this is what is left now."""
        if subscription.ai_call_limit is None:
            return None
        return max(subscription.ai_call_limit - subscription.ai_calls_used, 0)

    # --- quota ---

    async def _log(
        self, subscription: Subscription, calls: Sequence[LLMCall], charged: bool
    ) -> None:
        async with self.repo.transaction():
            await self.quota.log(subscription, calls, charged)

    async def _charge(
        self, subscription: Subscription, calls: Sequence[LLMCall]
    ) -> None:
        try:
            async with self.repo.transaction():
                if not await self.quota_repo.try_charge(subscription):
                    raise _LostLastCallError
                await self.quota.log(subscription, calls, charged=True)
        except _LostLastCallError:
            await self._log(subscription, calls, charged=False)
            raise QuotaExceededError("plan limit reached") from None

    # --- tools ---

    async def _run(
        self,
        choice: ToolChoice,
        request: TurnRequest,
        now: datetime,
        zone: ZoneInfo,
        calls_left: int | None,
    ) -> Turn:
        lang = request.language
        if (
            request.workspace
            and choice.tool in WRITE_TOOLS | RESHUFFLE_TOOLS | APPOINTMENT_TOOLS
        ):
            message = (
                "Ở đây mình chỉ phân tích và tính thử. Bạn có thể chỉnh lịch trong mục Lịch làm việc."
                if lang == Language.VI
                else "This chat only previews changes. Open Schedule to edit your calendar."
            )
            return Turn(TurnKind.UNSUPPORTED, None, message, Emotion.NEUTRAL)
        if choice.tool is ToolName.UNSUPPORTED:
            return Turn(
                TurnKind.UNSUPPORTED,
                None,
                say.unsupported_text(lang),
                Emotion.NEUTRAL,
                suggestions=say.suggestions(lang),
            )
        if choice.tool is ToolName.SMALLTALK:
            kind = choice.smalltalk or SmalltalkKind.HELP
            return Turn(
                TurnKind.SMALLTALK,
                None,
                say.smalltalk_text(kind, lang),
                Emotion.HAPPY,
                suggestions=say.suggestions(lang) if kind is SmalltalkKind.HELP else (),
            )
        try:
            return await self._read(choice, request, now, zone, calls_left)
        except Exception:
            # One source failing spoils only this answer (#13). The call is already charged.
            logger.exception("Assistant tool %s failed", choice.tool.value)
            return Turn(
                TurnKind.ANSWER, choice.tool, say.source_error_text(lang), Emotion.SAD
            )

    async def _read(
        self,
        choice: ToolChoice,
        request: TurnRequest,
        now: datetime,
        zone: ZoneInfo,
        calls_left: int | None,
    ) -> Turn:
        user, lang, tool = request.user_id, request.language, choice.tool

        def answer(reply: str, emotion: Emotion = Emotion.HAPPY) -> Turn:
            return Turn(TurnKind.ANSWER, tool, reply, emotion)

        match tool:
            case ToolName.TODAY_BRIEFING:
                b = await self.briefing(user, lang)
                # The briefing ranks estimated personal work. Check other open
                # commitments before telling the user there is nothing to do.
                if not b.top_tasks and not b.at_risk:
                    today = period_range(SpokenPeriod.TODAY, now, zone)
                    context = await self.agenda.build(user, today, now, zone)
                    if context.deadlines or context.calendar.has_pending_proposal:
                        return answer(
                            say.agenda_text(
                                context,
                                SpokenPeriod.TODAY,
                                lang,
                                explicit=False,
                                week=False,
                                deadlines_only=False,
                            )
                        )
                reply = say.today_briefing_text(
                    len(b.schedule) + len(b.all_day),
                    [t.title for t in b.top_tasks],
                    len(b.at_risk),
                    lang,
                )
                return answer(reply, Emotion.NEUTRAL if b.at_risk else Emotion.HAPPY)
            case ToolName.AT_RISK_DEADLINES:
                b = await self.briefing(user, lang)
                lines = [TimedLine(r.title, r.deadline) for r in b.at_risk]
                reply = say.at_risk_text(lines, now, zone, lang)
                return answer(reply, Emotion.NEUTRAL if lines else Emotion.HAPPY)
            case ToolName.SCHEDULE_FOR:
                period = choice.period or SpokenPeriod.TODAY
                explicit = agenda_query(request.text, now, zone)
                if explicit is not None and explicit.window is None:
                    return Turn(
                        TurnKind.CLARIFY,
                        tool,
                        CALENDAR_DATE_QUESTION[lang],
                        Emotion.THINKING,
                    )
                window = (
                    explicit.window
                    if explicit and explicit.window
                    else period_range(period, now, zone)
                )
                context = await self.agenda.build(user, window, now, zone)
                return answer(
                    say.agenda_text(
                        context,
                        period,
                        lang,
                        explicit=explicit is not None,
                        week=explicit.week if explicit else False,
                        deadlines_only=asks_for_deadlines_only(request.text),
                    )
                )
            case ToolName.RUNNING_TIMER:
                focus = await self.backend.current_focus(request.auth_header)
                if focus is None:
                    return answer(say.running_timer_text(None, 0, False, lang))
                reply = say.running_timer_text(
                    focus.task_title,
                    focus.elapsed_seconds // 60,
                    focus.is_overrun,
                    lang,
                )
                return answer(
                    reply, Emotion.NEUTRAL if focus.is_overrun else Emotion.HAPPY
                )
            case ToolName.ESTIMATION_HABITS:
                insights = await self.habits(user, lang)
                return answer(say.estimation_habits_text(insights, lang))
            case ToolName.PRODUCTIVE_HOURS:
                ranges = hour_ranges(await self.hours(user))
                emotion = Emotion.HAPPY if ranges else Emotion.NEUTRAL
                return answer(say.productive_hours_text(ranges, lang), emotion)
            case ToolName.SIMILAR_TASK_TIME:
                picked = await self._pick(
                    choice, request, await self.repo.open_tasks(user), "việc", "task"
                )
                if isinstance(picked, Turn):
                    return picked
                return answer(await self._similar_reply(user, picked, lang))
            case ToolName.PROJECT_PROGRESS:
                picked = await self._pick(
                    choice, request, await self.repo.projects(user), "dự án", "project"
                )
                if isinstance(picked, Turn):
                    return picked
                return await self._progress(picked, request, now, zone)
            case ToolName.LIST_PROJECTS:
                projects = await self.backend.projects(request.auth_header)
                names = [p.name for p in projects if p.status == ACTIVE_PROJECT]
                return answer(say.list_projects_text(names, lang))
            case ToolName.AI_QUOTA:
                return answer(say.ai_quota_text(calls_left, lang))
            case ToolName.PENDING_CONFIRMATIONS:
                sessions = await self.backend.pending_confirmations(request.auth_header)
                reply = say.pending_confirmations_text(
                    [(s.task_title, s.system_minutes) for s in sessions], lang
                )
                return answer(reply, Emotion.NEUTRAL if sessions else Emotion.HAPPY)
            case ToolName.UNREAD_NOTIFICATIONS:
                notices = await self.backend.unread_notifications(request.auth_header)
                return answer(
                    say.unread_notifications_text([n.title for n in notices], lang)
                )
            case ToolName.PENDING_PROPOSAL:
                proposal = await self.backend.pending_proposal(request.auth_header)
                if proposal is None:
                    return answer(
                        say.pending_proposal_text(None, True, None, now, zone, lang)
                    )
                reply = say.pending_proposal_text(
                    proposal.slot_starts,
                    proposal.is_feasible,
                    proposal.missing_minutes,
                    now,
                    zone,
                    lang,
                )
                emotion = Emotion.HAPPY if proposal.is_feasible else Emotion.NEUTRAL
                return answer(reply, emotion)
            case ToolName.UPCOMING_MILESTONES:
                return await self._milestones(choice, request, now, zone)
            case _ if tool in WRITE_TOOLS:
                return await self._command(choice, request, now, zone)
            case _ if tool in APPOINTMENT_TOOLS:
                return await self._appointment(choice, request, now, zone)
            case _ if tool in RESHUFFLE_TOOLS:
                return await self._reshuffle(choice, request, now, zone)
        raise ValueError(f"tool {tool} has no reader")  # pragma: no cover

    async def _pick(
        self,
        choice: ToolChoice,
        request: TurnRequest,
        items: Sequence[NamedItem],
        kind_vi: str,
        kind_en: str,
    ) -> NamedItem | Turn:
        """The task / project the user meant (#6), or a turn that asks or says not found."""
        lang, tool = request.language, choice.tool
        if request.selected_id is not None:
            for item in items:
                if item.id == request.selected_id:
                    return item
            reply = say.not_found_text(kind_vi, kind_en, choice.name, lang)
            return Turn(TurnKind.ANSWER, tool, reply, Emotion.SAD)
        if choice.name is None:
            reply = say.not_found_text(kind_vi, kind_en, None, lang)
            return Turn(TurnKind.CLARIFY, tool, reply, Emotion.THINKING)
        match = match_name(
            choice.name,
            items,
            min_score=self.settings.match_min_score,
            min_gap=self.settings.match_min_gap,
        )
        if match.kind is MatchKind.FOUND and match.found is not None:
            return match.found
        if match.kind is MatchKind.AMBIGUOUS:
            names = [o.name for o in match.options]
            return Turn(
                TurnKind.CLARIFY,
                tool,
                say.clarify_text(kind_vi, kind_en, names, lang),
                Emotion.THINKING,
                options=tuple(TurnOption(o.id, o.name) for o in match.options),
            )
        reply = say.not_found_text(kind_vi, kind_en, choice.name, lang)
        return Turn(TurnKind.ANSWER, tool, reply, Emotion.SAD)

    async def _similar_reply(self, user: UUID, task: NamedItem, lang: Language) -> str:
        result = await self.similar(user, task.id)
        done = [
            i.task.actual_minutes
            for i in result.items
            if i.task.outcome is SimilarOutcome.DONE and i.task.actual_minutes > 0
        ]
        typical = round(statistics.median(done)) if done else None
        return say.similar_task_text(
            task.name, len(done), typical, result.summary.average_ratio, lang
        )

    async def _progress(
        self, project: NamedItem, request: TurnRequest, now: datetime, zone: ZoneInfo
    ) -> Turn:
        lang = request.language
        try:
            progress = await self.backend.project_progress(
                project.id, request.auth_header
            )
        except BackendNotFoundError:
            reply = say.not_found_text("dự án", "project", project.name, lang)
            return Turn(TurnKind.ANSWER, ToolName.PROJECT_PROGRESS, reply, Emotion.SAD)
        deadline = (
            datetime.combine(progress.deadline, time(0), tzinfo=zone)
            if progress.deadline
            else None
        )
        reply = say.project_progress_text(
            progress.name,
            progress.completed_tasks,
            progress.total_tasks,
            progress.progress_percent,
            deadline,
            now,
            zone,
            lang,
        )
        return Turn(TurnKind.ANSWER, ToolName.PROJECT_PROGRESS, reply, Emotion.HAPPY)

    async def _milestones(
        self, choice: ToolChoice, request: TurnRequest, now: datetime, zone: ZoneInfo
    ) -> Turn:
        """Open milestones of all active projects, or of the one the user named."""
        lang, auth = request.language, request.auth_header
        projects = [
            p for p in await self.backend.projects(auth) if p.status == ACTIVE_PROJECT
        ]
        project_name = None
        if choice.name is not None or request.selected_id is not None:
            items = [NamedItem(p.id, p.name) for p in projects]
            picked = await self._pick(choice, request, items, "dự án", "project")
            if isinstance(picked, Turn):
                return picked
            projects = [p for p in projects if p.id == picked.id]
            project_name = picked.name
        lists = await asyncio.gather(
            *(self._project_milestones(p.id, auth) for p in projects)
        )
        due = sorted(
            (
                DueMilestone(m.name, datetime.combine(m.due_date, time(0), tzinfo=zone))
                for milestones in lists
                for m in milestones
                if m.status in OPEN_MILESTONES and m.due_date is not None
            ),
            key=lambda m: m.due,
        )
        overdue = any(m.due.date() < now.astimezone(zone).date() for m in due)
        return Turn(
            TurnKind.ANSWER,
            ToolName.UPCOMING_MILESTONES,
            say.upcoming_milestones_text(due, project_name, now, zone, lang),
            Emotion.NEUTRAL if overdue else Emotion.HAPPY,
        )

    async def _project_milestones(
        self, project_id: UUID, auth: str
    ) -> list[MilestoneSummary]:
        """A project the Backend says is not the user's counts as having none."""
        try:
            return await self.backend.milestones(project_id, auth)
        except BackendNotFoundError:
            return []

    # --- FR-22c: commands ---

    async def _command(
        self, choice: ToolChoice, request: TurnRequest, now: datetime, zone: ZoneInfo
    ) -> Turn:
        """A CONFIRM turn with the action, or a plain answer when it cannot be done (AC2).

        Only reads here (AC3): the app runs the action after the user says yes.
        """
        lang, tool, auth = request.language, choice.tool, request.auth_header

        def answer(reply: str, emotion: Emotion = Emotion.NEUTRAL) -> Turn:
            return Turn(TurnKind.ANSWER, tool, reply, emotion)

        def confirm(reply: str, action: PendingAction) -> Turn:
            return Turn(TurnKind.CONFIRM, tool, reply, Emotion.THINKING, action=action)

        if tool is ToolName.APPROVE_PROPOSAL:
            proposal = await self.backend.pending_proposal(auth)
            if proposal is None:
                return answer(
                    say.pending_proposal_text(None, True, None, now, zone, lang)
                )
            if proposal.proposal_id is None:
                return answer(say.source_error_text(lang), Emotion.SAD)
            return confirm(
                say.confirm_approve_text(proposal.slot_starts, now, zone, lang),
                PendingAction(
                    ActionType.APPROVE_PROPOSAL, proposal_id=proposal.proposal_id
                ),
            )

        focus = await self.backend.current_focus(auth)
        if tool is ToolName.START_TIMER:
            if focus is not None:
                return answer(say.timer_already_running_text(focus.task_title, lang))
            picked = await self._pick(
                choice,
                request,
                await self.repo.open_tasks(request.user_id),
                "việc",
                "task",
            )
            if isinstance(picked, Turn):
                return picked
            slot = await self.repo.startable_slot(
                request.user_id, picked.id, now, SLOT_AHEAD_MINUTES
            )
            return confirm(
                say.confirm_start_text(picked.name, lang),
                PendingAction(
                    ActionType.START_TIMER,
                    task_id=picked.id,
                    task_title=picked.name,
                    slot_id=slot,
                ),
            )

        if focus is None:
            return answer(say.no_timer_text(lang))
        if focus.session_id is None:
            return answer(say.source_error_text(lang), Emotion.SAD)
        elapsed = focus.elapsed_seconds // 60
        if tool is ToolName.EXTEND_TIMER:
            if focus.slot_id is None:
                return answer(say.timer_without_slot_text(lang))
            minutes = choice.minutes or DEFAULT_EXTRA_MINUTES
            return confirm(
                say.confirm_extend_text(focus.task_title, minutes, lang),
                PendingAction(
                    ActionType.EXTEND_TIMER,
                    task_title=focus.task_title,
                    slot_id=focus.slot_id,
                    session_id=focus.session_id,
                    minutes=minutes,
                ),
            )
        finished = tool is ToolName.FINISH_TIMER
        reply = (
            say.confirm_finish_text(focus.task_title, elapsed, lang)
            if finished
            else say.confirm_stop_text(focus.task_title, elapsed, lang)
        )
        return confirm(
            reply,
            PendingAction(
                ActionType.STOP_TIMER,
                task_title=focus.task_title,
                session_id=focus.session_id,
                stop_reason=FocusStop.COMPLETED if finished else FocusStop.INTERRUPTED,
            ),
        )

    async def _appointment(
        self, choice: ToolChoice, request: TurnRequest, now: datetime, zone: ZoneInfo
    ) -> Turn:
        tool = choice.tool
        vi = request.language is Language.VI
        short = "%H:%M %d/%m" if vi else "%b %d %H:%M"

        def answer(text: str) -> Turn:
            return Turn(TurnKind.ANSWER, tool, text, Emotion.NEUTRAL)

        def confirm(text: str, action: PendingAction) -> Turn:
            return Turn(TurnKind.CONFIRM, tool, text, Emotion.THINKING, action=action)

        existing = None
        if tool is not ToolName.ADD_APPOINTMENT:
            # Match only upcoming personal Fixed tasks owned by the caller.
            rows = await self.repo.schedule(
                request.user_id, now, now + timedelta(days=90)
            )
            fixed = {
                item.task_id: item
                for item in rows.fixed_tasks
                if not item.is_skipped
                and item.start >= now
                and (
                    tool is not ToolName.DELETE_APPOINTMENT
                    or not choice.appointment_date
                    or item.start.astimezone(zone).date() == choice.appointment_date
                )
            }
            picked = await self._pick(
                choice,
                request,
                [NamedItem(k, item.title) for k, item in fixed.items()],
                "cuộc hẹn",
                "appointment",
            )
            if isinstance(picked, Turn):
                if picked.options:
                    return Turn(
                        TurnKind.CLARIFY,
                        tool,
                        picked.reply,
                        Emotion.THINKING,
                        options=tuple(
                            TurnOption(
                                option.id,
                                f"{option.title} · {fixed[option.id].start.astimezone(zone):{short}}",
                            )
                            for option in picked.options
                        ),
                    )
                return picked
            existing = fixed[picked.id]
            if tool is ToolName.DELETE_APPOINTMENT:
                old = existing.start.astimezone(zone).strftime(short)
                return confirm(
                    f"Xóa {existing.title} lúc {old}?"
                    if vi
                    else f"Delete {existing.title} at {old}?",
                    PendingAction(
                        ActionType.DELETE_APPOINTMENT,
                        task_id=existing.task_id,
                        task_title=existing.title,
                        previous_start=existing.start,
                        previous_end=existing.end,
                    ),
                )

        title = existing.title if existing else choice.name
        old_start = existing.start.astimezone(zone) if existing else None
        day = choice.appointment_date or (old_start.date() if old_start else None)
        start_clock = choice.start_time or (
            old_start.time() if old_start and choice.appointment_date else None
        )
        missing = []
        if not title:
            missing.append("tên cuộc hẹn" if vi else "the appointment name")
        if day is None:
            missing.append("ngày hẹn" if vi else "the date")
        if start_clock is None:
            missing.append(
                "giờ bắt đầu (sáng hay tối)" if vi else "the start time (am or pm)"
            )
        if not existing and choice.end_time is None and choice.minutes is None:
            missing.append(
                "giờ kết thúc hoặc thời lượng" if vi else "the end time or duration"
            )
        if missing:
            details = ", ".join(missing)
            return answer(
                f"Bạn cho mình biết {details} nhé."
                if vi
                else f"Please provide {details}."
            )
        start = datetime.combine(day, start_clock, tzinfo=zone)
        if existing and choice.end_time is None and choice.minutes is None:
            end = start + (existing.end - existing.start)
        elif choice.end_time is not None:
            end = datetime.combine(day, choice.end_time, tzinfo=zone)
        else:
            end = start + timedelta(minutes=choice.minutes or 0)
        if start < now or start >= end:
            return answer(
                "Bạn chọn giờ hẹn trong tương lai và giờ kết thúc sau giờ bắt đầu nhé."
                if vi
                else "Choose a future start and an end after it."
            )

        rows = await self.repo.schedule(request.user_id, start, end)
        span = TimeRange(start, end)
        calendar = schedule_between(
            rows.slots, rows.fixed_tasks, rows.events, span, now, zone
        )
        conflicts = [
            item
            for item in calendar.items
            if not existing or item.task_id != existing.task_id
        ]
        conflict_count = len(conflicts) + len(calendar.all_day)
        warning = (
            (
                f" Trùng {conflict_count} mục trên lịch."
                if vi
                else f" Overlaps {conflict_count} calendar items."
            )
            if conflict_count
            else ""
        )
        new = f"{start:{short}}–{end:%H:%M}"
        if existing:
            old = f"{old_start:{short}}–{existing.end.astimezone(zone):%H:%M}"
            return confirm(
                (
                    f"Dời {title} từ {old} sang {new}?"
                    if vi
                    else f"Move {title} from {old} to {new}?"
                )
                + warning,
                PendingAction(
                    ActionType.UPDATE_APPOINTMENT,
                    task_id=existing.task_id,
                    task_title=title,
                    appointment_start=start,
                    appointment_end=end,
                    previous_start=existing.start,
                    previous_end=existing.end,
                ),
            )

        reply = (
            f"Thêm {title} vào lịch lúc {new}?" if vi else f"Add {title} at {new}?"
        ) + warning
        # Use the existing preview and project/domain selector; ordinary appointments never move slots.
        preview = InsertResult(
            title,
            InsertPlan(span, (), (), (), (), None, None, (), False),
            reply,
            zone.key,
            None,
            None,
        )
        return confirm(
            reply, PendingAction(ActionType.ADD_APPOINTMENT, preview=preview)
        )

    # --- FR-22d: schedule changes ---

    async def _reshuffle(
        self, choice: ToolChoice, request: TurnRequest, now: datetime, zone: ZoneInfo
    ) -> Turn:
        """A CONFIRM turn with the proposal, or a plain answer when there is nothing
        to propose. Only reads (the use cases write nothing)."""
        lang, tool, user = request.language, choice.tool, request.user_id

        def answer(reply: str, emotion: Emotion = Emotion.NEUTRAL) -> Turn:
            return Turn(TurnKind.ANSWER, tool, reply, emotion)

        def confirm(reply: str, action: PendingAction) -> Turn:
            return Turn(TurnKind.CONFIRM, tool, reply, Emotion.THINKING, action=action)

        if self.reshuffle is None:
            return Turn(
                TurnKind.UNSUPPORTED,
                None,
                say.unsupported_text(lang),
                Emotion.NEUTRAL,
                suggestions=say.suggestions(lang),
            )

        if tool is ToolName.INSERT_BLOCK:
            block = block_times(choice, now, zone)
            if block is None:
                return answer(say.ask_block_time_text(lang))
            title = choice.name or (
                "Việc gấp" if lang is Language.VI else "Urgent work"
            )
            try:
                result = await self.reshuffle.insert.execute(
                    user, title, block[0], block[1], lang
                )
            except BlockInvalidError:
                return answer(say.block_invalid_text(lang))
            return confirm(
                result.summary, PendingAction(ActionType.INSERT_BLOCK, preview=result)
            )

        if tool is ToolName.POSTPONE_TASK:
            task_id = None
            if choice.name is not None or request.selected_id is not None:
                picked = await self._pick(
                    choice,
                    request,
                    await self.repo.open_tasks(user),
                    "việc",
                    "task",
                )
                if isinstance(picked, Turn):
                    return picked
                task_id = picked.id
            try:
                result = await self.reshuffle.postpone.execute_for_task(
                    user, task_id, lang
                )
            except SlotNotFoundError:
                return answer(say.no_slot_to_postpone_text(lang))
            if result.move is None:
                return answer(result.summary)
            return confirm(
                result.summary,
                PendingAction(
                    ActionType.POSTPONE,
                    task_title=result.title,
                    slot_id=result.slot_id,
                    preview=result,
                ),
            )

        result = await self.reshuffle.catch_up.execute(user, lang)
        if not result.moves:
            return answer(
                result.summary, Emotion.HAPPY if not result.not_placed else Emotion.SAD
            )
        return confirm(
            result.summary, PendingAction(ActionType.CATCH_UP, preview=result)
        )


def block_times(
    choice: ToolChoice, now: datetime, zone: ZoneInfo
) -> tuple[datetime, datetime] | None:
    """The spoken block on the user's clock; None when no start time was said (#12).
    No end and no length → 60 minutes. An end not after the start → None (ask again)."""
    if choice.start_time is None or (
        choice.appointment_date is not None and choice.end_time is None
    ):
        return None
    day = choice.appointment_date or now.astimezone(zone).date()
    if choice.appointment_date is None and choice.period is SpokenPeriod.TOMORROW:
        day += timedelta(days=1)
    start = datetime.combine(day, choice.start_time, tzinfo=zone)
    if choice.end_time is not None:
        end = datetime.combine(day, choice.end_time, tzinfo=zone)
    else:
        end = start + timedelta(minutes=choice.minutes or DEFAULT_BLOCK_MINUTES)
    return (start, end) if end > start else None
