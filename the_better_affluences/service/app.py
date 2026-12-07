"""Headless HTTP tool service implementing docs/agent-tool-contract.md.

The service is unauthenticated at the network layer and relies on the ClusterIP
boundary; it must never be reachable from outside the cluster.

Secret handling: the Affluences reserve answer carries authentication and
cancellation tokens. Only its `success` flag is inspected, no response body is
logged, and error messages never quote an upstream body or an email address.
"""

import asyncio
import json
import logging
import re
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

import httpx
from fastapi import FastAPI, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..core import booking
from ..core.api.async_client import AsyncAffluencesClient
from ..core.search import (
    Desk,
    Filters,
    Room,
    SearchFailure,
    SearchParameters,
    load_rooms,
    search_rooms,
)
from ..core.statistics import summarize_libraries
from .plans import Plan, PlanStore, RefStore

logger = logging.getLogger(__name__)

ZONE = ZoneInfo("Europe/Rome")
DEFAULT_DATA_DIR = Path(".data")
DEFAULT_PLAN_TTL_SECONDS = 900

HoppingScope = Literal["off", "room-only", "library-only", "city-hopping"]

# A ref is exactly `library/resource_type/resource_id`; anything else is refused
# before it can reach a URL or a database.
REF = re.compile(r"[-0-9a-fA-F]{1,64}/[0-9]{1,12}/[0-9]{1,12}")

# An address checked as a whole: local part, at sign, dotted domain.
ADDRESS = re.compile(
    r"[^@<>\\\s,;:\"']{1,64}"
    r"@[-0-9A-Za-z](?:[-0-9A-Za-z]*[-0-9A-Za-z])?"
    r"(?:\.[-0-9A-Za-z](?:[-0-9A-Za-z]*[-0-9A-Za-z])?)+"
)

DETAILS = {
    booking.CONFIRMATION_REQUESTED: (
        "Affluences sent a confirmation email. The reservation is not effective "
        "until that email is confirmed."
    ),
    booking.UNAVAILABLE: "Live availability changed; nothing was submitted.",
    booking.REQUIRES_ADDITIONAL_INFORMATION: (
        "That room needs more information; nothing was submitted."
    ),
    booking.REJECTED: "Affluences rejected the request; nothing further was sent.",
    booking.UNKNOWN: "The outcome is unknown. Do not retry; check your email first.",
}

# A submission that did not clearly succeed is an upstream failure, not a
# successful answer.
CODES = {
    booking.CONFIRMATION_REQUESTED: 200,
    booking.UNAVAILABLE: 409,
    booking.REQUIRES_ADDITIONAL_INFORMATION: 409,
    booking.REJECTED: 502,
    booking.UNKNOWN: 502,
}


def validate_email(value: str) -> str:
    value = value.strip()
    if len(value) > 254 or not re.fullmatch(ADDRESS, value):
        raise ValueError("Email address is not valid")
    return value


def summary_of(stay: booking.Stay) -> str:
    return (
        f"{stay.library_name}, {stay.room_name}, {stay.desk_name}, "
        f"{stay.start:%Y-%m-%d %H:%M}-{stay.end:%H:%M}"
    )


def clock(value: datetime) -> str:
    return value.astimezone(ZONE).strftime("%Y-%m-%dT%H:%M")


def local(value: datetime) -> str:
    return value.astimezone(ZONE).isoformat()


def describe(errors) -> str:
    """Field messages only. Never quotes a submitted value or an upstream body."""
    return "; ".join(
        f"{'.'.join(str(part) for part in error['loc'][1:]) or 'body'}: {error['msg']}"
        for error in errors
    )


def reason_for(status: str) -> str:
    if status == booking.REQUIRES_ADDITIONAL_INFORMATION:
        return "That room needs more information; please book it on the website"
    return "That desk is no longer available"


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: date
    start_time: str
    duration_minutes: int = Field(gt=0, le=1440)
    libraries: list[str] = Field(default_factory=list)
    hopping_scope: HoppingScope = "off"
    max_hops: int = Field(default=0, ge=0)
    max_results: int = Field(default=20, ge=1, le=200)


class ProposeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ref: str
    email: str

    def address(self) -> str:
        return validate_email(self.email)


class ConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_id: str


class _Snapshot:
    """Present loaded records to the synchronous search API."""

    def __init__(self, records):
        self.records = records

    def reservation_filters(self, site_id, type_id, day):
        return self.records[(site_id, type_id)][0]

    def availability(self, site_id, type_id, day, start_hour=None):
        return self.records[(site_id, type_id)][1]


@dataclass
class LoadedDay:
    """Raw filters and desks for one date. Slot arrays never leave the process."""

    day: date
    rooms: list[Room]
    records: dict[tuple[str, int], tuple[Any, list[Any]]]
    fetched_at: datetime
    failures: list[SearchFailure] = field(default_factory=list)

    def snapshot(self):
        return _Snapshot(self.records)

    def parsed(self):
        return {
            key: (
                Filters.model_validate(filters),
                [Desk.model_validate(desk) for desk in desks],
            )
            for key, (filters, desks) in self.records.items()
        }


class ToolService:
    """Catalogue, live day data, pending plans and the confirmed-plan journal."""

    def __init__(
        self,
        *,
        data_dir: Path | str = DEFAULT_DATA_DIR,
        plan_ttl_seconds: int = DEFAULT_PLAN_TTL_SECONDS,
        transport: httpx.BaseTransport | None = None,
    ):
        self.data_dir = Path(data_dir)
        self.transport = transport
        self.ttl = timedelta(seconds=plan_ttl_seconds)
        self.plans = PlanStore(self.data_dir / "confirmed.sqlite3", self.ttl)
        self.refs = RefStore(self.ttl)
        self.rooms: list[Room] = []
        self.catalogue_error: str | None = None

    def open(self) -> None:
        self.plans.open()
        try:
            self.rooms = load_rooms(self.data_dir / "static.sqlite3")
        except (FileNotFoundError, ValueError) as exc:
            self.catalogue_error = str(exc)
            logger.warning("Static catalogue unavailable: %s", type(exc).__name__)

    def close(self) -> None:
        self.plans.close()

    def blocked(self) -> JSONResponse | None:
        if self.catalogue_error is None:
            return None
        return JSONResponse(
            status_code=503, content={"error": "Library catalogue is not loaded"}
        )

    async def load_day(self, day: date, rooms: list[Room]) -> LoadedDay:
        """Fetch one date's filters and desks; one bad room must not stop us."""
        records: dict[tuple[str, int], tuple[Any, list[Any]]] = {}
        failures: list[SearchFailure] = []
        fetched_at = datetime.now(UTC)

        async def fetch(client, room):
            nonlocal fetched_at
            site_id, type_id = str(room.library.id), room.room.resource_type
            raw_filters, raw_desks = await asyncio.gather(
                client.reservation_filters(site_id, type_id, day.isoformat()),
                client.availability(site_id, type_id, day.isoformat()),
            )
            if not isinstance(raw_desks, list):
                raise ValueError(  # noqa: TRY004
                    "Availability response must contain an array of desks"
                )
            fetched_at = min(fetched_at, client.fetched_at)
            return (site_id, type_id), (raw_filters, raw_desks)

        async with AsyncAffluencesClient(
            self.data_dir / "cache.sqlite3",
            transport=self.transport,
            concurrency=8,
        ) as client:
            results = await asyncio.gather(
                *(fetch(client, room) for room in rooms), return_exceptions=True
            )
        for room, result in zip(rooms, results, strict=True):
            if isinstance(result, BaseException):
                logger.warning(
                    "Could not load room type %s of %s",
                    room.room.resource_type,
                    room.library.id,
                )
                failures.append(
                    SearchFailure(
                        library_id=str(room.library.id),
                        resource_type=room.room.resource_type,
                        message=f"Could not load availability: {type(result).__name__}",
                    )
                )
                continue
            key, value = result
            records[key] = value
        return LoadedDay(day, rooms, records, fetched_at, failures)


