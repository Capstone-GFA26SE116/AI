"""Bearer-authenticated multi-file import with client-held signed reviews."""

from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import asdict
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Request
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response

from metanoia_ai.api.auth import get_current_user_id
from metanoia_ai.api.deps import get_import_batch
from metanoia_ai.api.uploads import RequiredUploads
from metanoia_ai.application.use_cases.import_batch import (
    BatchError,
    BatchResult,
    BatchReview,
    Edit,
    ImportBatch,
)
from metanoia_ai.application.use_cases.list_chat_history import UserNotFoundError
from metanoia_ai.application.use_cases.propose_schedule import NoSubscriptionError
from metanoia_ai.infrastructure.files.batch_excel import (
    MAX_FILE_BYTES,
    MAX_FILES,
    MAX_TOTAL_BYTES,
    MAX_TOTAL_ROWS,
    read_batch_file,
)


class BoundedImportRoute(APIRoute):
    """Bound chunked and content-length bodies before JSON/multipart parsing."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def bounded(request: Request) -> Response:
            limit = (
                MAX_TOTAL_BYTES + 1024 * 1024
                if request.url.path.endswith("/preview")
                else 17 * 1024 * 1024
            )
            body = bytearray()
            async for chunk in request.stream():
                if len(body) + len(chunk) > limit:
                    raise HTTPException(413, detail={"code": "REQUEST_SIZE_LIMIT"})
                body.extend(chunk)
            request._body = bytes(body)
            return await handler(request)

        return bounded


router = APIRouter(
    prefix="/projects/import/batch",
    tags=["Batch Excel import"],
    route_class=BoundedImportRoute,
)
User = Annotated[UUID, Depends(get_current_user_id)]
Service = Annotated[ImportBatch, Depends(get_import_batch)]


class ResolveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    review: BatchReview
    edits: list[Edit] = Field(default_factory=list, max_length=20000)
    fill_missing: bool = False


class ConfirmBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    review: BatchReview
    request_id: UUID
    allow_unscheduled: bool = False
    schedule: bool = False


async def execute[T](operation: Awaitable[T]) -> T:
    try:
        return await operation
    except BatchError as error:
        raise HTTPException(
            error.status,
            detail={"code": error.code, "issues": [asdict(i) for i in error.issues]},
        ) from error
    except UserNotFoundError as error:
        raise HTTPException(404, detail={"code": "USER_NOT_FOUND"}) from error
    except NoSubscriptionError as error:
        raise HTTPException(409, detail={"code": "NO_ACTIVE_PLAN"}) from error
    except (SQLAlchemyError, ConnectionError, TimeoutError) as error:
        original = getattr(error, "orig", None)
        sqlstate = getattr(original, "sqlstate", None) or getattr(
            getattr(original, "__cause__", None), "sqlstate", None
        )
        if sqlstate in {"55P03", "40P01", "40001"}:
            raise HTTPException(
                409, detail={"code": "APPROVAL_CONCURRENT_WRITE"}
            ) from error
        raise HTTPException(
            503, detail={"code": "IMPORT_DEPENDENCY_UNAVAILABLE"}
        ) from error
    except ValueError as error:
        if str(error) not in {"CONFLICT_LIMIT", "DRAFT_SIZE_LIMIT"}:
            raise
        raise HTTPException(422, detail={"code": str(error)}) from error


@router.post("/preview")
async def preview(
    user: User, service: Service, files: Annotated[RequiredUploads, File()]
) -> BatchReview:
    if not 1 <= len(files) <= MAX_FILES:
        raise HTTPException(422, detail={"code": "FILE_COUNT_LIMIT"})
    parsed, total, hashes = [], 0, {}
    try:
        for file in files:
            data = await file.read(MAX_FILE_BYTES + 1)
            total += len(data)
            if total > MAX_TOTAL_BYTES:
                raise HTTPException(413, detail={"code": "BATCH_SIZE_LIMIT"})
            # Identity depends on bytes and duplicate occurrence, not upload order.
            from hashlib import sha256

            digest = sha256(data).hexdigest()
            occurrence = hashes.get(digest, 0)
            hashes[digest] = occurrence + 1
            parsed.append(
                await run_in_threadpool(
                    read_batch_file, data, file.filename or "", occurrence
                )
            )
            if sum(len(f.rows) for f in parsed) > MAX_TOTAL_ROWS:
                raise HTTPException(422, detail={"code": "BATCH_ROW_LIMIT"})
    finally:
        for file in files:
            await file.close()
    return await execute(service.preview(user, parsed))


@router.post("/resolve")
async def resolve(body: ResolveBody, user: User, service: Service) -> BatchReview:
    return await execute(
        service.resolve(user, body.review, body.edits, fill_missing=body.fill_missing)
    )


@router.post("/confirm", status_code=201)
async def confirm(body: ConfirmBody, user: User, service: Service) -> BatchResult:
    return await execute(
        service.confirm(
            user,
            body.review,
            body.request_id,
            allow_unscheduled=body.allow_unscheduled,
            schedule=body.schedule,
        )
    )
