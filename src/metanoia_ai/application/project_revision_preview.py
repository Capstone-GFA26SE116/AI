"""Read-only project changes shown in the existing project chat."""

import re
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from uuid import UUID

from metanoia_ai.application.ports.project_chat_repository import (
    ChatProject,
    ProjectChatRepository,
    RevisionTask,
)
from metanoia_ai.application.ports.reshuffle_repository import ReshuffleRepository
from metanoia_ai.application.use_cases.reshuffle import ReshuffleSettings, to_calendar
from metanoia_ai.domain.free_time import break_ranges
from metanoia_ai.domain.models import TimeRange
from metanoia_ai.domain.overrun_plan import BUSY_STATES, SlotState
from metanoia_ai.domain.project_breakdown import same_title_key, task_deadline
from metanoia_ai.domain.reshuffle import Rules, overlaps, plan_insert

_TASK_REQUEST = re.compile(r"^xem trước (bỏ việc|đổi hạn)\s*:\s*(.+)$", re.IGNORECASE)
_DAY_REQUEST = re.compile(
    r"^(?:bận (?:cả )?ngày\s+(?P<after>\S+)|"
    r"ngày\s+(?P<before>\S+)\s+(?:(?:tôi|tui|mình|em)\s+)?bận\b)",
    re.IGNORECASE,
)
_SLASH_DATE = re.compile(r"^(\d{1,2})/(\d{1,2})(?:/(\d{4}))?$")
MAX_LINES = 8


def parse_day(value: str, current_year: int) -> date | None:
    value = value.strip(" .,!?")
    short = _SLASH_DATE.fullmatch(value)
    try:
        if short:
            day, month, year = short.groups()
            return date(int(year or current_year), int(month), int(day))
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return date.fromisoformat(value)
    except ValueError:
        return None
    return None


