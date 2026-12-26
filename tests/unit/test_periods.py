from datetime import datetime

import pytest

from app.repository import full_day_window


@pytest.mark.parametrize(
    "start,end,expected_start,expected_end",
    [
        (
            "2025-01-01T00:00:00Z",
            "2025-01-03T00:00:00Z",
            "2025-01-01T00:00:00Z",
            "2025-01-03T00:00:00Z",
        ),
        (
            "2025-01-01T10:00:00Z",
            "2025-01-04T11:00:00Z",
            "2025-01-02T00:00:00Z",
            "2025-01-04T00:00:00Z",
        ),
        (
            "2025-01-01T10:00:00Z",
            "2025-01-01T11:00:00Z",
            "2025-01-01T00:00:00Z",
            "2025-01-01T00:00:00Z",
        ),
        (
            "2025-01-01T23:59:59.999999Z",
            "2025-01-02T00:00:00Z",
            "2025-01-02T00:00:00Z",
            "2025-01-02T00:00:00Z",
        ),
        (
            "9999-12-31T10:00:00Z",
            "9999-12-31T11:00:00Z",
            "9999-12-31T00:00:00Z",
            "9999-12-31T00:00:00Z",
        ),
    ],
)
def test_only_complete_utc_days_use_rollups(start, end, expected_start, expected_end):
    parse = datetime.fromisoformat
    assert full_day_window(parse(start), parse(end)) == (parse(expected_start), parse(expected_end))
