from dataclasses import replace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.exc import SQLAlchemyError

from metanoia_ai.api.deps import get_account_repository, get_import_batch
from metanoia_ai.api.main import app
from metanoia_ai.config import get_settings
from tests.import_batch_fixtures import ContextReader, system, workbook
from tests.unit.api.test_auth import make_settings, make_token
from tests.unit.application.fakes import FakeAccountRepository
from tests.unit.application.test_import_batch_confirm import service
from tests.unit.application.test_import_excel_plan import PlanRepo

PATH = "/projects/import/batch"
HEADERS = {"Authorization": f"Bearer {make_token()}"}


@pytest.fixture
def api():
    repo = PlanRepo(limit=10)
    reader = ContextReader()
    svc = service(repo, reader)
    app.dependency_overrides[get_settings] = make_settings
    app.dependency_overrides[get_account_repository] = lambda: FakeAccountRepository()
    app.dependency_overrides[get_import_batch] = lambda: svc
    yield TestClient(app), repo, reader
    app.dependency_overrides.clear()


def upload(client, name="A"):
    return client.post(
        f"{PATH}/preview",
        files=[("files", (f"{name}.xlsx", workbook(name)))],
        headers=HEADERS,
    )


def resolve(client, signed, **extra):
    return client.post(
        f"{PATH}/resolve", json={"review": signed, **extra}, headers=HEADERS
    )


def test_real_json_roundtrip_preview_resolve_confirm_and_no_implicit_calendar_write(
    api,
):
    client, repo, _ = api
    preview = upload(client)
    assert preview.status_code == 200
    body = preview.json()
    assert body["draft"]["normalized_tasks"][0]["estimated_minutes"] == "120"
    result = resolve(client, body, fill_missing=True)
    assert result.status_code == 200, result.text
    signed = result.json()
    assert signed["draft"]["summary"]["allocated_minutes"] == 120
    assert signed["draft"]["capabilities"]["scheduled_confirm"] is True
    assert not repo.projects and not repo.tasks
    payload = {"review": signed, "request_id": str(uuid4()), "allow_unscheduled": True}
    confirm = client.post(f"{PATH}/confirm", json=payload, headers=HEADERS)
    assert confirm.status_code == 201, confirm.text
    assert confirm.json()["approved_slot_count"] == 0
    assert confirm.json()["result_status"] == "imported_unscheduled"
    assert len(repo.projects) == len(repo.tasks) == 1
    repeated = client.post(f"{PATH}/confirm", json=payload, headers=HEADERS)
    assert repeated.status_code == 409


def test_multiple_files_invalid_file_exclusion_and_signed_edit(api):
    client, repo, _ = api
    response = client.post(
        f"{PATH}/preview",
        files=[("files", ("A.xlsx", workbook())), ("files", ("bad.xls", b"bad"))],
        headers=HEADERS,
    )
    assert response.status_code == 200
    signed = response.json()
    bad_id = signed["draft"]["files"][1]["file_id"]
    task_ref = signed["draft"]["files"][0]["rows"][1]["ref"]
    updated = resolve(
        client,
        signed,
        edits=[
            {"entity_ref": bad_id, "field": "selected", "value": False},
            {"entity_ref": task_ref, "field": "name", "value": "Updated"},
        ],
    )
    assert updated.status_code == 200
    signed = updated.json()
    assert signed["draft"]["files"][0]["rows"][1]["original"]["name"] == "Code"
    assert not any(i["blocking_scope"] == "data" for i in signed["draft"]["issues"])
    assert not repo.projects


