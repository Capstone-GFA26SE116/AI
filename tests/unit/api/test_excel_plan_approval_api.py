from dataclasses import asdict, replace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from metanoia_ai.api.deps import get_account_repository, get_import_excel_plan
from metanoia_ai.api.main import app
from metanoia_ai.application.use_cases.import_excel_plan import ImportExcelPlan
from metanoia_ai.config import get_settings
from tests.import_batch_fixtures import NOW, ContextReader, system, workbook
from tests.unit.api.test_auth import make_settings, make_token
from tests.unit.application.fakes import FakeAccountRepository
from tests.unit.application.test_import_batch_confirm import service
from tests.unit.application.test_import_excel_plan import PlanRepo, plan

PATH = "/projects/import/plan"
HEADERS = {"Authorization": f"Bearer {make_token()}"}


@pytest.fixture
def api():
    repo = PlanRepo(limit=10)
    reader = ContextReader()
    batch = service(repo, reader)
    importer = ImportExcelPlan(repo, now=lambda: NOW, batch_factory=lambda: batch)
    app.dependency_overrides[get_settings] = make_settings
    app.dependency_overrides[get_account_repository] = lambda: FakeAccountRepository()
    app.dependency_overrides[get_import_excel_plan] = lambda: importer
    yield TestClient(app), repo, reader
    app.dependency_overrides.clear()


@pytest.mark.parametrize("field", ["file", "files"])
def test_existing_preview_auto_reads_v2_then_existing_confirm_approves(field, api):
    client, repo, _ = api
    preview = client.post(
        f"{PATH}/preview", files={field: ("v2.xlsx", workbook())}, headers=HEADERS
    )
    assert preview.status_code == 200, preview.text
    review = preview.json()
    ref = review["draft"]["files"][0]["rows"][1]["ref"]
    resolved = client.post(
        f"{PATH}/resolve",
        json={
            "review": review,
            "fill_missing": True,
            "edits": [{"entity_ref": ref, "field": "name", "value": "Reviewed task"}],
        },
        headers=HEADERS,
    )
    assert resolved.status_code == 200, resolved.text
    review = resolved.json()
    assert not repo.projects and not repo.slots
    # schedule=true is the default for the enhanced payload on this endpoint.
    payload = {"review": review, "request_id": str(uuid4())}
    response = client.post(PATH, json=payload, headers=HEADERS)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["approved_slot_count"] == len(repo.slots) == 1
    assert result["approved_slots"][0]["status"] == "Approved"
    assert repo.tasks[0][1].title == "Reviewed task"
    assert len(repo.approved_tasks) == 1 and len(repo.projects) == 1
    assert client.post(PATH, json=payload, headers=HEADERS).status_code == 409
    assert len(repo.slots) == 1


def test_existing_plan_endpoint_reports_stale_review_without_any_writes(api):
    client, repo, reader = api
    preview = client.post(
        f"{PATH}/preview", files={"files": ("v2.xlsx", workbook())}, headers=HEADERS
    ).json()
    review = client.post(
        f"{PATH}/resolve",
        json={"review": preview, "fill_missing": True},
        headers=HEADERS,
    ).json()
    reader.data = replace(reader.data, busy=[system()])
    result = client.post(
        PATH, json={"review": review, "request_id": str(uuid4())}, headers=HEADERS
    )
    assert (
        result.status_code == 409 and result.json()["detail"]["code"] == "STALE_CONTEXT"
    )
    assert not repo.projects and not repo.slots


def test_existing_plan_endpoint_can_explicitly_create_without_schedule(api):
    client, repo, _ = api
    preview = client.post(
        f"{PATH}/preview", files={"files": ("v2.xlsx", workbook())}, headers=HEADERS
    ).json()
    review = client.post(
        f"{PATH}/resolve", json={"review": preview}, headers=HEADERS
    ).json()
    response = client.post(
        PATH,
        json={
            "review": review,
            "request_id": str(uuid4()),
            "schedule": False,
            "allow_unscheduled": True,
        },
        headers=HEADERS,
    )
    assert response.status_code == 201
    assert response.json()["approved_slot_count"] == 0 and not repo.slots


