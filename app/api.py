import asyncio
import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app import repository
from app.db import get_session
from app.json_codec import DecimalJSONResponse, DecimalRoute
from app.schemas import EventAccepted, EventCreate, Period, TopUsers, UserStats, get_period

logger = logging.getLogger(__name__)
router = APIRouter(route_class=DecimalRoute)
Session = Annotated[AsyncSession, Depends(get_session)]
PeriodQuery = Annotated[Period, Depends(get_period)]


@router.post("/event", status_code=202, response_model=EventAccepted, tags=["events"])
async def create_event(payload: EventCreate, session: Session, request: Request) -> EventAccepted:
    event_id = await repository.insert_event(session, payload)
    request.app.state.top_cache.clear()
    return EventAccepted(event_id=event_id)


@router.get("/stats", response_model=UserStats, tags=["analytics"])
async def user_stats(user_id: UUID, period: PeriodQuery, session: Session) -> DecimalJSONResponse:
    result = await repository.get_user_stats(session, user_id, period)
    return DecimalJSONResponse(result.model_dump(mode="python"))


@router.get("/top", response_model=TopUsers, tags=["analytics"])
async def top_users(
    period: PeriodQuery,
    session: Session,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
    offset: Annotated[int, Query(ge=0, le=2147483647)] = 0,
) -> DecimalJSONResponse:
    cache = request.app.state.top_cache
    key = (period.start, period.end, limit, offset)
    result = cache.get(key)
    if result is None:
        generation = cache.generation
        result = await repository.get_top_users(session, period, limit, offset)
        cache.set(key, result, generation=generation)
    return DecimalJSONResponse(result.model_dump(mode="python"))


@router.get(
    "/health", tags=["operations"], responses={503: {"description": "Database unavailable"}}
)
async def health(session: Session) -> JSONResponse:
    try:
        async with asyncio.timeout(3):
            await session.execute(text("SELECT 1"))
    except (SQLAlchemyError, TimeoutError, OSError):
        logger.warning("database_healthcheck_failed")
        return JSONResponse({"status": "unhealthy", "database": "unavailable"}, status_code=503)
    return JSONResponse({"status": "ok", "database": "ok"})
