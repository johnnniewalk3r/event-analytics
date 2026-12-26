import asyncio
import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings

logger = logging.getLogger(__name__)

# Deterministic upsert order avoids deadlocks between workers sharing user/day keys.
# The rollup and processed flag always commit or roll back together.
AGGREGATE_BATCH = text("""
WITH batch AS MATERIALIZED (
    SELECT id, user_id, event_type, value, timestamp
    FROM events
    WHERE NOT aggregated
    ORDER BY received_at, id
    LIMIT :batch_size
    FOR UPDATE SKIP LOCKED
), saved AS (
    INSERT INTO user_daily_stats (
        user_id, date, total_value, events_count, click_count, view_count, purchase_count
    )
    SELECT user_id, (timestamp AT TIME ZONE 'UTC')::date,
           SUM(value), COUNT(*),
           COUNT(*) FILTER (WHERE event_type = 'click'),
           COUNT(*) FILTER (WHERE event_type = 'view'),
           COUNT(*) FILTER (WHERE event_type = 'purchase')
    FROM batch
    GROUP BY user_id, (timestamp AT TIME ZONE 'UTC')::date
    ORDER BY user_id, (timestamp AT TIME ZONE 'UTC')::date
    ON CONFLICT (user_id, date) DO UPDATE SET
        total_value = user_daily_stats.total_value + EXCLUDED.total_value,
        events_count = user_daily_stats.events_count + EXCLUDED.events_count,
        click_count = user_daily_stats.click_count + EXCLUDED.click_count,
        view_count = user_daily_stats.view_count + EXCLUDED.view_count,
        purchase_count = user_daily_stats.purchase_count + EXCLUDED.purchase_count
    RETURNING user_id
), marked AS (
    UPDATE events SET aggregated = true
    WHERE id IN (SELECT id FROM batch) AND EXISTS (SELECT 1 FROM saved)
    RETURNING id
)
SELECT COUNT(*) FROM marked
""")


async def aggregate_batch(
    session_factory: async_sessionmaker[AsyncSession], batch_size: int
) -> int:
    async with session_factory.begin() as session:
        return (await session.execute(AGGREGATE_BATCH, {"batch_size": batch_size})).scalar_one()


async def run_aggregation(
    session_factory: async_sessionmaker[AsyncSession], stop: asyncio.Event, settings: Settings
) -> None:
    # Recover the backlog immediately on startup, then run every ten minutes.
    while not stop.is_set():
        processed = 0
        try:
            for _ in range(settings.aggregation_max_batches):
                if stop.is_set():
                    break
                count = await aggregate_batch(session_factory, settings.aggregation_batch_size)
                processed += count
                if count == 0:
                    break
            logger.info("aggregation_completed", extra={"events_processed": processed})
        except Exception:
            # A failed transaction leaves events pending; retry on the next tick.
            # Cancellation inherits BaseException and propagates to the shutdown path.
            logger.exception("aggregation_failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=settings.aggregation_interval_seconds)
        except TimeoutError:
            pass
