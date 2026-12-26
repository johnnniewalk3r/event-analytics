import asyncio
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.aggregation import run_aggregation
from app.api import router
from app.cache import TTLCache
from app.config import Settings
from app.db import Database
from app.middleware import RateLimitMiddleware, RequestLogMiddleware, configure_logging
from app.schemas import TopUsers

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, *, database: Database | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        configure_logging(settings.log_level)
        db = database or Database(str(settings.database_url))
        app.state.database = db
        app.state.top_cache = TTLCache[TopUsers](
            settings.top_cache_ttl_seconds, settings.top_cache_max_entries
        )
        stop = asyncio.Event()
        task = None
        if settings.aggregation_enabled:
            task = asyncio.create_task(
                run_aggregation(db.session_factory, stop, settings), name="daily-aggregation"
            )
        try:
            yield
        finally:
            stop.set()
            try:
                if task is not None:
                    try:
                        await asyncio.wait_for(
                            asyncio.shield(task), timeout=settings.shutdown_timeout_seconds
                        )
                    except TimeoutError:
                        task.cancel()
                        with suppress(asyncio.CancelledError):
                            await task
            finally:
                await db.close()

    app = FastAPI(
        title="Event Analytics API",
        version="1.0.0",
        description=(
            "Event ingestion and exact user analytics. All dates use UTC; "
            "periods include from and exclude to: [from, to)."
        ),
        lifespan=lifespan,
    )
    app.include_router(router)
    app.add_middleware(
        RateLimitMiddleware,
        requests=settings.rate_limit_requests,
        window=settings.rate_limit_window_seconds,
    )
    app.add_middleware(RequestLogMiddleware)

    @app.exception_handler(SQLAlchemyError)
    @app.exception_handler(OSError)
    @app.exception_handler(TimeoutError)
    async def database_error(_request: Request, _exc: Exception) -> JSONResponse:
        logger.error("database_operation_failed")
        return JSONResponse({"detail": "Database temporarily unavailable"}, status_code=503)

    return app


app = create_app()
