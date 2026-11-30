"""Date and time policy shared by the interface and tests."""

import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

ROME = ZoneInfo("Europe/Rome")


def local_now() -> datetime:
    return datetime.now(ROME)


def date_choices(now: datetime) -> list[date]:
    today = now.astimezone(ROME).date()
    return [today + timedelta(days=index) for index in range(7)]


def default_date(now: datetime) -> date:
    local = now.astimezone(ROME)
    return local.date() + timedelta(days=local.hour >= 22)


def custom_date(value: str, now: datetime) -> date:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("Use YYYY-MM-DD")
    day = date.fromisoformat(value)
    if day < now.astimezone(ROME).date():
        raise ValueError("Choose today or a future date")
    return day


def default_start(day: date, now: datetime) -> str:
    local = now.astimezone(ROME)
    if day != local.date():
        return "09:00"
    upcoming = local.replace(second=0, microsecond=0) + timedelta(
        minutes=15 - local.minute % 15
    )
    return upcoming.strftime("%H:%M") if upcoming.date() == day else ""
