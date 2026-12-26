from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Select, func, or_, select, true, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Event, UserDailyStats
from app.schemas import EventBreakdown, EventCreate, Period, TopUser, TopUsers, UserStats


def full_day_window(start: datetime, end: datetime) -> tuple[datetime, datetime]:
    """Return the range of complete UTC days wholly contained in [start, end)."""
    start = start.astimezone(UTC)
    end = end.astimezone(UTC)
    midnight = start.replace(hour=0, minute=0, second=0, microsecond=0)
    full_end = end.replace(hour=0, minute=0, second=0, microsecond=0)
    if start >= full_end:
        return full_end, full_end
    full_start = midnight if start == midnight else midnight + timedelta(days=1)
    return full_start, full_end


def period_totals(period: Period, user_id: UUID | None = None) -> Select:
    """One statement gives raw rows and rollups a consistent MVCC snapshot."""
    full_start, full_end = full_day_window(period.start, period.end)
    conditions = [Event.timestamp >= period.start, Event.timestamp < period.end]
    if user_id is not None:
        conditions.append(Event.user_id == user_id)
    has_full_days = full_start < full_end
    if has_full_days:
        conditions.append(
            or_(
                Event.aggregated.is_(False),
                Event.timestamp < full_start,
                Event.timestamp >= full_end,
            )
        )
    raw = (
        select(
            Event.user_id.label("user_id"),
            func.sum(Event.value).label("total_value"),
            func.count().label("events_count"),
            func.count().filter(Event.event_type == "click").label("click_count"),
            func.count().filter(Event.event_type == "view").label("view_count"),
            func.count().filter(Event.event_type == "purchase").label("purchase_count"),
        )
        .where(*conditions)
        .group_by(Event.user_id)
    )
    if not has_full_days:
        return raw
    daily = select(
        UserDailyStats.user_id,
        UserDailyStats.total_value,
        UserDailyStats.events_count,
        UserDailyStats.click_count,
        UserDailyStats.view_count,
        UserDailyStats.purchase_count,
    ).where(UserDailyStats.date >= full_start.date(), UserDailyStats.date < full_end.date())
    if user_id is not None:
        daily = daily.where(UserDailyStats.user_id == user_id)
    combined = union_all(raw, daily).subquery("combined")
    return select(
        combined.c.user_id,
        *(
            func.sum(combined.c[name]).label(name)
            for name in (
                "total_value",
                "events_count",
                "click_count",
                "view_count",
                "purchase_count",
            )
        ),
    ).group_by(combined.c.user_id)


async def insert_event(session: AsyncSession, payload: EventCreate) -> UUID:
    event = Event(**payload.model_dump())
    session.add(event)
    # 202 is returned only after durable commit succeeds.
    await session.commit()
    return event.id


async def get_user_stats(session: AsyncSession, user_id: UUID, period: Period) -> UserStats:
    row = (await session.execute(period_totals(period, user_id))).mappings().one_or_none()
    if row is None:
        return UserStats(
            user_id=user_id,
            total_value=Decimal(0),
            events_count=0,
            event_breakdown=EventBreakdown(),
        )
    return UserStats(
        user_id=user_id,
        total_value=row["total_value"],
        events_count=row["events_count"],
        event_breakdown=EventBreakdown(
            click=row["click_count"], view=row["view_count"], purchase=row["purchase_count"]
        ),
    )


async def get_top_users(session: AsyncSession, period: Period, limit: int, offset: int) -> TopUsers:
    totals = period_totals(period).cte("totals")
    count = select(func.count().label("total")).select_from(totals).subquery("count")
    page = (
        select(totals.c.user_id, totals.c.total_value)
        .order_by(totals.c.total_value.desc(), totals.c.user_id)
        .limit(limit)
        .offset(offset)
        .subquery("page")
    )
    # LEFT JOIN preserves the total even when offset points beyond the last user.
    query = (
        select(count.c.total, page.c.user_id, page.c.total_value)
        .select_from(count.outerjoin(page, true()))
        .order_by(page.c.total_value.desc(), page.c.user_id)
    )
    rows = (await session.execute(query)).mappings().all()
    return TopUsers(
        total=rows[0]["total"],
        results=[
            TopUser(user_id=row["user_id"], total_value=row["total_value"])
            for row in rows
            if row["user_id"] is not None
        ],
    )
