from datetime import datetime
from decimal import Decimal
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
import simplejson
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from app.aggregation import aggregate_batch
from app.db import get_session
from app.models import Event

pytestmark = pytest.mark.integration
USER = UUID("123e4567-e89b-12d3-a456-426614174000")
PERIOD = {"from": "2025-04-30T00:00:00Z", "to": "2025-05-01T00:00:00Z"}


async def post_event(
    client, *, user_id=USER, value=99.99, event_type="purchase", timestamp="2025-04-30T10:00:00Z"
):
    response = await client.post(
        "/event",
        json={
            "user_id": str(user_id),
            "event_type": event_type,
            "value": value,
            "timestamp": timestamp,
        },
    )
    assert response.status_code == 202, response.text
    return UUID(response.json()["event_id"])


async def test_event_request_commits_to_real_database(client, database):
    event_id = await post_event(client)
    async with database.session_factory() as session:
        event = await session.get(Event, event_id)
        assert event.user_id == USER
        assert event.value == Decimal("99.990000")
        assert event.timestamp == datetime.fromisoformat("2025-04-30T10:00:00Z")
        assert event.aggregated is False
    stats = await client.get("/stats", params={"user_id": str(USER), **PERIOD})
    assert stats.status_code == 200
    assert stats.json() == {
        "user_id": str(USER),
        "total_value": 99.99,
        "events_count": 1,
        "event_breakdown": {"purchase": 1, "click": 0, "view": 0},
    }


async def test_json_numbers_remain_exact_through_ingestion_and_stats(client, database):
    content = (
        '{"user_id":"' + str(USER) + '","event_type":"purchase",'
        '"value":999999999999999999.123456,"timestamp":"2025-04-30T10:00:00Z"}'
    )
    response = await client.post(
        "/event", content=content, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 202
    async with database.session_factory() as session:
        assert (await session.scalar(select(Event.value))) == Decimal("999999999999999999.123456")
    assert await aggregate_batch(database.session_factory, 10) == 1
    for path, params in (("/stats", {"user_id": str(USER), **PERIOD}), ("/top", PERIOD)):
        result = await client.get(path, params=params)
        assert result.status_code == 200
        data = simplejson.loads(result.text, use_decimal=True)
        total = data["total_value"] if path == "/stats" else data["results"][0]["total_value"]
        assert total == Decimal("999999999999999999.123456")


async def test_stats_include_pending_events_and_exclude_end_boundary(client, database):
    await post_event(client, value=1, timestamp=PERIOD["from"], event_type="click")
    await post_event(client, value=2, event_type="view")
    assert await aggregate_batch(database.session_factory, 10) == 2
    await post_event(client, value=3, event_type="purchase")
    await post_event(client, value=999, timestamp=PERIOD["to"])
    response = await client.get("/stats", params={"user_id": str(USER), **PERIOD})
    assert response.json()["total_value"] == 6
    assert response.json()["events_count"] == 3
    assert response.json()["event_breakdown"] == {"purchase": 1, "click": 1, "view": 1}


async def test_partial_days_are_read_from_raw_events_without_double_counting(client, database):
    for stamp, value in [
        ("2025-04-30T09:59:59Z", 100),
        ("2025-04-30T10:00:00Z", 1),
        ("2025-05-01T12:00:00Z", 2),
        ("2025-05-02T10:59:59Z", 3),
        ("2025-05-02T11:00:00Z", 100),
    ]:
        await post_event(client, timestamp=stamp, value=value)
    await aggregate_batch(database.session_factory, 100)
    await post_event(client, timestamp="2025-05-01T13:00:00Z", value=4)
    params = {"from": "2025-04-30T10:00:00Z", "to": "2025-05-02T11:00:00Z"}
    stats = (await client.get("/stats", params={"user_id": str(USER), **params})).json()
    top = (await client.get("/top", params=params)).json()
    assert stats["total_value"] == 10
    assert stats["events_count"] == 4
    assert top == {"results": [{"user_id": str(USER), "total_value": 10}], "total": 1}


async def test_empty_period_and_unknown_user_return_zero(client):
    response = await client.get("/stats", params={"user_id": str(uuid4()), **PERIOD})
    assert response.status_code == 200
    assert response.json()["events_count"] == 0
    assert response.json()["total_value"] == 0
    assert response.json()["event_breakdown"] == {"purchase": 0, "click": 0, "view": 0}
    assert (await client.get("/top", params=PERIOD)).json() == {"results": [], "total": 0}


async def test_top_pagination_ties_and_total_beyond_last_page(client, database):
    users = [UUID(int=1), UUID(int=2), UUID(int=3)]
    for user, value in zip(users, (20, 20, 10), strict=True):
        await post_event(client, user_id=user, value=value)
    await aggregate_batch(database.session_factory, 100)
    first = (await client.get("/top", params={**PERIOD, "limit": 1})).json()
    second = (await client.get("/top", params={**PERIOD, "limit": 1, "offset": 1})).json()
    beyond = (await client.get("/top", params={**PERIOD, "offset": 100})).json()
    assert first == {"results": [{"user_id": str(users[0]), "total_value": 20}], "total": 3}
    assert second == {"results": [{"user_id": str(users[1]), "total_value": 20}], "total": 3}
    assert beyond == {"results": [], "total": 3}


@pytest.mark.parametrize(
    "params",
    [
        {},
        {**PERIOD, "limit": 101},
        {**PERIOD, "limit": 0},
        {**PERIOD, "offset": -1},
        {"from": PERIOD["to"], "to": PERIOD["from"]},
        {"from": PERIOD["from"], "to": PERIOD["from"]},
        {"from": "2025-04-30T00:00:00", "to": PERIOD["to"]},
    ],
)
async def test_invalid_queries_return_422(client, params):
    assert (await client.get("/top", params=params)).status_code == 422


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "true", '"5.00"', "-1"])
async def test_invalid_body_returns_422_and_writes_nothing(client, database, number):
    body = (
        '{"user_id":"'
        + str(USER)
        + '","event_type":"purchase","value":'
        + number
        + ',"timestamp":"2025-04-30T10:00:00Z"}'
    )
    response = await client.post(
        "/event", content=body, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422
    async with database.session_factory() as session:
        assert not (await session.scalars(select(Event))).all()


async def test_health_checks_real_database_and_handles_failure(client, application):
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}
    assert UUID(response.headers["x-request-id"])

    async def broken_session():
        yield AsyncMock(
            execute=AsyncMock(side_effect=OperationalError("SELECT 1", {}, Exception()))
        )

    application.dependency_overrides[get_session] = broken_session
    try:
        failed = await client.get("/health")
        assert failed.status_code == 503
        assert failed.json()["database"] == "unavailable"
    finally:
        application.dependency_overrides.clear()


async def test_top_cache_is_invalidated_after_committed_event(client, application):
    application.state.top_cache.ttl = 60
    assert (await client.get("/top", params=PERIOD)).json()["total"] == 0
    await post_event(client, value=7)
    assert (await client.get("/top", params=PERIOD)).json()["results"][0]["total_value"] == 7
