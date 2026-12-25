from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from metanoia_ai.api.deps import get_work_profile_use_case
from metanoia_ai.api.main import app
from metanoia_ai.application.ports.quota_repository import QuotaRepository, Subscription
from metanoia_ai.application.ports.work_profile_repository import WorkProfileRepository
from metanoia_ai.application.use_cases.get_productive_hours import GetProductiveHours
from metanoia_ai.application.use_cases.get_work_profile import GetWorkProfile
from metanoia_ai.config import get_settings
from metanoia_ai.domain.models import TaskType, TimeRange
from metanoia_ai.domain.productive_hours import FocusSample, StopReason
from metanoia_ai.domain.work_profile import (
    LearningUpdate,
    WorkDomain,
    WorkSettings,
)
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
    repo.recent_durations.return_value = ()
    repo.rhythm_intervals.return_value = ()
    repo.quota = AsyncMock(spec=QuotaRepository)
    repo.quota.get_subscription.return_value = Subscription(uuid4(), 99, 30, 0)
    return repo


@pytest.fixture
def client(repo):
    productive = FakeProductiveHoursRepository()
    productive.add_user(USER_ID, plan_name="Free")
    use_case = GetWorkProfile(
        repo,
        GetProductiveHours(productive, top_count=3),
        repo.quota,
        now=lambda: NOW,
        breaks=(),
        min_session_minutes=25,
        initial_k=Decimal("1.3"),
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
    assert body["domains"][0]["scheduling_example"]["work_minutes"] == 87
    assert body["latest_update"]["scheduling_impact"] == {
        "estimate_minutes": 60,
        "previous_work_minutes": 78,
        "current_work_minutes": 87,
        "applies_to_schedule": True,
    }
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


@pytest.mark.parametrize(
    ("price", "minutes", "source"),
    [(0, 60, "reference_only"), (99, 78, "default"), (None, None, "unavailable")],
)
def test_schedule_example_respects_plan(client, repo, price, minutes, source):
    repo.quota.get_subscription.return_value = (
        None if price is None else Subscription(uuid4(), price, 30, 0)
    )
    response = client.get(URL, headers=auth())
    assert response.status_code == 200
    assert response.json()["domains"][1]["scheduling_example"] == {
        "estimate_minutes": 60,
        "work_minutes": minutes,
        "source": source,
    }


def test_recent_examples_and_rhythm_use_distinct_filters(client, repo):
    task_id = uuid4()
    repo.recent_durations.return_value = (
        LearningUpdate(task_id, "Banner", DESIGN, "Design", NOW, 60, 85, 1.3, 1.323),
    )
    repo.rhythm_intervals.return_value = tuple(
        TimeRange(start, start + timedelta(hours=7, minutes=30))
        for start in (datetime(2026, 12, day, 2, tzinfo=UTC) for day in range(5, 11))
    )
    response = client.get(URL, params={"domain_id": str(DESIGN)}, headers=auth())
    body = response.json()
    assert body["recent_duration_examples"][0]["task_id"] == str(task_id)
    assert body["daily_rhythm"] == {
        "first_start": "09:00",
        "last_end": "16:30",
        "sample_days": 5,
        "minimum_days": 5,
    }
    assert repo.recent_durations.await_args.args[-1] == DESIGN


def test_rhythm_splits_a_session_at_local_midnight():
    from zoneinfo import ZoneInfo

    from metanoia_ai.domain.work_profile import daily_rhythm

    zone = ZoneInfo("Asia/Ho_Chi_Minh")
    start = datetime(2026, 12, 9, 23, tzinfo=zone)
    end = datetime(2026, 12, 10, 1, tzinfo=zone)
    rhythm = daily_rhythm(
        [TimeRange(start, end)],
        datetime(2026, 12, 9, tzinfo=zone),
        datetime(2026, 12, 11, tzinfo=zone),
        zone,
        2,
    )
    assert (rhythm.first_start, rhythm.last_end, rhythm.sample_days) == (
        "11:30",
        "12:30",
        2,
    )


@pytest.mark.parametrize("price,applies", [(99, True), (0, False), (None, False)])
def test_history_replays_logged_factors_with_one_reference_task(
    client, repo, price, applies
):
    repo.quota.get_subscription.return_value = (
        None if price is None else Subscription(uuid4(), price, 30, 0)
    )
    repo.recent_durations.return_value = (
        LearningUpdate(
            uuid4(),
            None,
            DESIGN,
            "Design",
            NOW - timedelta(days=1),
            120,
            120,
            1.44,
            1.352,
        ),
        LearningUpdate(
            uuid4(),
            "Banner",
            DESIGN,
            "Design",
            NOW - timedelta(days=2),
            60,
            120,
            1.3,
            1.44,
        ),
    )
    body = client.get(
        URL, params={"domain_id": str(DESIGN), "days": 30}, headers=auth()
    ).json()
    updates = body["recent_duration_examples"]
    assert [r["current_k"] for r in updates] == [1.352, 1.44]
    assert updates[0]["task_title"] is None
    assert [r["scheduling_impact"] for r in updates] == [
        {
            "estimate_minutes": 60,
            "previous_work_minutes": before,
            "current_work_minutes": after,
            "applies_to_schedule": applies,
        }
        for before, after in [(87, 82), (78, 87)]
    ]
    assert repo.recent_durations.await_args.args == (
        USER_ID,
        datetime.fromisoformat(body["since"]),
        NOW,
        DESIGN,
    )


def test_history_never_combines_work_types(client, repo):
    assert client.get(URL, headers=auth()).json()["recent_duration_examples"] == []
    repo.recent_durations.assert_not_awaited()
