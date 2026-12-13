"""Bounded deterministic parser for the single-project v2 workbook."""

from datetime import date, datetime, time
from hashlib import sha256
from io import BytesIO
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import InvalidFileException

from metanoia_ai.domain.import_batch import ImportFile, ImportRow, SourceRef

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_TOTAL_BYTES = 50 * 1024 * 1024
MAX_FILES = 10
MAX_ROWS = 5000
MAX_TOTAL_ROWS = 20000
MAX_CELL_CHARS = 4096
PROJECT_FIELDS = {
    "Project Name": "name",
    "Description": "description",
    "Start Date": "start_date",
    "Deadline": "deadline",
}
TASK_HEADERS = {
    "Task ID": "task_id",
    "Milestone": "milestone",
    "Task Name": "name",
    "Domain": "domain",
    "Duration (h)": "duration_hours",
    "Deadline": "deadline",
    "Milestone Deadline": "milestone_deadline",
}
SLOT_HEADERS = {
    "Task ID": "task_id",
    "Date": "date",
    "Start Time": "start_time",
    "End Time": "end_time",
    "Slot Type": "slot_type",
}


class BatchWorkbookError(ValueError):
    pass


def cell_text(value: object) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat() if value.time() == time() else value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, time):
        return (
            value.strftime("%H:%M")
            if value.second == value.microsecond == 0
            else value.isoformat()
        )
    return "" if value is None else str(value).strip()


def read_batch_file(data: bytes, filename: str, occurrence: int = 0) -> ImportFile:
    """Invalid files remain selectable/excludable diagnostics, never partial data."""
    digest = sha256(data).hexdigest()
    file_id = f"{digest[:24]}-{occurrence}"
    filename = filename.replace("\\", "/").rsplit("/", 1)[-1][:255]
    try:
        if not filename.lower().endswith(".xlsx"):
            raise BatchWorkbookError("XLSX_REQUIRED")
        if len(data) > MAX_FILE_BYTES:
            raise BatchWorkbookError("FILE_TOO_LARGE")
        with ZipFile(BytesIO(data)) as archive:
            entries = archive.infolist()
            if (
                len(entries) > 1000
                or sum(e.file_size for e in entries) > 100 * 1024 * 1024
                or any(e.flag_bits & 1 for e in entries)
                or any("vbaProject" in e.filename for e in entries)
            ):
                raise BatchWorkbookError("UNSAFE_WORKBOOK")
        book = load_workbook(
            BytesIO(data), read_only=True, data_only=False, keep_links=False
        )
        try:
            if not {"Project", "Tasks"} <= set(book.sheetnames) or set(
                book.sheetnames
            ) - {"Project", "Tasks", "Schedule"}:
                raise BatchWorkbookError("INVALID_V2_SHEETS")
            rows = []
            for name in book.sheetnames:
                sheet = book[name]
                if sheet.max_column and sheet.max_column > 64:
                    raise BatchWorkbookError("COLUMN_LIMIT")
                sheet.reset_dimensions()
                table = []
                for number, cells in enumerate(sheet.iter_rows(), 1):
                    if number > MAX_ROWS + 1 or len(cells) > 64:
                        raise BatchWorkbookError("SHEET_LIMIT")
                    values = []
                    for cell in cells:
                        if cell.data_type == "f":
                            raise BatchWorkbookError(
                                f"FORMULA_CELL:{name}!{cell.coordinate}"
                            )
                        text = cell_text(cell.value)
                        if len(text) > MAX_CELL_CHARS:
                            raise BatchWorkbookError("CELL_LIMIT")
                        values.append(text)
                    while values and not values[-1]:
                        values.pop()
                    table.append((number, values))
                if name == "Schedule" and not any(v for _, v in table):
                    continue
                if not table:
                    raise BatchWorkbookError(f"MISSING_HEADER:{name}")
                header = table[0][1]
                if name == "Project":
                    if header != ["Field", "Value"]:
                        raise BatchWorkbookError("INVALID_PROJECT_HEADER")
                    values = {}
                    sources = {}
                    for number, pair in table[1:]:
                        if not pair:
                            continue
                        if len(pair) > 2 or pair[0] not in PROJECT_FIELDS:
                            raise BatchWorkbookError(
                                f"INVALID_PROJECT_FIELD:Project!{number}"
                            )
                        field = PROJECT_FIELDS[pair[0]]
                        if field in values:
                            raise BatchWorkbookError(
                                f"REPEATED_PROJECT_FIELD:Project!{number}"
                            )
                        values[field] = pair[1] if len(pair) > 1 else ""
                        sources[field] = SourceRef(file_id, filename, name, number, "B")
                    rows.append(
                        ImportRow(
                            f"{file_id}:Project:2",
                            "project",
                            SourceRef(file_id, filename, name, 2),
                            values,
                            dict(values),
                            cells=sources,
                        )
                    )
                    continue
                mapping = TASK_HEADERS if name == "Tasks" else SLOT_HEADERS
                required = set(mapping) - (
                    {"Milestone Deadline", "Deadline"} if name == "Tasks" else set()
                )
                if (
                    not required <= set(header)
                    or len(header) != len(set(header))
                    or set(header) - mapping.keys()
                ):
                    raise BatchWorkbookError(f"INVALID_HEADERS:{name}")
                for number, cells in table[1:]:
                    if not cells:
                        continue
                    if len(cells) > len(header):
                        raise BatchWorkbookError(f"EXTRA_CELLS:{name}!{number}")
                    values = {
                        mapping[h]: cells[i] if i < len(cells) else ""
                        for i, h in enumerate(header)
                    }
                    rows.append(
                        ImportRow(
                            f"{file_id}:{name}:{number}",
                            "task" if name == "Tasks" else "slot",
                            SourceRef(file_id, filename, name, number),
                            values,
                            dict(values),
                            cells={
                                mapping[h]: SourceRef(
                                    file_id,
                                    filename,
                                    name,
                                    number,
                                    get_column_letter(i + 1),
                                )
                                for i, h in enumerate(header)
                            },
                        )
                    )
            return ImportFile(file_id, filename, digest, rows)
        finally:
            book.close()
    except BatchWorkbookError as error:
        return ImportFile(file_id, filename, digest, [], str(error))
    except (
        BadZipFile,
        InvalidFileException,
        ParseError,
        OSError,
        ValueError,
        KeyError,
    ):
        return ImportFile(file_id, filename, digest, [], "UNREADABLE_WORKBOOK")
