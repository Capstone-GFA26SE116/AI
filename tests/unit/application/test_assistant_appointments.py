from datetime import timedelta
from uuid import UUID

import pytest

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


def test_iphone_repro_creates_preview_without_waiting_for_model():
    use_case, _, _quota, llm, *_ = setup(local=True)
    turn = ask(
        use_case,
        "Thêm cuộc hẹn Gặp khách hàng ngày mai từ 7 giờ sáng đến 9 giờ sáng",
    )
    assert turn.kind is TurnKind.CONFIRM
    assert turn.action.type is ActionType.ADD_APPOINTMENT
    preview = turn.action.preview
    assert preview.title == "Gặp khách hàng"
    assert preview.plan.block.start == at(7) + timedelta(days=1)
    assert preview.plan.block.end == at(9) + timedelta(days=1)
    assert llm.prompts == []


def test_recognizes_mixed_spoken_and_numeric_hours_with_trailing_morning():
    use_case, *_ = setup(local=True)
    turn = ask(use_case, "Thêm cuộc hẹn Gặp khách hàng ngày mai 7h tới 09.00 sáng")
    assert turn.action.preview.plan.block.start.hour == 7
    assert turn.action.preview.plan.block.end.hour == 9


def test_iphone_appointment_accepts_period_after_hour_and_date_last():
    use_case, _, _quota, llm, *_ = setup(local=True)
    turn = ask(
        use_case,
        "Thêm lịch học tiếng Anh từ 1 giờ chiều tới 03. chiều ngày 17 tháng 12",
    )

    assert turn.kind is TurnKind.CONFIRM
    assert turn.action.type is ActionType.ADD_APPOINTMENT
    preview = turn.action.preview
    assert preview.title == "học tiếng Anh"
    assert preview.plan.block.start == at(13).replace(month=12, day=17)
    assert preview.plan.block.end == at(15).replace(month=12, day=17)
    assert llm.prompts == []


def test_requests_hours_without_asking_again_for_known_title_and_day():
    use_case, _, _quota, llm, *_ = setup(local=True)
    turn = ask(use_case, "Thêm cuộc hẹn Gặp khách hàng ngày mai từ 7 giờ tới 9 giờ")
    assert turn.action is None
    assert "giờ bắt đầu" in turn.reply
    assert "tên cuộc hẹn" not in turn.reply
    assert "ngày hẹn" not in turn.reply
    assert llm.prompts == []


@pytest.mark.parametrize(
    ("request_text", "title"),
    [
        (
            "Chiều nay thêm lịch họp với tem từ 1.00 chiều tới 03.00 chiều",
            "họp với tem",
        ),
        ("Chiều nay, tạo lịch hẹn Họp nhóm từ 1 đến 3.", "Họp nhóm"),
        ("Thêm lịch Họp nhóm chiều nay từ 13:00 đến 15:00", "Họp nhóm"),
    ],
)
def test_spoken_appointment_with_natural_word_order(request_text, title):
    use_case, _, _quota, llm, *_ = setup(local=True)

    turn = ask(use_case, request_text)

    assert turn.kind is TurnKind.CONFIRM
    assert turn.action.type is ActionType.ADD_APPOINTMENT
    preview = turn.action.preview
    assert preview.title == title
    assert preview.plan.block.start == at(13)
    assert preview.plan.block.end == at(15)
    assert preview.plan.moves == ()
    assert llm.prompts == []
