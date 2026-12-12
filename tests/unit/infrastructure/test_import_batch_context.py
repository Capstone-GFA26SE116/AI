from asyncio import run
from datetime import timedelta
from types import SimpleNamespace

import pytest

from metanoia_ai.application.use_cases.propose_schedule import NoSubscriptionError
from metanoia_ai.infrastructure.db.import_batch_context import (
    BUSY,
    RUNNING,
    SqlImportContextReader,
)
from metanoia_ai.infrastructure.db.quota_repository import SqlQuotaRepository
from metanoia_ai.infrastructure.db.schedule_repository import SqlScheduleRepository
from tests.import_batch_fixtures import NOW, USER, context


class Session:
    async def execute(self, query, params):
        if query is BUSY:
            return [
                SimpleNamespace(
                    kind="group", ref="busy", start=NOW, finish=NOW + timedelta(hours=1)
                )
            ]
        assert query is RUNNING and params["user_id"] == USER
        return [SimpleNamespace(kind="group", ref="timer")]


def test_context_uses_real_ids_and_conservatively_protects_group_focus(monkeypatch):
    data = context()

    async def planning(*args):
        return SimpleNamespace(
            hours=data.hours,
            k_by_domain={},
            productive_scores={},
            calendar_synced=False,
        )

    async def subscription(*args):
        return SimpleNamespace(is_free=True)

    monkeypatch.setattr(SqlScheduleRepository, "get_planning_data", planning)
    monkeypatch.setattr(SqlQuotaRepository, "get_subscription", subscription)
    end = NOW + timedelta(days=7)
    result = run(SqlImportContextReader(Session()).read(USER, NOW, end, NOW))
    assert not result.calendar_synced and result.is_free
    assert result.active_session_refs == ("session:group:timer",)
    assert result.busy[0].end == end
    assert result.busy[1].ref == "system:group:busy"
    assert "UNCERTAIN_END" in result.busy[0].flags

    async def missing(*args):
        return None

    monkeypatch.setattr(SqlQuotaRepository, "get_subscription", missing)
    with pytest.raises(NoSubscriptionError):
        run(SqlImportContextReader(Session()).read(USER, NOW, end, NOW))


def test_import_queries_are_read_only_scoped_and_keep_canonical_calendar_policy():
    busy = str(BUSY)
    running = str(RUNNING)
    assert "'Approved', 'Due', 'InProgress', 'Overrun'" in busy
    assert 's."UserId" = :user_id' in busy and 'p."UserId" = :user_id' in busy
    assert 'c."UserId" = :user_id' in busy
    assert 'NOT e."IsCreatedByMetanoia"' in busy and 'NOT e."IsAllDay"' in busy
    assert '"GroupFocusSession"' in running and 'fs."EndedAt" IS NULL' in running
    assert all(
        word not in (busy + running).upper()
        for word in ("INSERT ", "UPDATE ", "DELETE ")
    )