class PreviewProjectRevision:
    def __init__(
        self,
        projects: ProjectChatRepository,
        calendar: ReshuffleRepository,
        settings: ReshuffleSettings,
    ) -> None:
        self.projects = projects
        self.calendar = calendar
        self.settings = settings

    async def execute(
        self, user_id: UUID, project: ChatProject, text: str, now: datetime
    ) -> str | None:
        text = " ".join(text.split())
        task_request = _TASK_REQUEST.match(text)
        day_request = _DAY_REQUEST.match(text)
        if task_request is None and day_request is None:
            return None
        tasks = await self.projects.revision_tasks(user_id, project.project_id)
        now = now.astimezone(project.time_zone)
        if task_request is not None:
            command, payload = task_request.groups()
            return self._task_preview(tasks, project, command.casefold(), payload, now)
        assert day_request is not None
        day = parse_day(day_request["after"] or day_request["before"], now.year)
        return await self._day_preview(user_id, tasks, day, now)

    @staticmethod
    def _task_preview(
        tasks: list[RevisionTask],
        project: ChatProject,
        command: str,
        payload: str,
        now: datetime,
    ) -> str:
        if command == "đổi hạn":
            title, _, value = payload.partition("=")
            day = parse_day(value, now.year)
            if day is None or day < now.date():
                return "Nhập tên việc và hạn hợp lệ, ví dụ: Xem trước đổi hạn: Thiết kế = 2026-12-30."
        else:
            title, day = payload, None
        matches = [
            task
            for task in tasks
            if same_title_key(task.title) == same_title_key(title)
        ]
        if not matches:
            return "Mình chưa tìm thấy việc có tên đó trong dự án này."
        if len(matches) > 1:
            return "Dự án có nhiều việc trùng tên. Mở danh sách công việc để chọn đúng việc cần sửa."
        task = matches[0]
        if task.task_type != "Flexible" or task.status not in {"ToDo", "Scheduled"}:
            return (
                f"Mình giữ nguyên “{task.title}”. Chỉ xem trước thay đổi cho việc linh hoạt "
                "đang mở và chưa bắt đầu."
            )
        slots = [end for end in task.scheduled_until if end > now]
        if day is None:
            extra = (
                f" Việc có {len(slots)} khung tương lai cần kiểm tra." if slots else ""
            )
            return (
                f"Xem trước bỏ việc “{task.title}”.{extra}\n"
                "Để áp dụng và giữ lịch sử, mở chi tiết việc rồi chọn Skipped."
            )
        if project.deadline is not None and day > project.deadline:
            return "Hạn mới nằm sau hạn của dự án. Hãy chọn ngày khác hoặc cập nhật hạn dự án trước."
        new_deadline = task_deadline(day, project.time_zone)
        old = (
            task.deadline.astimezone(project.time_zone).strftime("%d/%m/%Y")
            if task.deadline
            else "chưa có"
        )
        conflicts = sum(end > new_deadline for end in slots)
        warning = (
            f" Có {conflicts} khung giờ kết thúc sau hạn mới. Hãy điều chỉnh lịch trước."
            if conflicts
            else " Có thể đổi hạn ở màn hình chi tiết công việc."
        )
        return f"Xem trước đổi hạn “{task.title}”: {old} → {day:%d/%m/%Y}.{warning}"

    async def _day_preview(
        self, user_id: UUID, tasks: list[RevisionTask], day: date | None, now: datetime
    ) -> str:
        window_days = self.settings.window_days
        zone = now.tzinfo
        if (
            day is None
            or day < now.date()
            or day >= now.date() + timedelta(days=window_days)
        ):
            return f"Nhập ngày bận từ hôm nay trong phạm vi {window_days} ngày, theo dạng YYYY-MM-DD."
        start = datetime.combine(day, time.min, zone)
        block = TimeRange(start, start + timedelta(days=1))
        data = await self.calendar.get_calendar(
            user_id, now, now + timedelta(days=window_days)
        )
        if data is None:
            return "Mình chưa đọc được lịch của bạn để gợi ý dời giờ."
        task_ids = {task.task_id for task in tasks}
        eligible = {
            task.task_id
            for task in tasks
            if task.task_type == "Flexible" and task.status in {"ToDo", "Scheduled"}
        }
        calendar = to_calendar(
            data, break_ranges(data.hours, now, window_days, self.settings.breaks)
        )
        targets = tuple(
            slot
            for slot in calendar.movable
            if slot.task_id in eligible
            and slot.deadline is not None
            and slot.time.start >= now
            and overlaps(slot.time, block)
        )
        target_ids = {slot.slot_id for slot in targets}
        protected = sum(
            slot.task_id in task_ids
            and slot.slot_id not in target_ids
            and not slot.is_group
            and slot.state in BUSY_STATES
            and slot.state is not SlotState.DONE
            and overlaps(TimeRange(slot.start, slot.end), block)
            for slot in data.slots
        )
        if not targets:
            summary = (
                "Dự án này không có khung linh hoạt chưa bắt đầu để dời trong ngày đó."
            )
            return (
                f"{summary} Giữ nguyên {protected} khung đã có."
                if protected
                else summary
            )
        calendar = replace(
            calendar,
            movable=targets,
            other_busy=(
                *calendar.other_busy,
                *(
                    slot.time
                    for slot in calendar.movable
                    if slot.slot_id not in target_ids
                ),
            ),
        )
        plan = plan_insert(
            block, calendar, Rules(now, self.settings.round_minutes, window_days)
        )
        lines = [
            f"Xem trước dời lịch dự án ngày {day:%d/%m/%Y}. Có {len(plan.moves)} khung đề xuất."
        ]
        for move in plan.moves[:MAX_LINES]:
            old = move.old.start.astimezone(zone)
            new = move.new.start.astimezone(zone)
            end = move.new.end.astimezone(zone)
            lines.append(
                f"• {move.title}: {old:%d/%m %H:%M} → {new:%d/%m %H:%M}–{end:%H:%M}"
            )
        if len(plan.moves) > MAX_LINES:
            lines.append(f"Còn {len(plan.moves) - MAX_LINES} khung đề xuất khác.")
        if plan.not_placed:
            lines.append(f"{len(plan.not_placed)} khung chưa tìm được chỗ trước hạn.")
        if protected:
            lines.append(f"Giữ nguyên {protected} khung cố định hoặc không thể dời.")
        lines.append(
            "Đây là bản xem trước. Bạn có thể mở Schedule & Tasks để chỉnh các khung đã chọn."
        )
        return "\n".join(lines)
