from dataclasses import replace
from datetime import date, time
from io import BytesIO
from zipfile import ZipFile

import pytest

from metanoia_ai.domain.import_batch import validate_files
from metanoia_ai.infrastructure.files.batch_excel import read_batch_file
from tests.import_batch_fixtures import DOMAINS, NOW, ZONE, parsed, workbook


def test_optional_and_empty_schedule_and_original_values():
    for schedule in (True, False):
        file = parsed(schedule=schedule)
        projects, slots, issues = validate_files([file], DOMAINS, ZONE, NOW)
        assert not file.error and not issues and not slots
        assert len(projects[0].tasks) == 1
        assert projects[0].row.original["start_date"] == "2026-12-01"


@pytest.mark.parametrize(
    "mutate,code",
    [
        (
            lambda b: b["Project"].append(["Project Name", "Second"]),
            "REPEATED_PROJECT_FIELD",
        ),
        (lambda b: setattr(b["Tasks"]["C2"], "value", "=1+1"), "FORMULA_CELL"),
        (lambda b: setattr(b["Tasks"]["A1"], "value", "Wrong"), "INVALID_HEADERS"),
        (
            lambda b: setattr(b["Project"]["A1"], "value", "Wrong"),
            "INVALID_PROJECT_HEADER",
        ),
        (lambda b: b.create_sheet("Projects"), "INVALID_V2_SHEETS"),
        (lambda b: setattr(b["Tasks"].cell(2, 65), "value", "x"), "COLUMN_LIMIT"),
        (lambda b: setattr(b["Tasks"]["C2"], "value", "x" * 4097), "CELL_LIMIT"),
        (lambda b: setattr(b["Tasks"].cell(5002, 1), "value", "x"), "SHEET_LIMIT"),
        (lambda b: setattr(b["Tasks"].cell(2, 7), "value", "extra"), "EXTRA_CELLS"),
    ],
)
def test_rejects_unsafe_or_wrong_structure(mutate, code):
    file = parsed(mutate=mutate)
    assert file.error.startswith(code)
    assert not file.rows


def test_bad_upload_types_and_bounded_archive():
    assert read_batch_file(b"bad", "bad.xlsx").error == "UNREADABLE_WORKBOOK"
    assert read_batch_file(b"bad", "bad.xls").error == "XLSX_REQUIRED"
    assert (
        read_batch_file(b"x" * (20 * 1024 * 1024 + 1), "bad.xlsx").error
        == "FILE_TOO_LARGE"
    )
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        for i in range(1001):
            archive.writestr(str(i), "")
    assert read_batch_file(data.getvalue(), "bad.xlsx").error == "UNSAFE_WORKBOOK"


def test_excel_cells_and_multiple_slots_preserve_task_identity():
    file = parsed(
        slots=[
            ("T01", date(2026, 12, 14), time(8), time(9), "Flexible"),
            ("T01", date(2026, 12, 14), time(10), time(11), "Flexible"),
        ]
    )
    projects, slots, issues = validate_files([file], DOMAINS, ZONE, NOW)
    assert not issues
    assert len(projects[0].tasks) == 1 and len(slots) == 2
    assert sum(s.minutes for s in slots) == 120


@pytest.mark.parametrize(
    "field,value,code",
    [
        ("domain", "Unknown", "INVALID_DOMAIN"),
        ("duration_hours", "0", "INVALID_TASK"),
        ("duration_hours", "-1", "INVALID_TASK"),
        ("duration_hours", "0.001", "INVALID_TASK"),
        ("duration_hours", "NaN", "INVALID_TASK"),
        ("deadline", "01/02/2027", "INVALID_TASK"),
        ("deadline", "2027-01-01", "INVALID_TASK"),
    ],
)
def test_row_validation(field, value, code):
    file = parsed()
    row = file.rows[1]
    changed = replace(row, values={**row.values, field: value})
    _, _, issues = validate_files(
        [replace(file, rows=[file.rows[0], changed])], DOMAINS, ZONE, NOW
    )
    assert code in {i.code for i in issues}


def test_duplicate_files_can_be_excluded_or_explicitly_created_new():
    data = workbook()
    first = read_batch_file(data, "a.xlsx")
    second = read_batch_file(data, "a-copy.xlsx", 1)
    assert first.file_id != second.file_id
    assert "DUPLICATE_FILE" in {
        i.code for i in validate_files([first, second], DOMAINS, ZONE, NOW)[2]
    }
    assert "DUPLICATE_FILE" not in {
        i.code
        for i in validate_files(
            [first, replace(second, create_new=True)], DOMAINS, ZONE, NOW
        )[2]
    }
    assert (
        len(
            validate_files(
                [first, replace(second, selected=False)], DOMAINS, ZONE, NOW
            )[0]
        )
        == 1
    )


def test_duplicate_task_id_and_unknown_schedule_reference():
    file = parsed(
        tasks=[
            ("T01", "M1", "One", "Coding", 1, ""),
            ("T01", "M1", "Two", "Coding", 1, ""),
        ],
        slots=[("missing", "2026-12-14", "08:00", "09:00", "Flexible")],
    )
    codes = [i.code for i in validate_files([file], DOMAINS, ZONE, NOW)[2]]
    assert codes.count("DUPLICATE_TASK_REF") == 2 and "UNKNOWN_TASK_REF" in codes


def test_project_field_issue_points_to_actual_value_cell():
    file = parsed(deadline="12/14/2026")
    issue = validate_files([file], DOMAINS, ZONE, NOW)[2][0]
    assert issue.code == "INVALID_PROJECT"
    assert (issue.source.sheet, issue.source.row_number, issue.source.column) == (
        "Project",
        5,
        "B",
    )


def test_excluded_project_does_not_count_as_selected_duplicate():
    data = workbook()
    first = read_batch_file(data, "a.xlsx")
    first = replace(
        first, rows=[replace(first.rows[0], selected=False), *first.rows[1:]]
    )
    second = read_batch_file(data, "copy.xlsx", 1)
    assert not [
        i
        for i in validate_files([first, second], DOMAINS, ZONE, NOW)[2]
        if i.code == "DUPLICATE_FILE"
    ]
