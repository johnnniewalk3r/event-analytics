import asyncio
from unittest.mock import AsyncMock, Mock

from app.aggregation import run_aggregation


async def test_aggregation_retries_failed_batch_and_stops_cleanly(monkeypatch, settings):
    stop = asyncio.Event()
    attempts = 0

    async def aggregate(*_args):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("transient database error")
        stop.set()
        return 3

    mock = AsyncMock(side_effect=aggregate)
    monkeypatch.setattr("app.aggregation.aggregate_batch", mock)
    settings.aggregation_interval_seconds = 0.001
    await asyncio.wait_for(run_aggregation(Mock(), stop, settings), timeout=1)
    assert mock.await_count == 2


async def test_shutdown_interrupts_long_scheduler_wait(monkeypatch, settings):
    processed = asyncio.Event()

    async def aggregate(*_args):
        processed.set()
        return 0

    monkeypatch.setattr("app.aggregation.aggregate_batch", AsyncMock(side_effect=aggregate))
    stop = asyncio.Event()
    task = asyncio.create_task(run_aggregation(Mock(), stop, settings))
    await asyncio.wait_for(processed.wait(), timeout=1)
    stop.set()
    await asyncio.wait_for(task, timeout=1)
