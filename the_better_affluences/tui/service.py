"""Background loading and parsed local snapshots for the search interface."""

import asyncio
import json
import sqlite3
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from functools import cached_property
from pathlib import Path

import httpx

from ..core.api.async_client import AsyncAffluencesClient
from ..core.availability_data import AvailabilitySnapshot, fetch_day
from ..core.booking import BookingStay
from ..core.models import LibraryRecord, ReservationInfo, SiteSearchResponse
from ..core.search import Desk, Filters, Room, desk_matches, load_rooms, search_rooms
from ..core.search_config import RoutingRules
from ..core.static_data import PLAYLIST_ID, STUDY_ROOM_IMAGE, save_records
from ..core.statistics import summarize_libraries


@dataclass
class DayData:
    day: date
    rooms: list[Room]
    records: dict[tuple[str, int], tuple[Filters, list[Desk]]]
    fetched_at: datetime
    expires_at: float
    routing: RoutingRules = field(default_factory=RoutingRules)

    @cached_property
    def overview(self):
        return summarize_libraries(self.rooms, self.records, day=self.day)

    @property
    def stale(self):
        return self.expires_at <= time.time()

    @property
    def durations(self):
        return sorted(
            {
                value
                for filters, _ in self.records.values()
                for value in filters.durations
                if value > 0
            }
        )

    @property
    def search_durations(self):
        """Elapsed windows may be longer than any individual booking."""
        return (
            sorted(set(self.durations) | set(range(15, 1440, 15)))
            if self.durations
            else []
        )

    def _record(self, site_id, type_id, day):
        if day != self.day.isoformat():
            raise ValueError("Requested date differs from the loaded snapshot")
        return self.records[(site_id, type_id)]

    def reservation_filters(self, site_id, type_id, date):
        return self._record(site_id, type_id, date)[0]

    def availability(self, site_id, type_id, date, start_hour=None):
        return self._record(site_id, type_id, date)[1]

    def search(self, parameters, libraries):
        rooms = [
            room
            for room in self.rooms
            if not libraries or str(room.library.id) in libraries
        ]
        # Pydantic model_validate returns existing instances without reparsing.
        return search_rooms(self, rooms, parameters, routing=self.routing)


class _RawDay:
    """Adapt parsed data to the existing atomic snapshot writer once per load."""

    def __init__(self, day):
        self.day = day

    def reservation_filters(self, *args):
        return self.day.reservation_filters(*args).model_dump()

    def availability(self, *args):
        return [desk.model_dump() for desk in self.day.availability(*args)]


async def _gather(coroutines):
    tasks = [asyncio.create_task(coroutine) for coroutine in coroutines]
    try:
        return await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@dataclass
class BookingOutcome:
    stay: object
    status: str


