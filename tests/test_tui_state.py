from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from the_better_affluences.tui.state import (
    custom_date,
    date_choices,
    default_date,
    default_start,
)


def now(value):
    return datetime.fromisoformat(value).replace(tzinfo=ZoneInfo("Europe/Rome"))


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2099-12-31T21:59:59", "2099-12-31"),
        ("2099-12-31T22:00:00", "2100-01-01"),
        ("2100-01-01T00:00:00", "2100-01-01"),
    ],
)
def test_rome_cutoff_and_calendar_rollover(value, expected):
    assert default_date(now(value)).isoformat() == expected
    assert (
        default_date(now(value).astimezone(ZoneInfo("America/New_York"))).isoformat()
        == expected
    )


def test_seven_days_and_strict_custom_dates():
    clock = now("2096-02-28T12:00")
    choices = date_choices(clock)
    assert len(choices) == 7
    assert choices[1].isoformat() == "2096-02-29"
    assert custom_date("2096-03-15", clock).isoformat() == "2096-03-15"
    for value in ["2096-02-27", "2096-02-30", "2096-2-29", "no"]:
        with pytest.raises(ValueError):
            custom_date(value, clock)


def test_start_is_strictly_future_and_never_changes_the_date():
    clock = now("2099-12-01T09:15")
    assert default_start(clock.date(), clock) == "09:30"
    assert default_start(date_choices(clock)[1], clock) == "09:00"
    clock = now("2099-12-01T23:59")
    assert default_start(clock.date(), clock) == ""