def test_auth_validation_tampering_and_stale_context(api):
    client, repo, reader = api
    assert (
        client.post(
            f"{PATH}/preview", files={"files": ("A.xlsx", workbook())}
        ).status_code
        == 401
    )
    assert client.post(f"{PATH}/preview", headers=HEADERS).status_code == 422
    assert client.post(f"{PATH}/resolve", json={}, headers=HEADERS).status_code == 422
    signed = resolve(client, upload(client).json()).json()
    payload = {"review": signed, "request_id": str(uuid4()), "allow_unscheduled": True}
    reader.data = replace(reader.data, busy=[system()])
    response = client.post(f"{PATH}/confirm", json=payload, headers=HEADERS)
    assert (
        response.status_code == 409
        and response.json()["detail"]["code"] == "STALE_CONTEXT"
    )
    signed["draft"]["files"][0]["rows"][0]["values"]["name"] = "Tampered"
    assert resolve(client, signed).status_code == 404
    assert not repo.projects


def test_api_size_count_and_no_valid_workbook_errors(api, monkeypatch):
    from metanoia_ai.api.routes import import_batch

    client, _, _ = api
    files = [("files", (f"{i}.xlsx", workbook(str(i)))) for i in range(11)]
    assert (
        client.post(f"{PATH}/preview", files=files, headers=HEADERS).status_code == 422
    )
    assert (
        client.post(
            f"{PATH}/preview", files={"files": ("bad.xlsx", b"bad")}, headers=HEADERS
        ).status_code
        == 422
    )
    monkeypatch.setattr(import_batch, "MAX_TOTAL_BYTES", 10)
    assert upload(client).status_code == 413
    monkeypatch.setattr(import_batch, "MAX_TOTAL_BYTES", 50 * 1024 * 1024)
    monkeypatch.setattr(import_batch, "MAX_TOTAL_ROWS", 1)
    assert upload(client).json()["detail"]["code"] == "BATCH_ROW_LIMIT"


def test_dependency_failure_does_not_expose_sql_or_create_data(api):
    client, repo, reader = api
    signed = upload(client).json()

    async def fail(*args):
        raise SQLAlchemyError("private database details")

    reader.read = fail
    response = resolve(client, signed)
    assert response.status_code == 503 and "private" not in response.text
    assert not repo.projects


def test_api_schedule_confirmation_creates_reviewed_approved_slots(api):
    client, repo, _ = api
    signed = resolve(client, upload(client).json(), fill_missing=True).json()
    response = client.post(
        f"{PATH}/confirm",
        json={
            "review": signed,
            "request_id": str(uuid4()),
            "allow_unscheduled": True,
            "schedule": True,
        },
        headers=HEADERS,
    )
    assert response.status_code == 201, response.text
    assert response.json()["approved_slot_count"] == len(repo.slots) == 1
    assert response.json()["approved_slots"][0]["status"] == "Approved"


def test_openapi_contract_has_only_stateless_batch_operations():
    schema = app.openapi()
    assert {path for path in schema["paths"] if path.startswith(PATH)} == {
        f"{PATH}/preview",
        f"{PATH}/resolve",
        f"{PATH}/confirm",
    }
    assert schema["paths"][f"{PATH}/confirm"]["post"]["responses"]["201"]


def test_raw_chunked_body_limit_is_enforced_before_json_validation(api):
    client, _, _ = api
    response = client.post(
        f"{PATH}/resolve",
        content=(b"x" * (1024 * 1024) for _ in range(18)),
        headers={**HEADERS, "Content-Type": "application/json"},
    )
    assert (
        response.status_code == 413
        and response.json()["detail"]["code"] == "REQUEST_SIZE_LIMIT"
    )


def test_batch_dependency_requires_independent_key_and_preserves_legacy_settings():
    settings = make_settings()
    for secret in (None, SecretStr("short"), settings.jwt_secret):
        configured = settings.model_copy(update={"import_draft_signing_key": secret})
        with pytest.raises(HTTPException) as error:
            get_import_batch(object(), configured)
        assert error.value.status_code == 503
    configured = settings.model_copy(
        update={"import_draft_signing_key": SecretStr("independent-test-key-" * 3)}
    )
    instance = get_import_batch(object(), configured)
    assert (
        instance.ttl_minutes == 30
        and instance.policy.window_days == settings.schedule_window_days
    )
