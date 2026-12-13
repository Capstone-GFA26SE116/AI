"""Shared workbook/context fixtures for import v2. No database access."""

from dataclasses import replace
from datetime import UTC, datetime, time
from io import BytesIO
from uuid import UUID
from zoneinfo import ZoneInfo

from openpyxl import Workbook

from metanoia_ai.domain.free_time import DailyBreak
from metanoia_ai.domain.import_batch import Interval, SourceRef
from metanoia_ai.domain.import_schedule import ImportContext, ImportSchedulingPolicy
from metanoia_ai.domain.models import WorkingHours
from metanoia_ai.infrastructure.files.batch_excel import read_batch_file

NOW = datetime(2026, 12, 14, 1, tzinfo=UTC)  # Monday, 08:00 user time.
ZONE = ZoneInfo("Asia/Ho_Chi_Minh")
DOMAIN = UUID(int=41)
USER = UUID(int=99)
DOMAINS = {DOMAIN: "Coding"}
POLICY = ImportSchedulingPolicy(breaks=(DailyBreak(time(12), time(13)),))


def workbook(
    name="A",
    *,
    tasks=None,
    slots=None,
    start="2026-12-01",
    deadline="2026-12-15",
    schedule=True,
    mutate=None,
):
    book = Workbook()
    project = book.active
    project.title = "Project"
    for row in [
        ("Field", "Value"),
        ("Project Name", name),
        ("Description", "Test"),
        ("Start Date", start),
        ("Deadline", deadline),
    ]:
        project.append(row)
    sheet = book.create_sheet("Tasks")
    sheet.append(
        ["Task ID", "Milestone", "Task Name", "Domain", "Duration (h)", "Deadline"]
    )
    for row in (
        tasks if tasks is not None else [("T01", "M1", "Code", "Coding", 2, deadline)]
    ):
        sheet.append(row)
    if schedule:
        sheet = book.create_sheet("Schedule")
        sheet.append(["Task ID", "Date", "Start Time", "End Time", "Slot Type"])
        for row in slots or []:
            sheet.append(row)
    if mutate:
        mutate(book)
    data = BytesIO()
    book.save(data)
    book.close()
    return data.getvalue()


def parsed(name="A", **kwargs):
    return read_batch_file(workbook(name, **kwargs), f"{name}.xlsx")


def context(*, busy=None, free=True):
    return ImportContext(
        WorkingHours(ZONE, time(8), time(17), False, 0), busy or [], {}, {}, True, free
    )


def system(start=8, end=10, ref="meeting"):
    return Interval(
        f"system:{ref}",
        "",
        "",
        datetime(2026, 12, 14, start, tzinfo=ZONE),
        datetime(2026, 12, 14, end, tzinfo=ZONE),
        "Fixed",
        SourceRef("", "", "system", 0),
    )


def abc():
    return [
        parsed(
            "A",
            tasks=[
                ("T01", "M1", "API", "Coding", 2, "2026-12-14"),
                ("T02", "M1", "Tests", "Coding", 2, "2026-12-15"),
            ],
            slots=[
                ("T01", "2026-12-14", "08:00", "10:00", "Flexible"),
                ("T02", "2026-12-14", "09:00", "11:00", "Flexible"),
            ],
        ),
        parsed("B", slots=[("T01", "2026-12-14", "10:00", "12:00", "Flexible")]),
        parsed("C", slots=[("T01", "2026-12-14", "10:00", "12:00", "Flexible")]),
    ]


class ContextReader:
    def __init__(self, data=None):
        self.data = data or context()
        self.reads = []

    async def read(self, user, start, end, now):
        self.reads.append((user, start, end, now))
        return replace(self.data)
