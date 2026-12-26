from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Index,
    Numeric,
    String,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class Event(Base):
    __tablename__ = "events"
    __table_args__ = (
        CheckConstraint("value >= 0 AND value < 'Infinity'::numeric", name="ck_events_value"),
        CheckConstraint("event_type IN ('click', 'view', 'purchase')", name="ck_events_type"),
        Index("ix_events_user_id", "user_id"),
        Index("ix_events_event_type", "event_type"),
        Index("ix_events_timestamp", "timestamp"),
        Index("ix_events_user_timestamp", "user_id", "timestamp"),
        Index(
            "ix_events_pending",
            "received_at",
            "id",
            postgresql_where=text("NOT aggregated"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    event_type: Mapped[str] = mapped_column(String(16), nullable=False)
    value: Mapped[Decimal] = mapped_column(Numeric(24, 6), nullable=False)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    aggregated: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))


class UserDailyStats(Base):
    __tablename__ = "user_daily_stats"
    __table_args__ = (
        CheckConstraint(
            "total_value >= 0 AND total_value < 'Infinity'::numeric",
            name="ck_daily_value",
        ),
        CheckConstraint(
            "events_count >= 0 AND click_count >= 0 AND view_count >= 0 AND purchase_count >= 0",
            name="ck_daily_counts",
        ),
        CheckConstraint(
            "events_count = click_count + view_count + purchase_count", name="ck_daily_breakdown"
        ),
        Index("ix_daily_date_user", "date", "user_id"),
    )

    user_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    # No precision cap on accumulated totals: a sum may exceed a single event's value.
    total_value: Mapped[Decimal] = mapped_column(Numeric, nullable=False)
    events_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    click_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    view_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    purchase_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
