"""Leader-only readback. Never put these member details in the writer history."""

import re
from collections import Counter, defaultdict
from uuid import UUID

from metanoia_ai.application.ports.group_chat_repository import (
    ChatGroup,
    GroupChatMessage,
    GroupTaskFact,
)
from metanoia_ai.domain.models import Language

HEADINGS = ("Dữ liệu nhóm · ", "Group records · ")


def asks_group_facts(message: str) -> bool:
    text = " ".join(message.casefold().split())
    return bool(
        re.search(
            r"(?:kế hoạch|bản nháp|plan|draft).{0,50}(?:lưu chưa|đã lưu|được lưu|saved|applied)"
            r"|(?:bao nhiêu|how many) (?:công việc|việc|tasks)"
            r"|(?:ai đang phụ trách|ai phụ trách|được giao những|who is assigned|who owns)"
            r"|(?:công việc|việc|tasks?).{0,30}(?:chưa được giao|chưa giao|đã hoàn thành|unassigned|completed)"
            r"|(?:is|was|has) (?:the |this )?(?:latest |last )?(?:draft|plan) (?:been )?saved",
            text,
        )
    )


def duration(minutes: int | None, vi: bool) -> str:
    if minutes is None:
        return "chưa ước tính" if vi else "no estimate"
    hours, rest = divmod(minutes, 60)
    return " ".join(
        filter(
            None,
            [
                f"{hours}h" if hours else "",
                f"{rest}m" if rest or not hours else "",
            ],
        )
    )


def group_answer(
    group: ChatGroup,
    history: list[GroupChatMessage],
    tasks: list[GroupTaskFact],
    message: str,
    language: Language,
) -> str:
    vi = language is Language.VI
    lines = [HEADINGS[0 if vi else 1] + group.name]
    draft = next((m for m in reversed(history) if m.draft), None)
    if draft and draft.is_applied:
        lines.append(
            "Kế hoạch mới nhất đã được lưu vào nhóm."
            if vi
            else "The latest plan was saved to the group."
        )
    elif draft:
        lines.append(
            "Bản nháp mới nhất chưa được đánh dấu đã lưu."
            if vi
            else "The latest draft is not marked as saved."
        )
    else:
        lines.append(
            "Chưa có bản nháp trong cuộc trò chuyện này."
            if vi
            else "No draft in this chat."
        )
    done = sum(t.status == "Done" for t in tasks)
    lines.append(
        f"Nhóm có {len(tasks)} công việc, đã hoàn thành {done}."
        if vi
        else f"{len(tasks)} tasks in the group, {done} completed."
    )
    recent = bool(
        re.search(
            r"vừa bổ sung|mới thêm|vừa thêm|vừa lưu|mới bổ sung|việc mới|new tasks|recently added|just added|tasks added",
            message.casefold(),
        )
    )
    if not recent and group.description:
        lines.append(group.description)
    if not recent and group.deadline:
        lines.append(
            ("Hạn nhóm " if vi else "Group deadline ")
            + group.deadline.strftime("%d/%m/%Y")
        )
    if recent:
        # Historical applied drafts have no task IDs. Report only unambiguous matches.
        if not (
            draft
            and draft.draft
            and draft.is_applied
            and draft.applied_at
            and (draft.applied_at.tzinfo is None) == (draft.created_at.tzinfo is None)
        ):
            return "\n".join(
                lines
                + [
                    "Chưa xác định được các việc vừa thêm."
                    if vi
                    else "Cannot identify the newly added tasks."
                ]
            )
        titles = Counter(
            t.title.strip().casefold()
            for m in draft.draft.draft.milestones
            for t in m.tasks
        )
        candidates = [
            t for t in tasks if draft.created_at <= t.created_at <= draft.applied_at
        ]
        counts = Counter(t.title.strip().casefold() for t in candidates)
        tasks = [
            t
            for t in candidates
            if titles[t.title.strip().casefold()]
            == counts[t.title.strip().casefold()]
            == 1
        ]
        lines.append(
            f"Đối chiếu theo tên và thời điểm tạo, có {len(tasks)} việc khớp bản nháp."
            if vi
            else f"{len(tasks)} tasks match the draft by title and creation time."
        )
    owners = defaultdict[UUID | None, list[GroupTaskFact]](list)
    for task in tasks:
        owners[task.owner_id].append(task)
    for uid, items in owners.items():
        name = items[0].owner or ("Không rõ tên" if vi else "Name unavailable")
        if uid is None:
            name = "Chưa giao" if vi else "Unassigned"
        total = sum(t.minutes or 0 for t in items)
        label = duration(total, vi)
        if any(t.minutes is None for t in items):
            label = "chưa đủ ước tính" if vi else "incomplete estimates"
        lines.append(f"\n{name} · {label}")
        for t in items:
            if recent:
                lines.append(f"• {t.title} · {duration(t.minutes, vi)}")
                continue
            status = (
                {
                    "Done": "Đã hoàn thành",
                    "InProgress": "Đang làm",
                    "ToDo": "Chưa làm",
                }.get(t.status, t.status)
                if vi
                else t.status
            )
            lines.append(
                f"• {t.title} · {duration(t.minutes, vi)} · {status}"
                + (f" · {t.milestone}" if t.milestone else "")
            )
    if tasks and all(t.minutes is not None for t in tasks):
        lines.append(
            ("\nTổng thời lượng " if vi else "\nTotal time ")
            + duration(sum(t.minutes or 0 for t in tasks), vi)
        )
    return "\n".join(lines)
