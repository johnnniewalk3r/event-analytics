from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas import EventCreate


def payload(**changes):
    return {
        "user_id": str(uuid4()),
        "event_type": "purchase",
        "value": Decimal("99.99"),
        "timestamp": "2025-04-30T10:00:00Z",
        **changes,
    }


def test_valid_event_keeps_exact_value_and_utc():
    event = EventCreate.model_validate(payload(value=Decimal("999999999999999999.123456")))
    assert event.value == Decimal("999999999999999999.123456")
    assert event.timestamp == datetime(2025, 4, 30, 10, tzinfo=UTC)


@pytest.mark.parametrize(
    "changes",
    [
        {"user_id": "not-a-uuid"},
        {"event_type": "refund"},
        {"value": -1},
        {"value": True},
        {"value": "10.50"},
        {"value": Decimal("NaN")},
        {"value": Decimal("Infinity")},
        {"value": Decimal("0.1234567")},
        {"value": Decimal("1000000000000000000")},
        {"timestamp": "2025-04-30T10:00:00"},
        {"timestamp": "2025-04-30T10:00:00+03:00"},
        {"timestamp": "2025-04-30"},
        {"timestamp": "1735689600"},
        {"timestamp": 1735689600},
        {"unknown": "field"},
    ],
)
def test_invalid_event_is_rejected(changes):
    with pytest.raises(ValidationError):
        EventCreate.model_validate(payload(**changes))


@pytest.mark.parametrize("value", [0, 5, 10.5, Decimal("0.000001")])
def test_nonnegative_json_numbers_are_accepted(value):
    assert EventCreate.model_validate(payload(value=value)).value == Decimal(str(value))
