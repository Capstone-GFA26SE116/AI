from datetime import datetime, time, timedelta
from uuid import uuid4

from metanoia_ai.application.ports.project_chat_repository import RevisionTask
from metanoia_ai.application.ports.reshuffle_repository import (
    CalendarData,
    CalendarSlot,
    FixedTask,
)
from metanoia_ai.application.project_revision_preview import PreviewProjectRevision
from metanoia_ai.application.use_cases.reshuffle import ReshuffleSettings
from metanoia_ai.domain.models import WorkingHours
from metanoia_ai.domain.overrun_plan import SlotState
from metanoia_ai.domain.project_discussion import ChatMode
from tests.unit.application.fakes import FakeLLMClient
from tests.unit.application.test_project_chat import NOW, SAIGON, World, run


def at(day, hour):
    return datetime(2026, 10, day, hour, tzinfo=SAIGON)


class RevisionSources:
    def __init__(self, world, tasks, slots=(), fixed=()):
        self.world = world
        self.tasks = tasks
        self.data = CalendarData(
            WorkingHours(SAIGON, time(9), time(17), False, 10), slots, fixed, ()
        )
        self.calendar_reads = 0

    async def revision_tasks(self, user_id, project_id):
        assert (
            user_id == self.world.user and project_id == self.world.project.project_id
        )
        return self.tasks

    async def get_calendar(self, user_id, start, end):
        assert user_id == self.world.user
        assert start == NOW and end == NOW + timedelta(days=7)
        self.calendar_reads += 1
        return self.data


def preview(world, sources, message):
    llm = FakeLLMClient()
    use_case = world.use_case(llm)
    use_case.revision_preview = PreviewProjectRevision(
        sources, sources, ReshuffleSettings(5, 7)
    )
    turn = run(
        use_case.execute(world.user, world.chat_id, message, mode=ChatMode.DISCUSS)
    )
    assert llm.prompts == []
    assert world.calls_used == 0
    assert world.repo.new_tasks == []
    assert turn.ai_message.draft is None
    return turn.ai_message.content


def task(title, status="Scheduled", *, slot_ends=()):
    return RevisionTask(uuid4(), title, "Flexible", status, at(23, 17), slot_ends)


def slot(task, start, *, deadline=None, state=SlotState.APPROVED):
    return CalendarSlot(
        uuid4(),
        task.title,
        start,
        start + timedelta(hours=1),
        state,
        False,
        deadline or task.deadline,
        state is SlotState.IN_PROGRESS,
        task_id=task.task_id,
    )


def test_day_preview_keeps_other_projects_and_protected_work_untouched():
    world = World()
    movable = task("Dựng trang")
    finished = task("Việc đã xong", "Done")
    running = task("Việc đang chạy", "InProgress")
    other = task("Việc dự án khác")
    sources = RevisionSources(
        world,
        [movable, finished, running],
        slots=(
            slot(movable, at(19, 9)),
            slot(finished, at(19, 10), state=SlotState.DONE),
            slot(running, at(19, 11), state=SlotState.IN_PROGRESS),
            slot(other, at(19, 14)),
            slot(other, at(20, 9)),
        ),
        fixed=(FixedTask(uuid4(), "Họp", at(20, 10), at(20, 11), False, False),),
    )
    result = preview(world, sources, "Ngày 19/10 mình bận đột xuất cả ngày")

    assert "Dựng trang: 19/10 09:00 → 20/10 11:00–12:00" in result
    assert "Giữ nguyên 1 khung" in result
    assert "Việc dự án khác" not in result
    assert "Việc đã xong" not in result
    assert sources.calendar_reads == 1


def test_day_preview_warns_when_no_slot_fits_after_the_busy_day():
    world = World()
    item = task("Dựng trang")
    source = RevisionSources(
        world, [item], slots=(slot(item, at(19, 9), deadline=at(19, 17)),)
    )

    result = preview(world, source, "Bận ngày 2026-10-19")

    assert "0 khung đề xuất" in result
    assert "1 khung chưa tìm được chỗ" in result


def test_task_preview_keeps_completed_or_ambiguous_work_and_reports_deadline_conflicts():
    world = World()
    source = RevisionSources(
        world,
        [
            task("Mục trùng"),
            task("Mục trùng"),
            task("Mục đã xong", "Done"),
            task("Dựng trang", slot_ends=(at(21, 11),)),
        ],
    )
    assert "nhiều việc trùng tên" in preview(
        world, source, "Xem trước bỏ việc: Mục trùng"
    )
    assert "giữ nguyên" in preview(world, source, "Xem trước bỏ việc: Mục đã xong")
    assert "chưa tìm thấy" in preview(
        world, source, "Xem trước bỏ việc: Việc ngoài dự án"
    )
    assert "chọn Skipped" in preview(world, source, "Xem trước bỏ việc: Dựng trang")
    result = preview(world, source, "Xem trước đổi hạn: Dựng trang = 2026-10-20")
    assert "23/10/2026 → 20/10/2026" in result
    assert "1 khung giờ kết thúc sau hạn mới" in result
    assert source.calendar_reads == 0
