from datetime import UTC, datetime, time, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from metanoia_ai.api.deps import get_work_profile_use_case
from metanoia_ai.api.main import app
from metanoia_ai.application.ports.work_profile_repository import WorkProfileRepository
from metanoia_ai.application.use_cases.get_productive_hours import GetProductiveHours
from metanoia_ai.application.use_cases.get_work_profile import GetWorkProfile
from metanoia_ai.config import get_settings
from metanoia_ai.domain.models import TaskType
from metanoia_ai.domain.productive_hours import FocusSample, StopReason
from metanoia_ai.domain.work_profile import LearningUpdate, WorkDomain, WorkSettings
from tests.unit.api.test_auth import USER_ID, make_settings, make_token
from tests.unit.application.fakes import FakeProductiveHoursRepository

URL = "/profile/work-profile"
NOW = datetime(2026, 12, 10, 15, tzinfo=UTC)
DESIGN = uuid4()
WRITING = uuid4()


@pytest.fixture
def repo():
    repo = AsyncMock(spec=WorkProfileRepository)
    repo.settings.return_value = WorkSettings(
        "Asia/Ho_Chi_Minh", time(8), time(18), False, 15
    )
    repo.domains.return_value = (
        WorkDomain(DESIGN, "Design", 1.44, 6, 2, 60.0, 85.5),
        WorkDomain(WRITING, "Writing", None, 0, 0, None, None),
    )
    repo.sessions.return_value = []
    repo.latest_update.return_value = None
    return repo


@pytest.fixture
def client(repo):
    productive = FakeProductiveHoursRepository()
    productive.add_user(USER_ID, plan_name="Free")
    use_case = GetWorkProfile(
        repo,
        GetProductiveHours(productive, top_count=3),
        now=lambda: NOW,
        breaks=(),
        min_session_minutes=25,
    )
    app.dependency_overrides[get_settings] = make_settings
    app.dependency_overrides[get_work_profile_use_case] = lambda: use_case
    yield TestClient(app)
    app.dependency_overrides.clear()


def auth():
    return {"Authorization": f"Bearer {make_token()}"}


def sample(hour, reason, minutes):
    start = datetime(2026, 12, 10, hour, tzinfo=UTC)
    return FocusSample(
        start, start + timedelta(minutes=minutes), reason, True, TaskType.FLEXIBLE
    )


def test_profile_formats_local_periods_and_uses_authenticated_owner(client, repo):
    repo.sessions.return_value = [
        (DESIGN, sample(4, StopReason.COMPLETED, 5)),
        (DESIGN, sample(5, StopReason.OTHER, 25)),
        (DESIGN, sample(6, StopReason.OTHER, 24)),
        (DESIGN, sample(11, StopReason.COMPLETED, 5)),
    ]
    repo.latest_update.return_value = LearningUpdate(
        uuid4(), "Design a banner", DESIGN, "Design", NOW, 60, 120, 1.3, 1.44
    )
    response = client.get(
        URL, params={"days": 30, "domain_id": str(DESIGN)}, headers=auth()
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["since"] == "2026-11-11T00:00:00+07:00"
    assert body["domains"][0]["median_actual_minutes"] == 85.5
    assert body["periods_by_domain"] == {
        str(DESIGN): [
            {"period": "morning", "sessions": 1, "successful_sessions": 1},
            {"period": "afternoon", "sessions": 2, "successful_sessions": 1},
            {"period": "night", "sessions": 1, "successful_sessions": 1},
        ],
    }
    assert body["latest_update"]["current_k"] == 1.44
    for method in (repo.settings, repo.domains, repo.sessions, repo.latest_update):
        assert method.await_args.args[0] == USER_ID
    assert repo.sessions.await_args.args[-1] == DESIGN
    repo.latest_update.assert_awaited_once_with(USER_ID, DESIGN)


def test_profile_without_history(client, repo):
    repo.domains.return_value = (
        WorkDomain(WRITING, "Writing", None, 0, 0, None, None),
    )
    response = client.get(URL, headers=auth())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["days"] == 90
    assert body["latest_update"] is None
    assert body["domains"][0]["k"] is None
    assert body["productive_hours"]["hours"] == []
    assert all(row["sessions"] == 0 for row in body["periods_by_domain"][str(WRITING)])


def test_missing_profile_returns_not_found(client, repo):
    repo.settings.return_value = None
    assert client.get(URL, headers=auth()).status_code == 404
    repo.domains.assert_not_awaited()


def test_rejects_invalid_query_and_missing_token(client, repo):
    assert client.get(URL).status_code == 401
    assert client.get(URL, params={"days": 60}, headers=auth()).status_code == 422
    assert (
        client.get(URL, params={"domain_id": "invalid"}, headers=auth()).status_code
        == 422
    )
    repo.settings.assert_not_awaited()
