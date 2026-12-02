from datetime import timedelta
from uuid import UUID

from metanoia_ai.application.use_cases.assistant_turn import ActionType, TurnKind
from tests.unit.application.test_assistant_turn import NOW, ask, at, pick, setup


def test_add_appointment_warns_about_overlap_without_moving_work():
    use_case, *_ = setup(
        pick(
            "add_appointment",
            name="Họp với sếp",
            start_time="13:15",
            end_time="14:15",
            appointment_date=NOW.date().isoformat(),
        )
    )
    turn = ask(use_case)
    assert turn.kind is TurnKind.CONFIRM
    assert turn.action.type is ActionType.ADD_APPOINTMENT
    assert "Trùng 1 mục" in turn.reply
    assert turn.action.preview.plan.moves == ()
    assert turn.action.preview.plan.skip_task_ids == ()


def test_missing_or_ambiguous_time_leaves_the_calendar_untouched():
    use_case, *_ = setup(pick("add_appointment", name="Họp với sếp"))
    turn = ask(use_case)
    assert turn.kind is TurnKind.ANSWER
    assert turn.action is None


def test_move_appointment_keeps_duration_and_exposes_old_time():
    use_case, *_ = setup(
        pick("update_appointment", name="Họp khách", start_time="17:00")
    )
    turn = ask(use_case)
    assert turn.kind is TurnKind.CONFIRM
    assert turn.action.type is ActionType.UPDATE_APPOINTMENT
    assert turn.action.task_id == UUID(int=43)
    assert turn.action.previous_start == at(16)
    assert turn.action.appointment_start == at(17)
    assert turn.action.appointment_end == at(18)


def test_delete_requires_confirmation_for_a_fixed_task():
    use_case, *_ = setup(pick("delete_appointment", name="Họp khách"))
    turn = ask(use_case)
    assert turn.kind is TurnKind.CONFIRM
    assert turn.action.type is ActionType.DELETE_APPOINTMENT
    assert turn.action.task_id == UUID(int=43)


def test_delete_rejects_a_flexible_task_or_wrong_date():
    other_day = (NOW.date() + timedelta(days=1)).isoformat()
    use_case, *_ = setup(
        pick("delete_appointment", name="Viết blog"),
        pick("delete_appointment", name="Họp khách", appointment_date=other_day),
    )
    assert ask(use_case).action is None
    assert ask(use_case).action is None