class SearchService:
    def __init__(self, data_dir=Path(".data"), *, transport=None, concurrency=8):
        self.data_dir = Path(data_dir)
        self.transport = transport
        self.concurrency = concurrency
        self.days = OrderedDict()
        self.routing = RoutingRules.load(self.data_dir / "search-routing.json")

    async def book_itinerary(self, plan, email):
        statuses = await self.request_stays(
            [BookingStay.from_match(stay) for stay in plan.stays],
            [email] * len(plan.stays),
        )
        return [
            BookingOutcome(stay, status)
            for stay, status in zip(plan.stays, statuses, strict=True)
        ]

    async def request_stays(
        self, stays: list[BookingStay], emails: list[str]
    ) -> list[str]:
        """Freshly validate every exact stay, then submit each once in order."""
        outcomes = [BookingOutcome(stay, "not submitted") for stay in stays]
        if len(emails) != len(stays):
            raise ValueError("Provide one email per desk request")
        await self._request_bookings(outcomes, emails)
        return [outcome.status for outcome in outcomes]

    async def _request_bookings(self, outcomes, emails):
        async with httpx.AsyncClient(
            headers={
                "x-service-name": "website",
                "User-Agent": "website-ssr",
                "Accept-Language": "it",
            },
            transport=self.transport,
            timeout=10.0,
        ) as client:
            base = "https://reservation.affluences.com"
            snapshots = {}
            try:
                for outcome in outcomes:
                    stay = outcome.stay
                    date = stay.start.date().isoformat()
                    site = stay.library_id
                    kind = stay.room_type
                    if stay.start <= datetime.now(UTC):
                        outcome.status = "start time has passed"
                        return
                    key = (site, kind, date)
                    if key not in snapshots:
                        filters = await client.get(
                            f"{base}/api/sites/{site}/types/{kind}/filters",
                            params={"date": date},
                        )
                        filters.raise_for_status()
                        available = await client.get(
                            f"{base}/api/resources/{site}/available",
                            params={"date": date, "type": kind},
                        )
                        available.raise_for_status()
                        data = available.json()
                        if not isinstance(data, list) or not all(
                            isinstance(item, dict) for item in data
                        ):
                            raise ValueError("Invalid availability response")
                        snapshots[key] = (
                            Filters.model_validate(filters.json()).durations,
                            {item.get("resource_id"): item for item in data},
                        )
                    durations, desks = snapshots[key]
                    raw_desk = desks.get(stay.desk_id)
                    resource = Desk.model_validate(raw_desk) if raw_desk else None
                    duration = int((stay.end - stay.start).total_seconds() / 60)
                    if (
                        resource is None
                        or resource.resource_type != kind
                        or duration not in durations
                        or not desk_matches(resource, stay.start, stay.end)
                    ):
                        outcome.status = "unavailable"
                        return
                    extra = resource.model_extra or {}
                    if any(
                        value
                        for key, value in extra.items()
                        if key.endswith("_required") and value
                    ):
                        outcome.status = (
                            "requires additional information; use the website"
                        )
                        return
            except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
                outcome.status = f"preflight failed: {type(exc).__name__}"
                return
            for outcome, email in zip(outcomes, emails, strict=True):
                stay = outcome.stay
                payload = {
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
                try:
                    response = await client.post(
                        f"{base}/api/reserve/{stay.desk_id}", json=payload
                    )
                    if response.status_code >= 500:
                        outcome.status = (
                            "unknown outcome; check your email before retrying"
                        )
                        break
                    if response.is_error:
                        outcome.status = f"rejected (HTTP {response.status_code})"
                        break
                    data = response.json()
                    if isinstance(data, dict) and (
                        data.get("success") == "reservation_confirm_request_send"
                    ):
                        outcome.status = "confirmation requested"
                    else:
                        outcome.status = (
                            "unknown response; check your email before retrying"
                        )
                        break
                except (httpx.TransportError, ValueError, TypeError):
                    outcome.status = "unknown outcome; check your email before retrying"
                    break

    def _settings(self, email=None):
        self.data_dir.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.data_dir / "settings.sqlite3") as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            if email is not None:
                db.execute(
                    "INSERT OR REPLACE INTO settings VALUES (?, ?)", ("email", email)
                )
                return None
            row = db.execute(
                "SELECT value FROM settings WHERE key = ?", ("email",)
            ).fetchone()
            return row[0] if row else ""

    async def load_email(self):
        return await asyncio.to_thread(self._settings)

    async def save_email(self, email):
        await asyncio.to_thread(self._settings, email)

    def _search_settings(self, settings=None):
        self.data_dir.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.data_dir / "settings.sqlite3") as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            if settings is not None:
                db.execute(
                    "INSERT OR REPLACE INTO settings VALUES (?, ?)",
                    ("search", json.dumps(settings)),
                )
                return None
            row = db.execute(
                "SELECT value FROM settings WHERE key = ?", ("search",)
            ).fetchone()
            if not row:
                return {}
            try:
                value = json.loads(row[0])
            except (ValueError, TypeError):
                return {}
            return value if isinstance(value, dict) else {}

    async def load_search_settings(self):
        return await asyncio.to_thread(self._search_settings)

    async def save_search_settings(self, settings):
        await asyncio.to_thread(self._search_settings, settings)

    def _client(self, force=False):
        return AsyncAffluencesClient(
            self.data_dir / "cache.sqlite3",
            transport=self.transport,
            concurrency=self.concurrency,
            force=force,
        )

    async def load_static(self, progress):
        async with self._client() as client:
            libraries = []
            seen = set()
            page = 0
            while True:
                progress(f"Discovering libraries / page {page + 1}")
                result = SiteSearchResponse.model_validate(
                    await client.search_sites(
                        {"playlist_id": PLAYLIST_ID, "page": page}
                    )
                ).data
                ids = {str(site.id) for site in result.results}
                if ids and ids <= seen:
                    raise ValueError("Search returned no new libraries")
                seen.update(ids)
                libraries.extend(
                    site
                    for site in result.results
                    if any(
                        status.state == "booking_available" for status in site.status
                    )
                )
                if len(result.results) < result.max_size:
                    break
                page += 1
            done = 0

            async def fetch(library):
                nonlocal done
                raw = await client.reservation_info(str(library.id))
                info = ReservationInfo.model_validate(raw)
                record = LibraryRecord(
                    library=library,
                    rooms=[
                        room for room in info.types if room.image == STUDY_ROOM_IMAGE
                    ],
                    reservation_info=raw,
                )
                done += 1
                progress(f"Libraries {done}/{len(libraries)}")
                return record

            records = await _gather(fetch(library) for library in libraries)
        progress("Saving library data")
        await asyncio.to_thread(save_records, records, self.data_dir / "static.sqlite3")
        return await self.saved_static()

    async def saved_static(self):
        return await asyncio.to_thread(load_rooms, self.data_dir / "static.sqlite3")

    async def load_day(self, rooms, day, progress, *, force=False, save_snapshot=True):
        manifest = tuple(room.model_dump_json() for room in rooms)
        key = (day, manifest, save_snapshot)
        existing = self.days.get(key)
        if not force and existing is not None and not existing.stale:
            self.days.move_to_end(key)
            return existing
        records = {}
        async with self._client(force) as client:
            progress(f"Room types 0/{len(rooms)}")

            async def fetch(room):
                site_id, type_id = str(room.library.id), room.room.resource_type
                raw_filters, raw_desks = await asyncio.gather(
                    client.reservation_filters(site_id, type_id, day.isoformat()),
                    client.availability(site_id, type_id, day.isoformat()),
                )
                if not isinstance(raw_desks, list):
                    raise ValueError(  # noqa: TRY004
                        "Availability response must contain an array of desks"
                    )

                def parse():
                    filters = Filters.model_validate(raw_filters)
                    desks = [Desk.model_validate(raw) for raw in raw_desks]
                    if any(desk.resource_type != type_id for desk in desks):
                        raise ValueError("Unexpected reservation type in response")
                    return filters, desks

                filters, desks = await asyncio.to_thread(parse)
                records[(site_id, type_id)] = (filters, desks)
                progress(f"Room types {len(records)}/{len(rooms)}")

            await _gather(fetch(room) for room in rooms)
            data = DayData(
                day, rooms, records, client.fetched_at, client.expires_at, self.routing
            )
        if save_snapshot:
            progress("Saving daily snapshot")
            await asyncio.to_thread(
                fetch_day,
                _RawDay(data),
                rooms,
                day,
                self.data_dir / "availability.sqlite3",
            )
        self.days[key] = data
        self.days.move_to_end(key)
        while len(self.days) > 3:
            self.days.popitem(last=False)
        return data

    async def saved_day(self, day):
        def read():
            snapshot = AvailabilitySnapshot(self.data_dir / "availability.sqlite3")
            try:
                rooms = snapshot.rooms(day.isoformat())
                row = snapshot.db.execute(
                    "SELECT fetched_at FROM availability_days WHERE day = ?",
                    (day.isoformat(),),
                ).fetchone()
                records = {}
                for room in rooms:
                    key = (str(room.library.id), room.room.resource_type)
                    records[key] = (
                        Filters.model_validate(
                            snapshot.reservation_filters(*key, day.isoformat())
                        ),
                        [
                            Desk.model_validate(raw)
                            for raw in snapshot.availability(*key, day.isoformat())
                        ],
                    )
                return DayData(
                    day,
                    rooms,
                    records,
                    datetime.fromisoformat(row[0]).astimezone(UTC),
                    0,
                    self.routing,
                )
            finally:
                snapshot.close()

        return await asyncio.to_thread(read)
