"""Validated portions of the observed Affluences responses."""

from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class APIModel(BaseModel):
    # Retain fields not yet modeled, including nested site metadata.
    model_config = ConfigDict(extra="allow")


class SiteStatus(APIModel):
    state: str


class Library(APIModel):
    id: UUID
    slug: str
    primary_name: str
    secondary_name: str | None = None
    booking_available: bool
    status: list[SiteStatus]


class SiteSearchData(APIModel):
    page: int
    max_size: int = Field(gt=0)
    results: list[Library]


class SiteSearchResponse(APIModel):
    data: SiteSearchData


class ReservationType(APIModel):
    resource_type: int
    image: str | None
    localized_description: str
    localized_subdescription: str | None = None


class ReservationInfo(APIModel):
    types: list[ReservationType]
    contact_email: str | None = None


class LibraryRecord(BaseModel):
    library: Library
    rooms: list[ReservationType]
    reservation_info: dict[str, Any]
