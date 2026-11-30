"""Whole-day single-person booking statistics from validated availability."""

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from .search import Desk, Filters, Room

DURATIONS = (60, 120, 180, 240)
STARTS = tuple(range(9 * 60, 22 * 60, 60))


def _percent(part: int, total: int) -> float | None:
    return 100 * part / total if total else None


@dataclass(frozen=True)
class LibraryStatistics:
    library_id: str
    name: str
    seats: int
    analyzed_seats: int
    max_minutes: int
    duration_seats: tuple[int, int, int, int]
    available_minutes: int
    total_minutes: int
    issues: tuple[str, ...] = ()
    windows: tuple[tuple[tuple[int, int], ...], ...] = ()

    @property
    def unknown_seats(self) -> int:
        return self.seats - self.analyzed_seats

    @property
    def seat_time_percent(self) -> float | None:
        return _percent(self.available_minutes, self.total_minutes)

    def duration_percent(self, minutes: int) -> float | None:
        return _percent(
            self.duration_seats[DURATIONS.index(minutes)], self.analyzed_seats
        )

    def window_percent(self, start: int, minutes: int) -> float | None:
        available, known = self.windows[DURATIONS.index(minutes)][STARTS.index(start)]
        return _percent(available, known)


@dataclass(frozen=True)
class DayOverview:
    libraries: tuple[LibraryStatistics, ...]

    @property
    def seats(self) -> int:
        return sum(library.seats for library in self.libraries)

    @property
    def available_minutes(self) -> int:
        return sum(library.available_minutes for library in self.libraries)

    @property
    def total_minutes(self) -> int:
        return sum(library.total_minutes for library in self.libraries)

    @property
    def seat_time_percent(self) -> float | None:
        return _percent(self.available_minutes, self.total_minutes)

    def select(self, library_ids: set[str]) -> "DayOverview":
        if not library_ids:
            return self
        return DayOverview(
            tuple(
                library
                for library in self.libraries
                if library.library_id in library_ids
            )
        )


@lru_cache(maxsize=256)
def _minute(hour: str) -> int:
    if not re.fullmatch(r"[0-9]{2}:[0-9]{2}", hour):
        raise ValueError(f"Invalid slot time: {hour}")
    hours, minutes = map(int, hour.split(":"))
    if hours > 23 or minutes > 59:
        raise ValueError(f"Invalid slot time: {hour}")
    return hours * 60 + minutes


