"""Find desks that cover an exact requested interval."""

import logging
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo

import httpx
from pydantic import Field, ValidationError, field_validator, model_validator

from .models import APIModel, Library, ReservationType
from .static_data import DEFAULT_DATABASE

logger = logging.getLogger(__name__)


class SearchParameters(APIModel):
    start: datetime
    duration: int = Field(gt=0)
    people: int = Field(default=1, gt=0)

    @field_validator("start")
    @classmethod
    def localize(cls, value: datetime) -> datetime:
        if value.second or value.microsecond:
            raise ValueError("Start must use whole minutes")
        if value.tzinfo is None:
            value = value.replace(tzinfo=ZoneInfo("Europe/Rome"))
        return value

    @model_validator(mode="after")
    def validate_request(self) -> "SearchParameters":
        if self.people > 1:
            raise NotImplementedError("Not implemented")
        if self.start <= datetime.now(UTC):
            raise ValueError("Start must be in the future")
        return self


class Slot(APIModel):
    hour: str
    state: str
    granularity: int = Field(gt=0)
    places_bookable: int = Field(ge=0)


class Desk(APIModel):
    resource_id: int
    resource_name: str
    resource_type: int
    site_timezone: str
    static_time_slot: bool
    hours: list[Slot]
    min_places: int | None = None
    max_places: int | None = None


class Filters(APIModel):
    durations: list[int]


class Room(APIModel):
    library: Library
    room: ReservationType


class Match(APIModel):
    library: Library
    room: ReservationType
    start: datetime
    end: datetime
    desks: list[Desk]


class SearchFailure(APIModel):
    library_id: str
    resource_type: int
    message: str


class SearchResult(APIModel):
    matches: list[Match] = Field(default_factory=list)
    failures: list[SearchFailure] = Field(default_factory=list)


class SearchAPI(Protocol):
    def reservation_filters(self, site_id: str, type_id: int, date: str) -> Any: ...
    def availability(
        self, site_id: str, type_id: int, date: str, start_hour: str | None = None
    ) -> Any: ...


def load_rooms(path: str | Path = DEFAULT_DATABASE) -> list[Room]:
    path = Path(path).resolve()
    if not path.is_file():
        raise FileNotFoundError(
            "Static database missing; run uv run fetch_static_data first"
        )
    with sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True) as db:
        rows = db.execute(
            "SELECT l.data_json, r.data_json FROM rooms r JOIN libraries l ON l.id = r.library_id"
        ).fetchall()
    return sorted(
        [
            Room(
                library=Library.model_validate_json(library),
                room=ReservationType.model_validate_json(room),
            )
            for library, room in rows
        ],
        key=lambda item: (
            item.library.primary_name.casefold(),
            item.room.localized_description.casefold(),
            str(item.library.id),
            item.room.resource_type,
        ),
    )


def interval(parameters: SearchParameters, zone: str) -> tuple[datetime, datetime]:
    start = parameters.start.astimezone(ZoneInfo(zone))
    end = (start.astimezone(UTC) + timedelta(minutes=parameters.duration)).astimezone(
        start.tzinfo
    )
    if start.date() != end.date():
        raise ValueError("Cross-midnight searches are unsupported")
    if start.utcoffset() != end.utcoffset():
        raise ValueError(
            "Intervals crossing a daylight-saving transition are unsupported"
        )
    return start, end


def desk_matches(desk: Desk, start: datetime, end: datetime) -> bool:
    if desk.static_time_slot:
        raise ValueError("Static time-slot rules are unsupported")
    if (desk.min_places is not None and desk.min_places > 1) or (
        desk.max_places is not None and desk.max_places < 1
    ):
        return False
    slots = {slot.hour: slot for slot in desk.hours}
    if len(slots) != len(desk.hours):
        raise ValueError("Duplicate slot times in availability response")
    cursor = start
    while cursor < end:
        slot = slots.get(cursor.strftime("%H:%M"))
        if slot is None or slot.state != "available" or slot.places_bookable < 1:
            return False
        cursor += timedelta(minutes=slot.granularity)
    return cursor == end


def search_rooms(
    client: SearchAPI,
    rooms: list[Room],
    parameters: SearchParameters,
    *,
    on_checked: Callable[[], None] | None = None,
) -> SearchResult:
    result = SearchResult()
    for item in rooms:
        library_id = str(item.library.id)
        type_id = item.room.resource_type
        logger.debug(
            "Checking %s / %s",
            item.library.primary_name,
            item.room.localized_description,
        )
        try:
            zone = str((item.library.model_extra or {}).get("time_zone", "Europe/Rome"))
            start, end = interval(parameters, zone)
            filters = Filters.model_validate(
                client.reservation_filters(
                    library_id, type_id, start.date().isoformat()
                )
            )
            if parameters.duration in filters.durations:
                raw = client.availability(
                    library_id,
                    type_id,
                    start.date().isoformat(),
                )
                if not isinstance(raw, list):
                    raise ValueError("Expected an array of desks")
                desks = [Desk.model_validate(value) for value in raw]
                matches = []
                for desk in desks:
                    if desk.resource_type != type_id:
                        raise ValueError("Unexpected reservation type in response")
                    desk_start, desk_end = interval(parameters, desk.site_timezone)
                    if desk_start.date() != start.date():
                        raise ValueError("Site and desk timezone dates disagree")
                    if desk_matches(desk, desk_start, desk_end):
                        matches.append(desk)
                if matches:
                    result.matches.append(
                        Match(
                            library=item.library,
                            room=item.room,
                            start=start,
                            end=end,
                            desks=sorted(matches, key=lambda desk: desk.resource_id),
                        )
                    )
        except (httpx.HTTPError, ValidationError, ValueError, KeyError) as exc:
            logger.warning(
                "Could not check %s / %s: %s",
                item.library.primary_name,
                item.room.localized_description,
                exc,
            )
            result.failures.append(
                SearchFailure(
                    library_id=library_id, resource_type=type_id, message=str(exc)
                )
            )
        finally:
            if on_checked is not None:
                on_checked()
    return result
