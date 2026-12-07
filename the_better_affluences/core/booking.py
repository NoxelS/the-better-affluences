"""Revalidate and submit desk reservations, with no user interface involved.

Every stay of a plan is revalidated against live Affluences data before anything
is submitted, and the whole plan is submitted or nothing is. A submission is
never retried: an unreadable answer from `/api/reserve` is reported as `unknown`
and stops the run, because the reservation may already exist.
"""

import logging
from datetime import datetime
from typing import Any
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ConfigDict

from .search import Desk, Filters, desk_matches

logger = logging.getLogger(__name__)

BASE_URL = "https://reservation.affluences.com"

# Status vocabulary from docs/agent-tool-contract.md.
CONFIRMATION_REQUESTED = "confirmation_requested"
UNAVAILABLE = "unavailable"
REQUIRES_ADDITIONAL_INFORMATION = "requires_additional_information"
REJECTED = "rejected"
UNKNOWN = "unknown"
NOT_SUBMITTED = "not_submitted"
# Sentinel returned by revalidate() for a stay that passed; not a contract status.
PASSED = "passed"

PREFLIGHT = "preflight"
SUBMIT = "submit"

# The only Affluences answer that means "a confirmation email was sent".
CONFIRMATION_SENT = "reservation_confirm_request_send"


class Stay(BaseModel):
    """One bookable interval. Deliberately independent of the search models."""

    model_config = ConfigDict(frozen=True)

    library_id: str
    library_name: str
    room_name: str
    resource_type: int
    resource_id: int
    desk_name: str
    start: datetime
    end: datetime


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


def stays_from_plan(plan: Any) -> list[Stay]:
    """Convert search `Match` stays, in order, into plain `Stay` values."""
    return [
        Stay(
            library_id=str(match.library.id),
            library_name=match.library.primary_name,
            room_name=match.room.localized_description,
            resource_type=match.room.resource_type,
            resource_id=match.desks[0].resource_id,
            desk_name=match.desks[0].resource_name,
            start=match.start,
            end=match.end,
        )
        for match in plan.stays
    ]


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


async def revalidate(stays, *, transport=None, base_url=BASE_URL):
    """Check every stay live without submitting anything.

    Returns one outcome per stay. A stay that passed gets `PASSED`; the first
    problem stops the walk and every later stay is reported `NOT_SUBMITTED`.
    """
    outcomes = []
    async with _client(transport, base_url) as client:
        for index, stay in enumerate(stays):
            day = stay.start.date().isoformat()
            try:
                filters = await client.get(
                    f"/api/sites/{quote(stay.library_id, safe='')}"
                    f"/types/{stay.resource_type}/filters",
                    params={"date": day},
                )
                filters.raise_for_status()
                available = await client.get(
                    f"/api/resources/{quote(stay.library_id, safe='')}/available",
                    params={"date": day, "type": stay.resource_type},
                )
                available.raise_for_status()
                resource = next(
                    (
                        Desk.model_validate(item)
                        for item in available.json()
                        if item.get("resource_id") == stay.resource_id
                    ),
                    None,
                )
                duration = int((stay.end - stay.start).total_seconds() / 60)
                if (
                    resource is None
                    or duration not in Filters.model_validate(filters.json()).durations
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
                    for key, value in extra.items()
                    if key.endswith("_required") and value
                ):
                    return [
                        *outcomes,
                        StayOutcome(
                            status=REQUIRES_ADDITIONAL_INFORMATION, phase=PREFLIGHT
                        ),
                        *_remaining(stays, index + 1),
                    ]
            except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
                logger.warning("Preflight for resource %s failed", stay.resource_id)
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

    The Affluences answer carries authentication and cancellation tokens. Only
    the `success` flag is inspected; the body is never logged, returned, or put
    into an exception message.
    """
    outcomes = []
    async with _client(transport, base_url) as client:
        for index, stay in enumerate(stays):
            try:
                response = await client.post(
                    f"/api/reserve/{stay.resource_id}", json=_payload(stay, email)
                )
            except (httpx.TransportError, ValueError, TypeError) as exc:
                logger.warning(
                    "Reserve transport failed for resource %s", stay.resource_id
                )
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
                    stay.resource_id,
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
                    "Unparseable reserve answer for resource %s", stay.resource_id
                )
                return [
                    *outcomes,
                    StayOutcome(status=UNKNOWN, phase=SUBMIT),
                    *_remaining(stays, index + 1),
                ]
            if not isinstance(data, dict) or data.get("success") != CONFIRMATION_SENT:
                logger.warning(
                    "Unexpected reserve answer for resource %s", stay.resource_id
                )
                return [
                    *outcomes,
                    StayOutcome(status=UNKNOWN, phase=SUBMIT),
                    *_remaining(stays, index + 1),
                ]
            outcomes.append(StayOutcome(status=CONFIRMATION_REQUESTED, phase=SUBMIT))
    return outcomes


async def book_itinerary(stays, *, transport=None, base_url=BASE_URL, email=""):
    """Revalidate every stay, then submit once per stay in order.

    Accepts either a list of `Stay` values or any object with `.stays`.
    """
    stays = stays if isinstance(stays, list) else stays_from_plan(stays)
    checked = await revalidate(stays, transport=transport, base_url=base_url)
    if any(outcome.status != PASSED for outcome in checked):
        # A stay that passed preflight but was never submitted keeps the
        # "not submitted" wording the booking dialog has always shown.
        return [
            outcome if outcome.status != PASSED else StayOutcome(status=NOT_SUBMITTED)
            for outcome in checked
        ]
    return await submit(stays, transport=transport, base_url=base_url, email=email)
