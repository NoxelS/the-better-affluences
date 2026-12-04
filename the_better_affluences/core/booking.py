"""Portable representation of the exact stays submitted for booking."""

from datetime import UTC
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, ConfigDict, PositiveInt, model_validator

from .search import Desk, Match

ROME = ZoneInfo("Europe/Rome")


class BookingStay(BaseModel):
    model_config = ConfigDict(extra="forbid")

    library_id: UUID
    library: str
    room_type: PositiveInt
    room: str
    desk_id: PositiveInt
    desk: str
    start: AwareDatetime
    end: AwareDatetime

    @model_validator(mode="after")
    def validate_times(self):
        local = [point.astimezone(ROME) for point in (self.start, self.end)]
        if (
            local[0].date() != local[1].date()
            or local[0].utcoffset() != local[1].utcoffset()
            or self.start.astimezone(UTC) >= self.end.astimezone(UTC)
            or any(point.second or point.microsecond for point in local)
        ):
            raise ValueError("A stay must use whole minutes on one Padova day")
        self.start, self.end = local
        return self

    @classmethod
    def from_match(cls, stay: Match, desk: Desk | None = None):
        desk = stay.desks[0] if desk is None else desk
        return cls(
            library_id=stay.library.id,
            library=stay.library.primary_name,
            room_type=stay.room.resource_type,
            room=stay.room.localized_description,
            desk_id=desk.resource_id,
            desk=desk.resource_name,
            start=stay.start,
            end=stay.end,
        )
