import os
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import Settings
from app.db import Database
from app.main import create_app

ROOT = Path(__file__).resolve().parents[1]


def migration_config(connection) -> Config:
    config = Config(str(ROOT / "alembic.ini"))
    config.attributes["connection"] = connection
    return config


@pytest_asyncio.fixture
async def database():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.fail(
            "Integration tests need PostgreSQL: set TEST_DATABASE_URL, "
            "or run docker compose --profile test run --rm test"
        )
    schema = "test_" + uuid4().hex
    admin = create_async_engine(url)
    db = None
    try:
        async with admin.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        db = Database(url, schema=schema)
        async with db.engine.begin() as connection:
            await connection.run_sync(lambda conn: command.upgrade(migration_config(conn), "head"))
        yield db
    finally:
        if db is not None:
            await db.close()
        async with admin.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await admin.dispose()


@pytest.fixture
def settings():
    return Settings(
        _env_file=None,
        aggregation_enabled=False,
        rate_limit_requests=0,
        top_cache_ttl_seconds=0,
        log_level="ERROR",
    )


@pytest_asyncio.fixture
async def application(database, settings):
    app = create_app(settings, database=database)
    async with LifespanManager(app):
        yield app


@pytest_asyncio.fixture
async def client(application):
    async with AsyncClient(
        transport=ASGITransport(app=application), base_url="http://test"
    ) as client:
        yield client
