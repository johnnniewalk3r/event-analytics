import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Annotated
from uuid import UUID

from fastapi import HTTPException, Query
from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    WithJsonSchema,
    field_validator,
)

ISO_DATETIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})")


def require_iso_datetime(value: object) -> object:
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str) or ISO_DATETIME.fullmatch(value) is None:
        raise ValueError("Use an ISO 8601 datetime with seconds and a UTC offset")
    return value


def require_utc(value: datetime) -> datetime:
    if value.utcoffset() != timedelta(0):
        raise ValueError("Datetime must use UTC (Z or +00:00)")
    return value.astimezone(UTC)


UtcDatetime = Annotated[
    AwareDatetime, BeforeValidator(require_iso_datetime), AfterValidator(require_utc)
]
# The response renderer emits Decimal as a JSON number without conversion to float.
JsonDecimal = Annotated[Decimal, WithJsonSchema({"type": "number"}, mode="serialization")]


class EventType(StrEnum):
    CLICK = "click"
    VIEW = "view"
    PURCHASE = "purchase"


class EventCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    user_id: UUID
    event_type: EventType
    value: Annotated[
        Decimal, WithJsonSchema({"type": "number", "minimum": 0}, mode="validation")
    ] = Field(ge=0, max_digits=24, decimal_places=6)
    timestamp: UtcDatetime

    @field_validator("value", mode="before")
    @classmethod
    def number_only(cls, value: object) -> object:
        if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
            raise ValueError("value must be a JSON number")
        return value


class EventAccepted(BaseModel):
    event_id: UUID


class EventBreakdown(BaseModel):
    purchase: int = 0
    click: int = 0
    view: int = 0


class UserStats(BaseModel):
    user_id: UUID
    total_value: JsonDecimal
    events_count: int
    event_breakdown: EventBreakdown


class TopUser(BaseModel):
    user_id: UUID
    total_value: JsonDecimal


class TopUsers(BaseModel):
    results: list[TopUser]
    total: int


class Period(BaseModel):
    start: datetime
    end: datetime


def get_period(
    start: Annotated[UtcDatetime, Query(alias="from")],
    end: Annotated[UtcDatetime, Query(alias="to")],
) -> Period:
    if start >= end:
        raise HTTPException(status_code=422, detail="from must be earlier than to")
    return Period(start=start, end=end)
