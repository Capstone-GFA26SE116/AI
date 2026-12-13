from dataclasses import replace
from datetime import datetime, time, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from metanoia_ai.application.ports.schedule_repository import ScheduleAvailability
from metanoia_ai.application.project_planning_context import LoadProjectPlanningContext
from metanoia_ai.domain.free_time import CalendarEvent, DailyBreak, FixedTaskTime
from metanoia_ai.domain.models import TimeRange, WorkingHours
from metanoia_ai.domain.similar_tasks import PastTask, SimilarOutcome
from tests.unit.application.fakes import FakeLLMClient
from tests.unit.application.test_project_chat import (
    DESIGN,
    NOW,
    SAIGON,
    TODAY,
    World,
    draft_answer,
    run,
    task,
)


def local(hour):
    return datetime.combine(TODAY, time(hour), SAIGON)


class SavedCalendar:
    async def get_availability(self, user_id, window_start, window_end):
        assert window_start < window_end
        return ScheduleAvailability(
            hours=WorkingHours(SAIGON, time(8), time(17), False, 0),
            productive_scores={14: Decimal(1)},
            fixed_tasks=(FixedTaskTime(local(9), local(11), False),),
            calendar_events=(CalendarEvent(local(10), local(12), False, False, False),),
            calendar_synced=True,
            approved_slots=(TimeRange(local(10), local(11)),),
        )


class PastWork:
    async def text_search(self, user_id, exclude_task_id, terms, limit):
        assert exclude_task_id is None
        assert "wireframe" in terms
        return [
            PastTask(
                uuid4(),
                "Private project title",
                "Design",
                SimilarOutcome.DONE,
                60,
                90,
                NOW,
            ),
            PastTask(
                uuid4(), "Skipped task", "Design", SimilarOutcome.SKIPPED, 60, 20, NOW
            ),
        ]


def loader():
    return LoadProjectPlanningContext(
        SavedCalendar(),
        PastWork(),
        default_days=7,
        round_minutes=5,
        productive_top_count=3,
        breaks=(DailyBreak(time(12), time(13)),),
    )


@pytest.mark.parametrize("estimate, expected_warning", [(240, True), (180, False)])
def test_draft_uses_free_calendar_minutes_and_one_bias_adjustment(
    estimate, expected_warning
):
    world = World()
    world.project = replace(world.project, deadline=TODAY)
    world.repo.add_project(world.user, world.project)
    world.repo.k_bias[(world.user, DESIGN)] = Decimal("1.5")
    llm = FakeLLMClient(
        draft_answer(
            [
                {
                    "title": "Thiết kế",
                    "deadline": TODAY.isoformat(),
                    "tasks": [task("Wireframe", minutes=estimate)],
                }
            ]
        )
    )
    use_case = world.use_case(llm)
    use_case.planning_context = loader()

    turn = run(use_case.execute(world.user, world.chat_id, "Thiết kế wireframe"))

    saved = turn.ai_message.draft
    assert saved is not None
    assert saved.numbers.total_estimated_minutes == estimate
    assert saved.numbers.total_adjusted_minutes == estimate * 3 // 2
    assert bool(saved.numbers.warning) is expected_warning
    if expected_warning:
        assert "6 giờ" in saved.numbers.warning and "5 giờ" in saved.numbers.warning
        assert saved.numbers.warning in saved.draft.warnings
    prompt = llm.prompts[0]
    assert '"free_work_minutes_in_window": 300' in prompt
    assert '"productive_start_hours": [\n      14' in prompt
    assert '"actual_minutes": 90' in prompt
    assert '"actual_minutes": 20' not in prompt
    assert "Private project title" not in prompt


def test_deadline_beyond_measured_window_has_no_deadline_capacity():
    deadline = TODAY + timedelta(days=120)
    context = run(loader().load(uuid4(), NOW, SAIGON, deadline, "wireframe", None))

    assert context.minutes_through(deadline) is None
    assert context.as_prompt_data()["window_reaches_project_deadline"] is False
    assert context.minutes_through(TODAY) == 300