def test_existing_plan_preview_rejects_mixed_upload_fields(api):
    client, repo, _ = api
    result = client.post(
        f"{PATH}/preview",
        files=[("file", ("a.xlsx", workbook())), ("files", ("b.xlsx", workbook("B")))],
        headers=HEADERS,
    )
    assert result.status_code == 422 and not repo.projects


def test_mixed_review_and_legacy_rows_cannot_silently_discard_approved_schedule(api):
    client, repo, _ = api
    review = client.post(
        f"{PATH}/preview", files={"files": ("v2.xlsx", workbook())}, headers=HEADERS
    ).json()
    response = client.post(
        PATH,
        json={"review": review, "request_id": str(uuid4()), **asdict(plan())},
        headers=HEADERS,
    )
    assert response.status_code == 422 and not repo.projects


def test_swagger_upload_fields_use_binary_file_picker_schemas():
    schema = app.openapi()
    for path in (f"{PATH}/preview", "/projects/import/batch/preview"):
        body = schema["paths"][path]["post"]["requestBody"]["content"][
            "multipart/form-data"
        ]["schema"]
        form = schema["components"]["schemas"][body["$ref"].rsplit("/", 1)[1]]
        files = form["properties"]["files"]
        assert files["type"] == "array" and "anyOf" not in files
        assert files["items"] == {"type": "string", "format": "binary"}
        if path == f"{PATH}/preview":
            assert set(form["properties"]) == {"files"}
            assert not form.get("required")  # legacy clients may still send file
        else:
            assert form["required"] == ["files"]


def test_single_file_ignores_swagger_empty_optional_files_field(api):
    client, repo, _ = api
    response = client.post(
        f"{PATH}/preview",
        files={"file": ("A.xlsx", workbook())},
        data={"files": ""},
        headers=HEADERS,
    )
    assert response.status_code == 200, response.text
    assert len(response.json()["draft"]["files"]) == 1
    assert not repo.projects


def test_multiple_files_work_with_empty_single_file_picker(api):
    client, repo, _ = api
    response = client.post(
        f"{PATH}/preview",
        files=[("files", ("A.xlsx", workbook())), ("files", ("B.xlsx", workbook("B")))],
        data={"file": ""},
        headers=HEADERS,
    )
    assert response.status_code == 200, response.text
    assert len(response.json()["draft"]["files"]) == 2
    assert not repo.projects


def test_nonempty_text_cannot_be_submitted_as_files(api):
    client, repo, _ = api
    response = client.post(
        f"{PATH}/preview",
        files={"file": ("A.xlsx", workbook())},
        data={"files": "not an uploaded file"},
        headers=HEADERS,
    )
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "files", 0]
    assert not repo.projects


def test_single_picker_uploads_three_workbooks_without_database_writes(api):
    client, repo, _ = api
    response = client.post(
        f"{PATH}/preview",
        files=[("files", (f"{name}.xlsx", workbook(name))) for name in ("A", "B", "C")],
        headers=HEADERS,
    )
    assert response.status_code == 200, response.text
    assert len(response.json()["draft"]["files"]) == 3
    assert not repo.projects and not repo.tasks and not repo.slots


@pytest.mark.parametrize(
    "data,code",
    [
        ({}, "FILE_REQUIRED"),
        ({"file": "", "files": ""}, "FILE_REQUIRED"),
        ({"file": "string"}, "INVALID_FILE_UPLOAD"),
    ],
)
def test_missing_or_text_legacy_upload_returns_clear_error(api, data, code):
    client, repo, _ = api
    response = client.post(f"{PATH}/preview", data=data, headers=HEADERS)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == code
    assert not repo.projects


def test_populated_legacy_placeholder_is_rejected_even_with_valid_files(api):
    client, repo, _ = api
    response = client.post(
        f"{PATH}/preview",
        files={"files": ("A.xlsx", workbook())},
        data={"file": "string"},
        headers=HEADERS,
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_FILE_UPLOAD"
    assert not repo.projects
