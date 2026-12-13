"""Recognize explicit actions in typed project-chat messages."""

import re
import unicodedata
from enum import StrEnum


class ProjectChatIntent(StrEnum):
    DISCUSS = "discuss"
    PLAN = "plan"
    PRELIMINARY = "preliminary"
    SCHEDULE = "schedule"


_LEAD_IN = re.compile(
    r"^(?:(?:ừ|ok(?:ay)?|vậy|giờ|bây giờ|hãy|cứ|please|now|then|"
    r"bạn có thể|bạn|can you|could you|would you|"
    r"(?:giúp|hỗ trợ) (?:tôi|mình|tui|em)|help me|"
    r"tôi muốn|mình muốn|tui muốn|i want you to)[, ]+)+"
)
_PRELIMINARY = re.compile(
    r"^(?:(?:lên|tạo|lập|cho (?:tôi|mình|tui)) (?:một )?"
    r"(?:khung|bản nháp|kế hoạch) (?:sơ bộ|mẫu|tạm)|"
    r"(?:draft|make|create|give me) (?:me )?(?:a )?"
    r"(?:rough|preliminary|provisional) (?:outline|draft|plan))\b"
)
_PLAN = re.compile(
    r"^(?:(?:lên|lập|tạo|cập nhật)(?: (?:giúp|cho) (?:tôi|mình|tui|em))? "
    r"(?:kế hoạch|bản nháp)|chia dự án thành (?:các )?(?:cột mốc|công việc)|"
    r"(?:draft|create|make|update) (?:a |the |my )?(?:project )?(?:plan|draft)|"
    r"plan (?:this|the|my) project)\b"
)
_SCHEDULE = re.compile(
    r"^(?:xếp lịch|sắp xếp lịch|đề xuất lịch|schedule (?:the |my |these |this )?"
    r"(?:project|work|tasks?))\b"
)
_EXPLANATION = re.compile(
    r"^(?:lên kế hoạch|lập kế hoạch|xếp lịch|sắp xếp lịch|đề xuất lịch) "
    r"(?:là gì|như thế nào|thế nào|sao cho|có nghĩa là|có tự động|"
    r"mất bao lâu|cần gì|có cần|gồm những gì)\b"
)
_HOLD_DRAFT = re.compile(
    r"\b(?:chỉ bàn bạc|chỉ thảo luận|chưa cần (?:tạo|lên|lập)|"
    r"đừng (?:tạo|lên|lập|xếp)|discuss only|do not (?:draft|plan|schedule)|"
    r"don't (?:draft|plan|schedule))\b"
)


def project_chat_intent(text: str) -> ProjectChatIntent:
    normalized = " ".join(unicodedata.normalize("NFC", text).casefold().split())
    request = _LEAD_IN.sub("", normalized, count=1)
    if _HOLD_DRAFT.search(request) or _EXPLANATION.match(request):
        return ProjectChatIntent.DISCUSS
    if _PRELIMINARY.match(request):
        return ProjectChatIntent.PRELIMINARY
    if _PLAN.match(request):
        return ProjectChatIntent.PLAN
    if _SCHEDULE.match(request) and not re.search(
        r"\b(?:lại|dời|đổi lịch|hủy lịch|reschedule|move|cancel)\b", request
    ):
        return ProjectChatIntent.SCHEDULE
    return ProjectChatIntent.DISCUSS
