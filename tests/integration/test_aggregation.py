import asyncio
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from alembic import command
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.aggregation import aggregate_batch
from app.models import Event, UserDailyStats
from app.repository import get_user_stats
from app.schemas import Period
from tests.conftest import migration_config

pytestmark = pytest.mark.integration


async def seed_events(database, *, count, user_id, timestamp, value=Decimal("0.1")):
    async with database.session_factory.begin() as session:
        session.add_all(
            [
                Event(
                    id=uuid4(),
                    user_id=user_id,
                    event_type=("click", "view", "purchase")[i % 3],
                    value=value,
                    timestamp=timestamp,
                )
                for i in range(count)
            ]
        )


async def test_aggregation_is_idempotent_and_adds_late_events(database):
    user = uuid4()
    stamp = datetime(2025, 4, 30, 23, 59, 59, tzinfo=UTC)
    await seed_events(database, count=3, user_id=user, timestamp=stamp)
    assert await aggregate_batch(database.session_factory, 100) == 3
    assert await aggregate_batch(database.session_factory, 100) == 0
    await seed_events(database, count=3, user_id=user, timestamp=stamp)
    assert await aggregate_batch(database.session_factory, 100) == 3
    async with database.session_factory() as session:
        row = await session.get(UserDailyStats, (user, date(2025, 4, 30)))
        assert row.total_value == Decimal("0.6")
        assert row.events_count == 6
        assert (row.click_count, row.view_count, row.purchase_count) == (2, 2, 2)
        assert (
            await session.scalar(select(func.count()).select_from(Event).where(~Event.aggregated))
            == 0
        )


async def test_parallel_workers_never_double_count_and_reads_stay_consistent(database):
    user = uuid4()
    stamp = datetime(2025, 4, 30, 12, tzinfo=UTC)
    await seed_events(database, count=90, user_id=user, timestamp=stamp)
    period = Period(start=datetime(2025, 4, 30, tzinfo=UTC), end=datetime(2025, 5, 1, tzinfo=UTC))

    async def worker():
        total = 0
        while count := await aggregate_batch(database.session_factory, 7):
            total += count
        return total

    async def reader():
        for _ in range(20):
            async with database.session_factory() as session:
                stats = await get_user_stats(session, user, period)
                assert stats.events_count == 90
                assert stats.total_value == Decimal("9")

    first, second, _ = await asyncio.gather(worker(), worker(), reader())
    assert first + second == 90
    async with database.session_factory() as session:
        row = await session.get(UserDailyStats, (user, date(2025, 4, 30)))
        assert row.events_count == 90
        assert row.total_value == Decimal("9")


async def test_failed_marking_rolls_back_daily_upsert_and_is_retryable(database):
    user = uuid4()
    await seed_events(database, count=3, user_id=user, timestamp=datetime(2025, 4, 30, tzinfo=UTC))
    async with database.session_factory.begin() as session:
        await session.execute(
            text("""
            CREATE FUNCTION fail_marking() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'simulated write failure'; END;
            $$
        """)
        )
        await session.execute(
            text("""
            CREATE TRIGGER fail_marking BEFORE UPDATE OF aggregated ON events
            FOR EACH ROW EXECUTE FUNCTION fail_marking()
        """)
        )
    with pytest.raises(DBAPIError, match="simulated write failure"):
        await aggregate_batch(database.session_factory, 100)
    async with database.session_factory.begin() as session:
        assert await session.scalar(select(func.count()).select_from(UserDailyStats)) == 0
        assert (
            await session.scalar(select(func.count()).select_from(Event).where(~Event.aggregated))
            == 3
        )
        await session.execute(text("DROP TRIGGER fail_marking ON events"))
        await session.execute(text("DROP FUNCTION fail_marking()"))
    assert await aggregate_batch(database.session_factory, 100) == 3


async def test_daily_grouping_uses_utc_even_with_another_session_timezone(database):
    user = uuid4()
    await seed_events(
        database, count=3, user_id=user, timestamp=datetime(2025, 4, 30, 23, 30, tzinfo=UTC)
    )
    # Change the session timezone deliberately to catch accidental timestamp::date casts.
    async with database.session_factory.begin() as session:
        from app.aggregation import AGGREGATE_BATCH

        await session.execute(text("SET LOCAL TIME ZONE 'Asia/Yekaterinburg'"))
        assert (await session.execute(AGGREGATE_BATCH, {"batch_size": 10})).scalar_one() == 3
    async with database.session_factory() as session:
        assert (await session.scalars(select(UserDailyStats.date))).one() == date(2025, 4, 30)


async def test_migration_downgrade_upgrade_and_metadata_match(database):
    async with database.engine.begin() as connection:
        await connection.run_sync(lambda conn: command.downgrade(migration_config(conn), "base"))
        await connection.run_sync(lambda conn: command.upgrade(migration_config(conn), "head"))
        await connection.run_sync(lambda conn: command.check(migration_config(conn)))


async def test_multiple_users_and_days_are_independent(database):
    for uid in (UUID(int=1), UUID(int=2)):
        for day in (29, 30):
            await seed_events(
                database, count=3, user_id=uid, timestamp=datetime(2025, 4, day, tzinfo=UTC)
            )
    while await aggregate_batch(database.session_factory, 4):
        pass
    async with database.session_factory() as session:
        rows = (await session.scalars(select(UserDailyStats))).all()
        assert len(rows) == 4
        assert all(row.events_count == 3 and row.total_value == Decimal("0.3") for row in rows)