def create_app(
    *,
    data_dir: Path | str = DEFAULT_DATA_DIR,
    plan_ttl_seconds: int = DEFAULT_PLAN_TTL_SECONDS,
    transport: httpx.BaseTransport | None = None,
) -> FastAPI:
    """Build the application. `transport` injects a mock HTTP boundary."""
    service = ToolService(
        data_dir=data_dir,
        plan_ttl_seconds=plan_ttl_seconds,
        transport=transport,
    )

    @asynccontextmanager
    async def lifespan(app):
        service.open()
        try:
            yield
        finally:
            service.close()

    app = FastAPI(title="Affluences desk tools", version="1.0.0", lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        # Never echo the submitted body back; it may hold an email address.
        return JSONResponse(status_code=422, content={"error": describe(exc.errors())})

    @app.exception_handler(json.JSONDecodeError)
    async def malformed(request, exc):
        return JSONResponse(
            status_code=422, content={"error": "Body is not valid JSON"}
        )

    @app.exception_handler(Exception)
    async def unexpected(request, exc):
        # An exception message may quote an upstream body. Report the type only.
        logger.error("Unhandled %s in %s", type(exc).__name__, request.url.path)
        return JSONResponse(status_code=500, content={"error": "Internal error"})

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz():
        blocked = service.blocked()
        return blocked or {"status": "ready"}

    @app.get("/v1/libraries")
    async def libraries():
        blocked = service.blocked()
        if blocked is not None:
            return blocked
        grouped: dict[str, list[Room]] = {}
        for room in service.rooms:
            grouped.setdefault(str(room.library.id), []).append(room)
        return {
            "libraries": [
                {
                    "id": library_id,
                    "name": rooms[0].library.primary_name,
                    "rooms": [
                        {
                            "resource_type": room.room.resource_type,
                            "name": room.room.localized_description,
                            "min_places": (room.room.model_extra or {}).get(
                                "min_places"
                            ),
                        }
                        for room in rooms
                    ],
                }
                for library_id, rooms in grouped.items()
            ]
        }

    @app.get("/v1/day-overview")
    async def day_overview(date_value: Annotated[str, Query(alias="date")]):
        blocked = service.blocked()
        if blocked is not None:
            return blocked
        try:
            day = date.fromisoformat(date_value)
        except ValueError:
            return JSONResponse(
                status_code=422, content={"error": "date must be YYYY-MM-DD"}
            )
        try:
            loaded = await service.load_day(day, service.rooms)
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("Could not load %s: %s", day, type(exc).__name__)
            return JSONResponse(
                status_code=502,
                content={"error": "Availability could not be loaded"},
            )
        overview = summarize_libraries(loaded.rooms, loaded.parsed(), day=day)
        return {
            "date": day.isoformat(),
            "fetched_at": local(loaded.fetched_at),
            "libraries": [
                {
                    "id": item.library_id,
                    "name": item.name,
                    "max_bookable_minutes": item.max_minutes,
                    "free_seat_minutes": item.available_minutes,
                }
                for item in overview.libraries
            ],
        }

    @app.post("/v1/search")
    async def search(request: SearchRequest):
        blocked = service.blocked()
        if blocked is not None:
            return blocked
        try:
            start = datetime.combine(
                request.date, time.fromisoformat(request.start_time), ZONE
            )
            parameters = SearchParameters(
                start=start,
                duration=request.duration_minutes,
                hopping_scope=request.hopping_scope,
                max_hops=request.max_hops,
                max_results=request.max_results,
            )
        except (ValidationError, ValueError) as exc:
            return JSONResponse(
                status_code=422, content={"error": describe(exc.errors())}
            )
        rooms = [
            room
            for room in service.rooms
            if not request.libraries or str(room.library.id) in request.libraries
        ]
        try:
            loaded = await service.load_day(request.date, rooms)
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("Could not load %s: %s", request.date, type(exc).__name__)
            return JSONResponse(
                status_code=502,
                content={"error": "Availability could not be loaded"},
            )
        result = await asyncio.to_thread(
            search_rooms, loaded.snapshot(), loaded.rooms, parameters
        )
        candidates = []
        for match in sorted(
            result.matches,
            key=lambda item: (
                -len(item.desks),
                item.library.primary_name.casefold(),
                item.room.resource_type,
            ),
        ):
            for desk in sorted(match.desks, key=lambda item: item.resource_id):
                ref = (
                    f"{match.library.id}/{match.room.resource_type}/{desk.resource_id}"
                )
                candidates.append(
                    (
                        ref,
                        booking.Stay(
                            library_id=str(match.library.id),
                            library_name=match.library.primary_name,
                            room_name=match.room.localized_description,
                            resource_type=match.room.resource_type,
                            resource_id=desk.resource_id,
                            desk_name=desk.resource_name,
                            start=match.start,
                            end=match.end,
                        ),
                        {
                            "ref": ref,
                            "library_id": str(match.library.id),
                            "library_name": match.library.primary_name,
                            "room_type": match.room.resource_type,
                            "room_name": match.room.localized_description,
                            "resource_id": desk.resource_id,
                            "desk_name": desk.resource_name,
                            "start": clock(match.start),
                            "end": clock(match.end),
                        },
                    )
                )
        returned = candidates[: request.max_results]
        # Store only the refs the client receives. The store is bounded, so
        # keeping a ref for every match would let one large search evict its
        # own best candidates and make them unproposeable.
        for ref, stay, _ in returned:
            service.refs.put(ref, stay)
        return {
            "fetched_at": local(loaded.fetched_at),
            "candidates": [body for _, _, body in returned],
            "failures": [
                failure.model_dump() for failure in [*result.failures, *loaded.failures]
            ],
            "truncated": len(candidates) > request.max_results,
        }

    @app.post("/v1/propose")
    async def propose(request: ProposeRequest):
        blocked = service.blocked()
        if blocked is not None:
            return blocked
        if not REF.fullmatch(request.ref):
            return JSONResponse(
                status_code=422, content={"error": "ref is not a search result ref"}
            )
        try:
            email = request.address()
        except ValueError:
            return JSONResponse(
                status_code=422, content={"error": "Email address is not valid"}
            )
        stay = service.refs.get(request.ref)
        if stay is None:
            return JSONResponse(
                status_code=404, content={"error": "Unknown ref; search again"}
            )
        checked = await booking.revalidate([stay], transport=service.transport)
        if checked[0].status != booking.PASSED:
            return JSONResponse(
                status_code=409, content={"error": reason_for(checked[0].status)}
            )
        plan = Plan(
            plan_id=uuid.uuid4().hex[:8],
            email=email,
            stay=stay,
            summary=summary_of(stay),
            expires_at=datetime.now(UTC) + service.ttl,
        )
        service.plans.put(plan)
        return {
            "plan_id": plan.plan_id,
            "email": plan.email,
            "summary": plan.summary,
            "library_name": stay.library_name,
            "room_name": stay.room_name,
            "desk_name": stay.desk_name,
            "start": clock(stay.start),
            "end": clock(stay.end),
            "expires_at": local(plan.expires_at),
        }

    @app.post("/v1/confirm")
    async def confirm(request: ConfirmRequest):
        # The journal is consulted first: a replayed plan_id is refused even
        # after the plan itself has expired from memory.
        if service.plans.claimed(request.plan_id):
            return JSONResponse(
                status_code=409,
                content={"error": "This plan was already confirmed; check your email"},
            )
        plan = service.plans.get(request.plan_id)
        if plan is None:
            return JSONResponse(
                status_code=404,
                content={"error": "Unknown or expired plan; search again"},
            )
        # Claim before submitting, so a crash or an unknown answer still burns
        # the plan and a duplicate reservation stays impossible.
        if not service.plans.claim(plan.plan_id):
            return JSONResponse(
                status_code=409, content={"error": "This plan was already confirmed"}
            )
        outcome = (
            await booking.submit(
                [plan.stay], transport=service.transport, email=plan.email
            )
        )[0]
        service.plans.forget(plan.plan_id)
        code = CODES.get(outcome.status, 502)
        return JSONResponse(
            status_code=code,
            content={
                "status": outcome.status,
                "summary": plan.summary,
                "detail": DETAILS.get(outcome.status, DETAILS[booking.UNKNOWN]),
            },
        )

    return app
