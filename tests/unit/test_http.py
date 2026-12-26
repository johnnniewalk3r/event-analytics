import asyncio
from decimal import Decimal
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app import repository
from app.db import Database, get_session
from app.main import create_app
from app.schemas import EventBreakdown, TopUser, TopUsers, UserStats

USER = UUID("123e4567-e89b-12d3-a456-426614174000")
PERIOD = {"from": "2025-04-30T00:00:00Z", "to": "2025-05-01T00:00:00Z"}


@pytest.fixture
async def http_app(settings):
    database = Mock(spec=Database, close=AsyncMock())
    app = create_app(settings, database=database)
    session = AsyncMock(spec=AsyncSession)

    async def mock_session():
        yield session

    app.dependency_overrides[get_session] = mock_session
    async with LifespanManager(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield app, client, session
    database.close.assert_awaited_once()


async def test_exact_numeric_json_reaches_business_logic(http_app, monkeypatch):
    _, client, _ = http_app
    insert = AsyncMock(return_value=USER)
    monkeypatch.setattr(repository, "insert_event", insert)
    response = await client.post(
        "/event",
        content=(
            '{"user_id":"' + str(USER) + '","event_type":"purchase",'
            '"value":999999999999999999.123456,"timestamp":"2025-04-30T10:00:00Z"}'
        ),
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 202
    assert response.json() == {"event_id": str(USER)}
    assert insert.await_args.args[1].value == Decimal("999999999999999999.123456")


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity", "true", '"5"', "-1"])
async def test_http_rejects_invalid_numbers_before_database(http_app, monkeypatch, value):
    _, client, _ = http_app
    insert = AsyncMock()
    monkeypatch.setattr(repository, "insert_event", insert)
    response = await client.post(
        "/event",
        content=(
            '{"user_id":"'
            + str(USER)
            + '","event_type":"click","value":'
            + value
            + ',"timestamp":"2025-04-30T10:00:00Z"}'
        ),
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422, response.text
    insert.assert_not_awaited()


async def test_stats_serializes_decimal_as_number_and_documents_it(http_app, monkeypatch):
    _, client, _ = http_app
    stats = UserStats(
        user_id=USER,
        total_value=Decimal("999999999999999999.123456"),
        events_count=1,
        event_breakdown=EventBreakdown(purchase=1),
    )
    monkeypatch.setattr(repository, "get_user_stats", AsyncMock(return_value=stats))
    response = await client.get("/stats", params={"user_id": str(USER), **PERIOD})
    assert response.status_code == 200
    assert '"total_value":999999999999999999.123456' in response.text
    schema = (await client.get("/openapi.json")).json()
    assert (
        schema["components"]["schemas"]["UserStats"]["properties"]["total_value"]["type"]
        == "number"
    )
    assert set(schema["paths"]) == {"/event", "/stats", "/top", "/health"}


@pytest.mark.parametrize(
    "params",
    [
        {},
        {**PERIOD, "limit": 101},
        {**PERIOD, "offset": -1},
        {"from": PERIOD["to"], "to": PERIOD["from"]},
        {"from": PERIOD["from"], "to": PERIOD["from"]},
        {"from": "2025-04-30T00:00:00", "to": PERIOD["to"]},
        {"from": "2025-04-30T00:00:00+03:00", "to": PERIOD["to"]},
    ],
)
async def test_http_query_validation(http_app, monkeypatch, params):
    _, client, _ = http_app
    get_top = AsyncMock()
    monkeypatch.setattr(repository, "get_top_users", get_top)
    assert (await client.get("/top", params=params)).status_code == 422
    get_top.assert_not_awaited()


async def test_top_cache_hit_and_write_invalidation(http_app, monkeypatch):
    app, client, _ = http_app
    app.state.top_cache.ttl = 60
    get_top = AsyncMock(
        return_value=TopUsers(results=[TopUser(user_id=USER, total_value=Decimal("7.1"))], total=1)
    )
    monkeypatch.setattr(repository, "get_top_users", get_top)
    monkeypatch.setattr(repository, "insert_event", AsyncMock(return_value=USER))
    for _ in range(2):
        response = await client.get("/top", params=PERIOD)
        assert response.status_code == 200
    assert get_top.await_count == 1
    response = await client.post(
        "/event",
        json={
            "user_id": str(USER),
            "event_type": "click",
            "value": 1,
            "timestamp": "2025-04-30T10:00:00Z",
        },
    )
    assert response.status_code == 202
    await client.get("/top", params=PERIOD)
    assert get_top.await_count == 2


@pytest.mark.parametrize(
    "error",
    [
        OperationalError("INSERT", {}, Exception("database unavailable")),
        ConnectionRefusedError("database unavailable"),
        TimeoutError("connection timeout"),
    ],
)
async def test_failed_commit_returns_503_without_accepting_event(http_app, monkeypatch, error):
    _, client, _ = http_app
    monkeypatch.setattr(
        repository,
        "insert_event",
        AsyncMock(side_effect=error),
    )
    response = await client.post(
        "/event",
        json={
            "user_id": str(USER),
            "event_type": "click",
            "value": 1,
            "timestamp": "2025-04-30T10:00:00Z",
        },
    )
    assert response.status_code == 503
    assert response.json() == {"detail": "Database temporarily unavailable"}


async def test_health_failure_is_a_503(http_app):
    _, client, session = http_app
    session.execute.side_effect = OperationalError("SELECT 1", {}, Exception())
    response = await client.get("/health")
    assert response.status_code == 503
    assert response.json()["status"] == "unhealthy"


async def test_rate_limit_returns_retry_after_and_exempts_health(settings, monkeypatch):
    settings.rate_limit_requests = 1
    db = Mock(spec=Database, close=AsyncMock())
    app = create_app(settings, database=db)

    async def mock_session():
        yield AsyncMock(spec=AsyncSession)

    app.dependency_overrides[get_session] = mock_session
    monkeypatch.setattr(
        repository, "get_top_users", AsyncMock(return_value=TopUsers(results=[], total=0))
    )
    async with LifespanManager(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get("/health")).status_code == 200
            assert (await client.get("/top", params=PERIOD)).status_code == 200
            limited = await client.get("/top", params=PERIOD)
            assert limited.status_code == 429
            assert int(limited.headers["Retry-After"]) >= 1
            assert limited.headers["x-request-id"]
            assert (await client.get("/health")).status_code == 200


async def test_lifespan_cancels_overdue_worker_before_disposing_engine(settings, monkeypatch):
    settings.aggregation_enabled = True
    settings.shutdown_timeout_seconds = 0.001
    started = asyncio.Event()
    cancelled = asyncio.Event()
    db = Mock(spec=Database, close=AsyncMock(), session_factory=Mock())

    async def blocked_worker(*_args):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    monkeypatch.setattr("app.main.run_aggregation", blocked_worker)
    async with LifespanManager(create_app(settings, database=db)):
        await asyncio.wait_for(started.wait(), timeout=1)
    assert cancelled.is_set()
    db.close.assert_awaited_once()