@lru_cache(maxsize=4096)
def _valid_window(day: date | None, zone: str, start: int, duration: int) -> bool:
    end = start + duration
    if end >= 1440:
        return False
    if day is None:
        return True
    local = datetime.combine(day, time(start // 60, start % 60), ZoneInfo(zone))
    until = (local.astimezone(UTC) + timedelta(minutes=duration)).astimezone(
        local.tzinfo
    )
    return (
        until.date() == day
        and until.utcoffset() == local.utcoffset()
        and until.hour * 60 + until.minute == end
    )


def _analyze(
    desk: Desk, filters: Filters, day: date | None
) -> tuple[set[int], int, int]:
    if desk.static_time_slot:
        raise ValueError("Static time-slot rules are unsupported")
    eligible = not (
        (desk.min_places is not None and desk.min_places > 1)
        or (desk.max_places is not None and desk.max_places < 1)
    )
    slots = sorted(
        ((_minute(slot.hour), slot) for slot in desk.hours), key=lambda item: item[0]
    )
    available_minutes = 0
    total_minutes = 0
    runs = []
    boundaries = []
    previous_end = -1
    for start, slot in slots:
        end = start + slot.granularity
        if start < previous_end:
            raise ValueError("Duplicate or overlapping slot times")
        if end > 1440:
            raise ValueError("Cross-midnight slots are unsupported")
        free = eligible and slot.state == "available" and slot.places_bookable > 0
        total_minutes += slot.granularity
        if free:
            available_minutes += slot.granularity
            if boundaries and start == previous_end:
                boundaries.append(end)
            else:
                if boundaries:
                    runs.append(boundaries)
                boundaries = [start, end]
        else:
            if boundaries:
                runs.append(boundaries)
            boundaries = []
        previous_end = end
    if boundaries:
        runs.append(boundaries)
    possible = set()
    durations = {duration for duration in filters.durations if duration > 0}
    for points in runs:
        ends = set(points)
        span = points[-1] - points[0]
        for duration in durations:
            if (
                duration <= span
                and duration not in possible
                and any(
                    start + duration in ends
                    and _valid_window(day, desk.site_timezone, start, duration)
                    for start in points[:-1]
                )
            ):
                possible.add(duration)
    return possible, available_minutes, total_minutes


def summarize_libraries(
    rooms: list[Room],
    records: dict[tuple[str, int], tuple[Filters, list[Desk]]],
    *,
    day: date | None = None,
) -> DayOverview:
    """Count each resource once; do not treat unmeasurable data as closed seats."""
    names = {str(room.library.id): room.library.primary_name for room in rooms}
    resources = {library_id: {} for library_id in names}
    issues = {library_id: [] for library_id in names}
    seen = set()
    for room in rooms:
        library_id = str(room.library.id)
        key = (library_id, room.room.resource_type)
        if key in seen:
            continue
        seen.add(key)
        if key not in records:
            issues[library_id].append(f"Missing room type {key[1]}")
            continue
        filters, desks = records[key]
        for desk in desks:
            identity = desk.resource_id
            resource = (filters, desk)
            if (
                identity in resources[library_id]
                and resources[library_id][identity] != resource
            ):
                resources[library_id][identity] = None
            else:
                resources[library_id][identity] = resource
    libraries = []
    for library_id, name in sorted(
        names.items(), key=lambda item: (item[1].casefold(), item[0])
    ):
        counts = [0, 0, 0, 0]
        windows = [[[0, 0] for _ in STARTS] for _ in DURATIONS]
        analyzed = longest = available = total = 0
        for identity, resource in resources[library_id].items():
            try:
                if resource is None:
                    raise ValueError("Conflicting data for the same resource")
                filters, desk = resource
                possible, free_minutes, all_minutes = _analyze(desk, filters, day)
            except (ValueError, KeyError) as exc:
                issues[library_id].append(f"Desk {identity}: {exc}")
                continue
            slots = {_minute(slot.hour): slot for slot in desk.hours}
            covering_starts = {}
            for slot_start, slot in slots.items():
                for start in STARTS:
                    if slot_start <= start < slot_start + slot.granularity:
                        covering_starts[start] = slot_start
            eligible = not (
                (desk.min_places is not None and desk.min_places > 1)
                or (desk.max_places is not None and desk.max_places < 1)
            )
            for duration_index, minutes in enumerate(DURATIONS):
                for start_index, start in enumerate(STARTS):
                    end = start + minutes
                    cursor = covering_starts.get(start, start)
                    free = (
                        cursor == start
                        and eligible
                        and minutes in filters.durations
                        and _valid_window(day, desk.site_timezone, start, minutes)
                    )
                    while cursor < end and cursor in slots:
                        slot = slots[cursor]
                        free = (
                            free
                            and slot.state == "available"
                            and slot.places_bookable > 0
                        )
                        cursor += slot.granularity
                    if cursor >= end:
                        windows[duration_index][start_index][1] += 1
                        windows[duration_index][start_index][0] += (
                            free and cursor == end
                        )
            analyzed += 1
            longest = max(longest, max(possible, default=0))
            available += free_minutes
            total += all_minutes
            for index, duration in enumerate(DURATIONS):
                counts[index] += duration in possible
        libraries.append(
            LibraryStatistics(
                library_id,
                name,
                len(resources[library_id]),
                analyzed,
                longest,
                tuple(counts),
                available,
                total,
                tuple(issues[library_id]),
                tuple(tuple(tuple(cell) for cell in row) for row in windows),
            )
        )
    return DayOverview(tuple(libraries))
