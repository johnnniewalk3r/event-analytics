from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


class Database:
    def __init__(self, url: str, *, schema: str | None = None) -> None:
        server_settings = {"timezone": "UTC", "statement_timeout": "30000", "lock_timeout": "10000"}
        if schema is not None:
            # Only generated test-schema identifiers enter the SQL search path.
            if not schema.startswith("test_") or not schema.replace("_", "").isalnum():
                raise ValueError("Invalid test schema")
            server_settings["search_path"] = schema
        self.engine = create_async_engine(
            url,
            pool_pre_ping=True,
            hide_parameters=True,
            connect_args={"server_settings": server_settings, "command_timeout": 35},
        )
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)

    async def close(self) -> None:
        await self.engine.dispose()


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.database.session_factory() as session:
        yield session
