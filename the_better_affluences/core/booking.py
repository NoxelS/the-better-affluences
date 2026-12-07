"""Revalidate and submit desk reservations, with no user interface involved.

Every stay of a plan is revalidated against live Affluences data before anything
is submitted, and the whole plan is submitted or nothing is. A submission is
never retried: an unreadable answer from `/api/reserve` is reported as `unknown`
and stops the run, because the reservation may already exist.

Stays are `BookingStay` values: one per desk, validated as whole-minute
intervals on a single Padova day. The terminal, the non-interactive CLI and
the headless tool service all book through these functions.
"""

import logging
from datetime import UTC
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    PositiveInt,
    model_validator,
)

from .search import Desk, Filters, desk_matches

logger = logging.getLogger(__name__)

BASE_URL = "https://reservation.affluences.com"

ROME = ZoneInfo("Europe/Rome")

# Status vocabulary from docs/agent-tool-contract.md.
CONFIRMATION_REQUESTED = "confirmation_requested"
UNAVAILABLE = "unavailable"
REQUIRES_ADDITIONAL_INFORMATION = "requires_additional_information"
REJECTED = "rejected"
UNKNOWN = "unknown"
NOT_SUBMITTED = "not_submitted"
# Sentinel returned by revalidate() for a stay that passed; not a contract status.
PASSED = "passed"
# A stay that has already started. Only produced when the caller supplies
# `now`; the tool service contract has no such status.
START_PASSED = "start_time_passed"

PREFLIGHT = "preflight"
SUBMIT = "submit"

# The only Affluences answer that means "a confirmation email was sent".
CONFIRMATION_SENT = "reservation_confirm_request_send"


class BookingStay(BaseModel):
    """Portable representation of the exact stays submitted for booking."""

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
    def from_match(cls, stay, desk=None):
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


class StayOutcome(BaseModel):
    """What happened to one stay. `status` uses the contract vocabulary."""

    model_config = ConfigDict(frozen=True)

    status: str
    phase: str | None = None
    status_code: int | None = None
    error_type: str | None = None

    @property
    def submitted(self) -> bool:
        return self.phase == SUBMIT


def stays_from_plan(plan) -> list[BookingStay]:
    """Convert search `Match` stays, in order, into `BookingStay` values."""
    return [BookingStay.from_match(match) for match in plan.stays]


def _client(transport, base_url):
    return httpx.AsyncClient(
        headers={
            "x-service-name": "website",
            "User-Agent": "website-ssr",
            "Accept-Language": "it",
        },
        transport=transport,
        timeout=10.0,
        base_url=base_url,
    )


def _remaining(stays, index):
    return [StayOutcome(status=NOT_SUBMITTED) for _ in stays[index:]]


def _addresses(email, count):
    """One address per stay: a single string applies to every stay."""
    addresses = [email] * count if isinstance(email, str) else list(email)
    if len(addresses) != count:
        raise ValueError("Provide one email per desk request")
    return addresses


async def revalidate(stays, *, transport=None, base_url=BASE_URL, now=None):
    """Check every stay live without submitting anything.

    Returns one outcome per stay. A stay that passed gets `PASSED`; the first
    problem stops the walk and every later stay is reported `NOT_SUBMITTED`.
    When `now` is given, a stay that has already started is reported
    `START_PASSED` before any request is made for it.
    """
    outcomes = []
    snapshots = {}
    async with _client(transport, base_url) as client:
        for index, stay in enumerate(stays):
            if now is not None and stay.start <= now:
                return [
                    *outcomes,
                    StayOutcome(status=START_PASSED, phase=PREFLIGHT),
                    *_remaining(stays, index + 1),
                ]
            day = stay.start.date().isoformat()
            try:
                # One filters/availability read per library, room type and day,
                # no matter how many stays share it.
                day_key = (str(stay.library_id), stay.room_type, day)
                if day_key not in snapshots:
                    filters = await client.get(
                        f"/api/sites/{day_key[0]}/types/{stay.room_type}/filters",
                        params={"date": day},
                    )
                    filters.raise_for_status()
                    available = await client.get(
                        f"/api/resources/{day_key[0]}/available",
                        params={"date": day, "type": stay.room_type},
                    )
                    available.raise_for_status()
                    data = available.json()
                    if not isinstance(data, list) or not all(
                        isinstance(item, dict) for item in data
                    ):
                        raise ValueError("Invalid availability response")
                    snapshots[day_key] = (
                        Filters.model_validate(filters.json()).durations,
                        {item.get("resource_id"): item for item in data},
                    )
                durations, desks = snapshots[day_key]
                raw_desk = desks.get(stay.desk_id)
                resource = Desk.model_validate(raw_desk) if raw_desk else None
                duration = int((stay.end - stay.start).total_seconds() / 60)
                if (
                    resource is None
                    or resource.resource_type != stay.room_type
                    or duration not in durations
                    or not desk_matches(resource, stay.start, stay.end)
                ):
                    return [
                        *outcomes,
                        StayOutcome(status=UNAVAILABLE, phase=PREFLIGHT),
                        *_remaining(stays, index + 1),
                    ]
                extra = resource.model_extra or {}
                if any(
                    value
                    for name, value in extra.items()
                    if name.endswith("_required") and value
                ):
                    return [
                        *outcomes,
                        StayOutcome(
                            status=REQUIRES_ADDITIONAL_INFORMATION, phase=PREFLIGHT
                        ),
                        *_remaining(stays, index + 1),
                    ]
            except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
                logger.warning("Preflight for resource %s failed", stay.desk_id)
                return [
                    *outcomes,
                    StayOutcome(
                        status=UNAVAILABLE,
                        phase=PREFLIGHT,
                        error_type=type(exc).__name__,
                    ),
                    *_remaining(stays, index + 1),
                ]
            outcomes.append(StayOutcome(status=PASSED, phase=PREFLIGHT))
    return outcomes


