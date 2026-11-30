"""Optional verified room identities and directional transfer durations."""

from pathlib import Path
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class RoutingRules(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rooms: dict[str, Annotated[str, Field(min_length=1)]] = Field(default_factory=dict)
    travel_minutes: dict[str, Annotated[int, Field(ge=0)] | None] = Field(
        default_factory=dict
    )

    @field_validator("rooms")
    @classmethod
    def room_keys(cls, value):
        normalized = {}
        for key, room in value.items():
            parts = key.split("/")
            if len(parts) not in (2, 3) or not room.strip():
                raise ValueError(
                    "Room keys must be library UUID/type[/desk], with a nonempty room ID"
                )
            parts[0] = str(UUID(parts[0]))
            if any(not part.isdigit() for part in parts[1:]):
                raise ValueError("Room type and desk IDs must be nonnegative integers")
            parts[1:] = [str(int(part)) for part in parts[1:]]
            normalized["/".join(parts)] = room.strip()
        return normalized

    @field_validator("travel_minutes")
    @classmethod
    def travel_keys(cls, value):
        normalized = {}
        for key, duration in value.items():
            parts = key.split("/")
            if len(parts) != 2:
                raise ValueError("Travel keys must be origin UUID/destination UUID")
            normalized["/".join(str(UUID(part)) for part in parts)] = duration
        return normalized

    @classmethod
    def load(cls, path: str | Path):
        path = Path(path)
        return cls.model_validate_json(path.read_text()) if path.exists() else cls()
