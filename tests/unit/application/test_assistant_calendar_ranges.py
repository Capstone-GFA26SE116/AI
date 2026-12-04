from datetime import datetime, timedelta

import pytest

from metanoia_ai.application.use_cases.assistant_turn import HistoryLine, TurnKind
from metanoia_ai.domain.assistant_tools import ToolName
from metanoia_ai.domain.spoken_period import explicit_calendar_query
from tests.unit.application.test_assistant_turn import VN, ask, pick, setup


@pytest.mark.parametrize(
    "spoken",
    [
        "ngay 7 thang 12 tui co lich nhu the nao",
        "Lịch ngày 7/12 của tôi",
        "Xem lịch 2026-12-07",
    ],
)
def test_looks_up_spoken_date_instead_of_today(monkeypatch, spoken):
    use_case, repo, _, llm, *_ = setup(local=True)
    monkeypatch.setattr(use_case, "now", lambda: datetime(2026, 12, 4, 20, tzinfo=VN))

    turn = ask(use_case, spoken)

    start = datetime(2026, 12, 7, tzinfo=VN)
    assert repo.schedule_reads == [(start, start + timedelta(days=1))]
    assert turn.tool is ToolName.SCHEDULE_FOR
    assert turn.reply == "Ngày 07/12/2026 bạn chưa có lịch nào."
    assert llm.prompts == []


def test_lists_this_week_and_labels_each_item():
    use_case, repo, _, llm, *_ = setup(local=True)
    turn = ask(use_case, "liệt kê những gì tuần này tui phải làm")

    start, end = repo.schedule_reads[0]
    assert start.weekday() == 0 and (end - start).days == 7
    assert f"Tuần {start:%d/%m}–{end - timedelta(days=1):%d/%m/%Y}" in turn.reply
    assert "Viết blog" in turn.reply
    assert "Đề xuất" not in turn.reply
    assert llm.prompts == []


def test_next_week_crosses_year_using_local_calendar():
    now = datetime(2026, 12, 31, tzinfo=VN)
    query = explicit_calendar_query("lịch tuần sau", now)
    assert query.week
    assert query.window.start == datetime(2027, 1, 4, tzinfo=VN)
    assert query.window.end == datetime(2027, 1, 11, tzinfo=VN)


@pytest.mark.parametrize(
    "spoken",
    [
        "Lịch ngày 31/2",
        "Lịch ngày 7",
        "Lịch ngày 7/12 hay ngày 8/12",
    ],
)
def test_ambiguous_or_invalid_date_asks_without_querying_today(spoken):
    use_case, repo, *_ = setup(local=True)
    turn = ask(use_case, spoken)
    assert turn.kind is TurnKind.CLARIFY
    assert "Bạn muốn xem lịch ngày nào?" in turn.reply
    assert repo.schedule_reads == []


def test_calendar_read_does_not_intercept_appointment_command():
    use_case, repo, _, llm, *_ = setup(pick("delete_appointment", name="Họp khách"))
    turn = ask(use_case, "Xóa lịch hẹn Họp khách ngày 7/12")
    assert turn.tool is ToolName.DELETE_APPOINTMENT
    assert len(llm.prompts) == 1
    assert repo.schedule_reads


def test_date_only_answer_after_clarification():
    use_case, repo, *_ = setup(local=True)
    clarification = ask(use_case, "Lịch ngày 7")
    turn = ask(
        use_case, "7/12", history=(HistoryLine("assistant", clarification.reply),)
    )
    assert turn.kind is TurnKind.ANSWER
    assert "07/12" in turn.reply
    assert repo.schedule_reads[0][0].day == 7
