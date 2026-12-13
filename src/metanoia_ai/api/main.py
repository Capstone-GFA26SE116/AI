"""FastAPI app for the METANOIA AI service."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI
from pydantic import BaseModel

from metanoia_ai.api.auth import get_current_user_id
from metanoia_ai.api.deps import embed_waiting_memories
from metanoia_ai.api.routes import (
    analytics,
    assistant,
    briefing,
    chat,
    chat_history,
    excel_plan,
    groups,
    import_batch,
    learning,
    memory,
    profile,
    project_chat,
    project_context,
    project_import,
    schedule,
)
from metanoia_ai.config import get_settings
from metanoia_ai.infrastructure.db.engine import create_engine, create_session_factory


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Startup: load settings (a missing value stops the app), set up the DB pool,
    and start the memory scan in the background (FR-19, does not delay startup).

    Shutdown: stop the scan if still running, close all DB connections.
    """
    settings = get_settings()
    engine = create_engine(settings)
    app.state.session_factory = create_session_factory(engine)
    scan = asyncio.create_task(embed_waiting_memories(app.state, settings))
    yield
    scan.cancel()
    with suppress(asyncio.CancelledError):
        await scan
    await engine.dispose()


app = FastAPI(title="METANOIA AI", lifespan=lifespan)
app.include_router(learning.router)
app.include_router(schedule.router)
app.include_router(memory.router)
app.include_router(chat.router)
app.include_router(project_chat.router)
app.include_router(project_context.router)
app.include_router(chat_history.router)
app.include_router(project_import.router)
app.include_router(excel_plan.router)
app.include_router(import_batch.router)
app.include_router(profile.router)
app.include_router(briefing.router)
app.include_router(analytics.router)
app.include_router(assistant.router)
app.include_router(groups.router)


class HealthResponse(BaseModel):
    status: str


class MeResponse(BaseModel):
    user_id: UUID


@app.get("/health")
def health() -> HealthResponse:
    """Check that the service is running. No token needed."""
    return HealthResponse(status="ok")


@app.get("/me")
def me(user_id: Annotated[UUID, Depends(get_current_user_id)]) -> MeResponse:
    """Return the caller's user ID. Used to check that Backend tokens work here."""
    return MeResponse(user_id=user_id)
