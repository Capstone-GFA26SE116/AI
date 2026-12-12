"""HTTP endpoints for the structured Excel import."""

from collections.abc import Callable
from dataclasses import asdict
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Request
from pydantic import BaseModel, Field, model_validator
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from metanoia_ai.api.auth import get_current_user_id
from metanoia_ai.api.deps import get_excel_plan_reader, get_import_excel_plan
from metanoia_ai.api.routes.import_batch import (
    BoundedImportRoute,
    ResolveBody,
    execute,
)
from metanoia_ai.api.routes.import_batch import (
    ConfirmBody as BatchConfirmBody,
)
from metanoia_ai.api.routes.import_batch import (
    preview as batch_preview,
)
from metanoia_ai.api.uploads import OptionalUploads
from metanoia_ai.application.use_cases.import_batch import (
    BatchError,
    BatchResult,
    BatchReview,
)
from metanoia_ai.application.use_cases.import_excel_plan import (
    ExcelPreview,
    ImportExcelPlan,
    InvalidExcelPlan,
    PartialExcelImport,
    SavedExcelPlan,
)
from metanoia_ai.application.use_cases.import_projects import ProjectLimitError
from metanoia_ai.application.use_cases.list_chat_history import UserNotFoundError
from metanoia_ai.domain.excel_plan import LIMIT, PlanRow, PlanRows, WorkbookError
from metanoia_ai.domain.project_import import MAX_IMPORT_PROJECTS
from metanoia_ai.infrastructure.files.batch_excel import read_batch_file

router = APIRouter(
    prefix="/projects/import/plan",
    tags=["Excel plan import"],
    route_class=BoundedImportRoute,
)
MAX_FILE_BYTES = 20 * 1024 * 1024

UserId = Annotated[UUID, Depends(get_current_user_id)]
Importer = Annotated[ImportExcelPlan, Depends(get_import_excel_plan)]


class ConfirmBody(BaseModel):
    request_id: UUID
    projects: list[PlanRow] = Field(min_length=1, max_length=MAX_IMPORT_PROJECTS)
    milestones: list[PlanRow] = Field(max_length=LIMIT)
    tasks: list[PlanRow] = Field(max_length=LIMIT)

    @model_validator(mode="before")
    @classmethod
    def reject_mixed_review(cls, value: object) -> object:
        # Never silently choose legacy creation and discard accepted schedules.
        if isinstance(value, dict) and "review" in value:
            raise ValueError("Use the review payload without legacy row arrays.")
        return value


class ApprovedReviewBody(BatchConfirmBody):
    """Final approval on the existing plan API; legacy payload stays compatible."""

    schedule: bool = True


@router.post("/preview")
async def preview(
    request: Request,
    user_id: UserId,
    use_case: Importer,
    reader: Annotated[Callable[[bytes], PlanRows], Depends(get_excel_plan_reader)],
    files: Annotated[
        OptionalUploads,
        File(description="Choose one or more XLSX files."),
    ] = None,
) -> ExcelPreview | BatchReview:
    # Read the legacy alias without exposing a second picker in Swagger. A form
    # with two optional pickers can submit an unwanted text placeholder.
    form = await request.form()
    legacy = [value for value in form.getlist("file") if value != ""]
    if any(not isinstance(value, UploadFile) for value in legacy):
        raise HTTPException(422, detail={"code": "INVALID_FILE_UPLOAD"})
    if len(legacy) > 1:
        raise HTTPException(422, detail={"code": "SINGLE_FILE_FIELD_REQUIRED"})
    if legacy and files:
        raise HTTPException(422, detail={"code": "USE_FILE_OR_FILES"})
    uploads = files or legacy
    if not uploads:
        raise HTTPException(422, detail={"code": "FILE_REQUIRED"})
    if len(uploads) > 1:
        try:
            return await batch_preview(user_id, use_case.batch_importer(), uploads)
        except BatchError as error:
            raise HTTPException(error.status, detail={"code": error.code}) from error
    # One upload supports either workbook generation, independent of field name.
    file = uploads[0]
    if not (file.filename or "").lower().endswith(".xlsx"):
        raise HTTPException(422, detail={"code": "xlsx_required"})
    data = await file.read(MAX_FILE_BYTES + 1)
    await file.close()
    if len(data) > MAX_FILE_BYTES:
        raise HTTPException(422, detail={"code": "workbook_too_large"})
    try:
        rows = await run_in_threadpool(reader, data)
        return await use_case.preview(user_id, rows)
    except WorkbookError as error:
        parsed = await run_in_threadpool(read_batch_file, data, file.filename or "")
        if parsed.error is None:
            try:
                return await execute(
                    use_case.batch_importer().preview(user_id, [parsed])
                )
            except BatchError as batch_error:
                raise HTTPException(
                    batch_error.status, detail={"code": batch_error.code}
                ) from batch_error
        code, _, source = str(error).partition(": ")
        raise HTTPException(422, detail={"code": code, "source": source}) from error
    except UserNotFoundError as error:
        raise HTTPException(404, detail="User not found") from error


@router.post("", status_code=201)
async def confirm(
    body: ConfirmBody | ApprovedReviewBody, user_id: UserId, use_case: Importer
) -> SavedExcelPlan | BatchResult:
    if isinstance(body, ApprovedReviewBody):
        try:
            return await execute(
                use_case.batch_importer().confirm(
                    user_id,
                    body.review,
                    body.request_id,
                    allow_unscheduled=body.allow_unscheduled,
                    schedule=body.schedule,
                )
            )
        except BatchError as error:
            raise HTTPException(error.status, detail={"code": error.code}) from error
    try:
        return await use_case.confirm(
            user_id,
            body.request_id,
            PlanRows(body.projects, body.milestones, body.tasks),
        )
    except InvalidExcelPlan as error:
        raise HTTPException(
            422,
            detail={
                "code": "invalid_plan",
                "issues": [asdict(i) for i in error.issues],
            },
        ) from error
    except ProjectLimitError as error:
        raise HTTPException(
            409,
            detail={
                "code": "project_limit",
                "limit": error.limit,
                "used": error.used,
                "wanted": error.wanted,
            },
        ) from error
    except PartialExcelImport as error:
        raise HTTPException(409, detail={"code": "partial_import"}) from error
    except UserNotFoundError as error:
        raise HTTPException(404, detail="User not found") from error


@router.post("/resolve")
async def resolve(
    body: ResolveBody, user_id: UserId, use_case: Importer
) -> BatchReview:
    try:
        return await execute(
            use_case.batch_importer().resolve(
                user_id, body.review, body.edits, fill_missing=body.fill_missing
            )
        )
    except BatchError as error:
        raise HTTPException(error.status, detail={"code": error.code}) from error
