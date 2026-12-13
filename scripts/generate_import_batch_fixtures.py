"""Generate v2 template and A/B/C demo workbooks without accessing any service."""

import argparse
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.comments import Comment


def save_workbook(
    path: Path,
    name: str,
    start: date,
    deadline: date,
    tasks: list[tuple],
    slots: list[tuple],
) -> None:
    book = Workbook()
    sheet = book.active
    sheet.title = "Project"
    for row in [
        ("Field", "Value"),
        ("Project Name", name),
        ("Description", "Import v2 example"),
        ("Start Date", start),
        ("Deadline", deadline),
    ]:
        sheet.append(row)
    sheet["B2"].comment = Comment(
        "Exactly one project per workbook. Rename before importing.", "METANOIA"
    )
    sheet = book.create_sheet("Tasks")
    sheet.append(
        ["Task ID", "Milestone", "Task Name", "Domain", "Duration (h)", "Deadline"]
    )
    for row in tasks:
        sheet.append(row)
    sheet["D1"].comment = Comment(
        "Replace example domain with an active domain returned by preview.", "METANOIA"
    )
    sheet = book.create_sheet("Schedule")
    sheet.append(["Task ID", "Date", "Start Time", "End Time", "Slot Type"])
    for row in slots:
        sheet.append(row)
    sheet["A1"].comment = Comment(
        "Schedule is optional. Reference Task ID from Tasks. Use Fixed or Flexible explicitly.",
        "METANOIA",
    )
    for sheet in book:
        sheet.freeze_panes = "A2"
        for column in "ABCDEF":
            sheet.column_dimensions[column].width = 24
        for row in sheet:
            for cell in row:
                if isinstance(cell.value, date):
                    cell.number_format = "yyyy-mm-dd"
    book.save(path)
    book.close()


def generate(output: Path, base: date, domain: str = "Coding") -> None:
    output.mkdir(parents=True, exist_ok=True)
    next_day = base + timedelta(days=1)
    while next_day.weekday() > 4:
        next_day += timedelta(days=1)
    start = base - timedelta(days=2)
    save_workbook(
        output / "METANOIA_Import_v2.xlsx",
        "Example project",
        start,
        next_day,
        [("T01", "Milestone 1", "Example task", domain, 2, next_day)],
        [],
    )
    save_workbook(
        output / "Project_A.xlsx",
        "A",
        start,
        next_day,
        [
            ("T01", "Backend", "Coding API", domain, 2, base),
            ("T02", "Backend", "Testing API", domain, 2, next_day),
        ],
        [
            ("T01", base, "08:00", "10:00", "Flexible"),
            ("T02", base, "09:00", "11:00", "Flexible"),
        ],
    )
    for name in ("B", "C"):
        save_workbook(
            output / f"Project_{name}.xlsx",
            name,
            start,
            next_day,
            [
                (
                    "T01",
                    "Milestone 1",
                    "Design UI" if name == "B" else "Write Report",
                    domain,
                    2,
                    base,
                )
            ],
            [("T01", base, "10:00", "12:00", "Flexible")],
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("demo/files/import-batch"))
    parser.add_argument("--base-date", type=date.fromisoformat)
    parser.add_argument("--domain", default="Coding")
    parser.add_argument("--timezone", default="Asia/Ho_Chi_Minh")
    args = parser.parse_args()
    base = args.base_date or datetime.now(ZoneInfo(args.timezone)).date() + timedelta(
        days=1
    )
    while base.weekday() > 4:
        base += timedelta(days=1)
    generate(args.output, base, args.domain)