def _payload(stay, email):
    return {
        "auth_type": None,
        "email": email,
        "date": stay.start.date().isoformat(),
        "start_time": stay.start.strftime("%H:%M"),
        "end_time": stay.end.strftime("%H:%M"),
        "person_count": 1,
        "note": None,
        "user_firstname": None,
        "user_lastname": None,
        "user_phone": None,
    }


async def submit(stays, *, transport=None, base_url=BASE_URL, email=""):
    """Submit one reservation per stay, in order. Never retried.

    `email` is one address per stay, or a single address for all of them.
    The Affluences answer carries authentication and cancellation tokens. Only
    the `success` flag is inspected; the body is never logged, returned, or put
    into an exception message.
    """
    addresses = _addresses(email, len(stays))
    outcomes = []
    async with _client(transport, base_url) as client:
        for index, stay in enumerate(stays):
            try:
                response = await client.post(
                    f"/api/reserve/{stay.desk_id}",
                    json=_payload(stay, addresses[index]),
                )
            except (httpx.TransportError, ValueError, TypeError) as exc:
                logger.warning("Reserve transport failed for resource %s", stay.desk_id)
                return [
                    *outcomes,
                    StayOutcome(
                        status=UNKNOWN, phase=SUBMIT, error_type=type(exc).__name__
                    ),
                    *_remaining(stays, index + 1),
                ]
            if response.status_code >= 500:
                logger.warning(
                    "Reserve returned %s for resource %s",
                    response.status_code,
                    stay.desk_id,
                )
                return [
                    *outcomes,
                    StayOutcome(
                        status=UNKNOWN, phase=SUBMIT, status_code=response.status_code
                    ),
                    *_remaining(stays, index + 1),
                ]
            if response.is_error:
                return [
                    *outcomes,
                    StayOutcome(
                        status=REJECTED,
                        phase=SUBMIT,
                        status_code=response.status_code,
                    ),
                    *_remaining(stays, index + 1),
                ]
            try:
                data = response.json()
            except ValueError:
                logger.warning(
                    "Unparseable reserve answer for resource %s", stay.desk_id
                )
                return [
                    *outcomes,
                    StayOutcome(status=UNKNOWN, phase=SUBMIT),
                    *_remaining(stays, index + 1),
                ]
            if not isinstance(data, dict) or data.get("success") != CONFIRMATION_SENT:
                logger.warning(
                    "Unexpected reserve answer for resource %s", stay.desk_id
                )
                return [
                    *outcomes,
                    StayOutcome(status=UNKNOWN, phase=SUBMIT),
                    *_remaining(stays, index + 1),
                ]
            outcomes.append(StayOutcome(status=CONFIRMATION_REQUESTED, phase=SUBMIT))
    return outcomes


async def book_itinerary(
    stays, *, transport=None, base_url=BASE_URL, email="", now=None
):
    """Revalidate every stay, then submit once per stay in order.

    Accepts either a list of `BookingStay` values or any object with `.stays`.
    """
    stays = stays if isinstance(stays, list) else stays_from_plan(stays)
    checked = await revalidate(stays, transport=transport, base_url=base_url, now=now)
    if any(outcome.status != PASSED for outcome in checked):
        # A stay that passed preflight but was never submitted keeps the
        # "not submitted" wording the booking dialog has always shown.
        return [
            outcome if outcome.status != PASSED else StayOutcome(status=NOT_SUBMITTED)
            for outcome in checked
        ]
    return await submit(stays, transport=transport, base_url=base_url, email=email)
