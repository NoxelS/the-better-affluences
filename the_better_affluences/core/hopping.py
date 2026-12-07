"""Exact-window routing over independently legal bookings, without network I/O."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, timedelta
from functools import cache
from math import asin, ceil, cos, isfinite, radians, sin, sqrt

from .search import (
    Desk,
    Filters,
    Itinerary,
    Match,
    Room,
    SearchParameters,
    Transfer,
    interval,
)

SCOPES = ("off", "room-only", "library-only", "city-hopping")


@dataclass(slots=True)
class AvailableDesk:
    room: Room
    desk: Desk
    key: tuple[str, int, int | tuple[int, ...]]
    physical_room: tuple[str, str] | None
    city: tuple[str, str, str] | None
    windows: dict[int, tuple[int, ...]]
    companions: tuple[Desk, ...] = ()


def _minute(hour):
    if len(hour) != 5 or hour[2] != ":" or not (hour[:2] + hour[3:]).isdigit():
        raise ValueError(f"Invalid slot time: {hour}")
    hours, minutes = int(hour[:2]), int(hour[3:])
    if hours > 23 or minutes > 59:
        raise ValueError(f"Invalid slot time: {hour}")
    return hours * 60 + minutes


def prepare_room(
    room: Room, filters: Filters, desks: list[Desk], p: SearchParameters, routing=None
):
    """Keep exact slot boundaries and room policy; never trim an illegal booking."""
    start, _ = interval(
        p, str((room.library.model_extra or {}).get("time_zone", "Europe/Rome"))
    )
    library_id = str(room.library.id)
    location = (room.library.model_extra or {}).get("location") or {}
    address = location.get("address") or {}
    city_name = address.get("city")
    city = (
        tuple(
            str(address.get(field) or "").strip().casefold()
            for field in ("country_code", "region", "city")
        )
        if city_name
        else None
    )
    durations = tuple(
        sorted({d for d in filters.durations if p.min_stay_duration <= d <= p.duration})
    )
    prepared = []
    patterns = {}
    identities = {}
    for desk in sorted(desks, key=lambda value: value.resource_id):
        if desk.resource_id in identities:
            if identities[desk.resource_id] != desk:
                raise ValueError("Conflicting duplicate desk records")
            continue
        identities[desk.resource_id] = desk
        desk_start, desk_end = interval(p, desk.site_timezone)
        if desk_start.date() != start.date():
            raise ValueError("Site and desk timezone dates disagree")
        if desk.static_time_slot:
            raise ValueError("Static time-slot rules are unsupported")
        slots = sorted(
            ((_minute(slot.hour), slot) for slot in desk.hours), key=lambda x: x[0]
        )
        previous_end = -1
        runs, boundaries = [], []
        for minute, slot in slots:
            until = minute + slot.granularity
            if minute < previous_end:
                raise ValueError("Duplicate or overlapping slot times")
            if until >= 1440:
                # Midnight itself is not a supported booking end, but earlier
                # boundaries in this run remain usable.
                until = min(until, 1440)
            if minute + slot.granularity > 1440:
                raise ValueError("Cross-midnight slots are unsupported")
            free = slot.state == "available" and slot.places_bookable > 0
            if free:
                if boundaries and minute == previous_end:
                    boundaries.append(until)
                else:
                    if boundaries:
                        runs.append(tuple(boundaries))
                    boundaries = [minute, until]
            else:
                if boundaries:
                    runs.append(tuple(boundaries))
                boundaries = []
            previous_end = until
        if boundaries:
            runs.append(tuple(boundaries))
        if (desk.min_places is not None and desk.min_places > 1) or (
            desk.max_places is not None and desk.max_places < 1
        ):
            continue
        first = desk_start.hour * 60 + desk_start.minute
        final = desk_end.hour * 60 + desk_end.minute
        signature = tuple(runs), first, final
        if signature not in patterns:
            windows = {}
            for run in runs:
                points = set(run)
                for minute in run[:-1]:
                    if minute < first or minute >= final:
                        continue
                    ends = tuple(
                        minute + d - first
                        for d in durations
                        if minute + d <= final
                        and minute + d in points
                        and minute + d < 1440
                    )
                    if ends:
                        windows[minute - first] = ends
            patterns[signature] = windows
        windows = patterns[signature]
        if not windows:
            continue
        physical_id = (desk.model_extra or {}).get("physical_room_id")
        if physical_id is None:
            physical_id = (room.room.model_extra or {}).get("physical_room_id")
        if routing is not None:
            area_key = f"{library_id}/{desk.resource_type}"
            physical_id = routing.rooms.get(
                f"{area_key}/{desk.resource_id}",
                routing.rooms.get(area_key, physical_id),
            )
        physical = (library_id, str(physical_id)) if physical_id is not None else None
        prepared.append(
            AvailableDesk(
                room,
                desk,
                (library_id, desk.resource_type, desk.resource_id),
                physical,
                city,
                windows,
            )
        )
    return prepared


def _coordinates(library):
    location = (library.model_extra or {}).get("location") or {}
    coordinates = location.get("coordinates") or {}
    try:
        lat, lon = float(coordinates["latitude"]), float(coordinates["longitude"])
        if not isfinite(lat) or not isfinite(lon) or abs(lat) > 90 or abs(lon) > 180:
            return None
        return radians(lat), radians(lon)
    except (KeyError, TypeError, ValueError):
        return None


def _travel(first, second):
    """Offline walking estimate: 1.4x direct distance at 60 m/min, plus 5 min."""
    a, b = _coordinates(first), _coordinates(second)
    if a is None or b is None:
        return None
    lat1, lon1 = a
    lat2, lon2 = b
    hav = (
        sin((lat2 - lat1) / 2) ** 2
        + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    )
    metres = 2 * 6371000 * asin(sqrt(min(1, max(0, hav))))
    return ceil(metres * 1.4 / 60) + 5


@dataclass(frozen=True, slots=True)
class Leg:
    desk: int
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class Path:
    legs: tuple[Leg, ...]
    tier: int = 0
    gap: int = 0

    @property
    def burden(self):
        return 10 * (len(self.legs) - 1) + self.gap

    @property
    def rank(self):
        return self.tier, self.burden, self.legs_key

    @property
    def legs_key(self):
        return tuple((leg.desk, leg.start, leg.end) for leg in self.legs)


def solve(desks: list[AvailableDesk], p: SearchParameters, routing=None):
    """Bounded exact search; the one-hop case joins prefixes and suffixes directly.

    Only tied alternatives may be omitted at the result boundary. Multi-hop
    states retain up to K predecessors so pruning preserves the best K scores.
    """
    desks.sort(
        key=lambda d: (
            d.room.library.primary_name.casefold(),
            d.room.room.localized_description.casefold(),
            d.key,
        )
    )
    limit = p.max_results
    found = []
    limited = False
    scope_limit = SCOPES.index(p.hopping_scope)
    hop_limit = (
        min(p.max_hops, p.duration // p.min_stay_duration - 1) if scope_limit else 0
    )
    waits = (0, p.max_wait_room, p.max_wait_library, p.max_wait_city)

    def add(path):
        nonlocal limited
        found.append(path)
        found.sort(key=lambda value: value.rank)
        if len(found) > limit:
            found.pop()
            limited = True

    for i, desk in enumerate(desks):
        if p.duration in desk.windows.get(0, ()):
            add(Path((Leg(i, 0, p.duration),)))
    if len(found) == limit or hop_limit == 0:
        # Zero-hop plans rank above every hopping option. Only skip the hop
        # graph when it cannot enter the best K results or hopping is disabled.
        limited = limited or (len(found) == limit and hop_limit > 0)
        return [_itinerary(path, desks, p, None) for path in found], limited

    @cache
    def movement(a, b):
        first, second = desks[a], desks[b]
        if first.key[0] == second.key[0]:
            if first.key[2] == second.key[2]:
                return None
            tier = (
                1
                if first.physical_room is not None
                and first.physical_room == second.physical_room
                else 2
            )
            return tier, 0, False
        if first.city is None or first.city != second.city:
            return None
        travel, estimated = library_travel(first.key[0], second.key[0])
        return (3, travel, estimated) if travel is not None else None

    libraries = {desk.key[0]: desk.room.library for desk in desks}

    @cache
    def library_travel(a, b):
        key = f"{a}/{b}"
        if routing is not None and key in routing.travel_minutes:
            return routing.travel_minutes[key], False
        return _travel(libraries[a], libraries[b]), True

    prefixes, suffixes = defaultdict(list), defaultdict(list)
    groups = [None, defaultdict(list), defaultdict(list), defaultdict(list)]
    starts = set()
    for i, desk in enumerate(desks):
        for until in desk.windows.get(0, ()):
            if until < p.duration:
                prefixes[until].append(i)
        for since, ends in desk.windows.items():
            starts.add(since)
            if p.duration in ends:
                suffixes[since].append(i)
            for tier, key in (
                (1, desk.physical_room),
                (2, desk.key[0]),
                (3, desk.city),
            ):
                if key is not None:
                    groups[tier][(since, key)].append(i)

    def key_for(desk, tier):
        return (None, desk.physical_room, desk.key[0], desk.city)[tier]

    # Order endpoint pairs by gap, so one-hop scores are globally ordered
    # within each scope. Bucket by location before touching desk pairs.
    endpoint_pairs = sorted(
        (b - a, a, b)
        for a in prefixes
        for b in suffixes
        if b >= a and b - a <= max(waits)
    )
    for tier in range(1, scope_limit + 1):
        stop = False
        for gap, a, b in endpoint_pairs:
            if gap > waits[tier]:
                continue
            if len(found) == limit and (tier, 10 + gap) >= (
                found[-1].tier,
                found[-1].burden,
            ):
                limited = True
                break
            for first in prefixes[a]:
                for second in groups[tier].get((b, key_for(desks[first], tier)), ()):
                    if p.duration not in desks[second].windows[b]:
                        continue
                    move = movement(first, second)
                    if move is None or move[0] != tier or move[1] > gap:
                        continue
                    add(Path((Leg(first, 0, a), Leg(second, b, p.duration)), tier, gap))
                    if (
                        len(found) == limit
                        and found[-1].tier == tier
                        and found[-1].burden <= 10 + gap
                    ):
                        limited = True
                        stop = True
                        break
                if stop:
                    break
            if stop:
                break

    if hop_limit > 1:
        # A second hop costs at least 20. If K better results already exist,
        # that scope cannot improve the answer; no intermediate graph is built.
        start_times = sorted(starts)
        for target in range(1, scope_limit + 1):
            if len(found) == limit and (target, 20) >= (
                found[-1].tier,
                found[-1].burden,
            ):
                continue
            frontier = [
                Path((Leg(i, 0, until),))
                for until, indices in prefixes.items()
                for i in indices
            ]
            for hops in range(1, hop_limit + 1):
                states = defaultdict(list)
                for path in frontier:
                    last = path.legs[-1]
                    max_wait = max(waits[1 : target + 1])
                    since_times = start_times[
                        bisect_left(start_times, last.end) : bisect_right(
                            start_times, last.end + max_wait
                        )
                    ]
                    for since in since_times:
                        gap = since - last.end
                        for tier in range(1, target + 1):
                            if gap > waits[tier]:
                                continue
                            for other in groups[tier].get(
                                (since, key_for(desks[last.desk], tier)), ()
                            ):
                                move = movement(last.desk, other)
                                if move is None or move[0] != tier or move[1] > gap:
                                    continue
                                widest = max(path.tier, tier)
                                burden = 10 * hops + path.gap + gap
                                if len(found) == limit and (widest, burden) >= (
                                    found[-1].tier,
                                    found[-1].burden,
                                ):
                                    limited = True
                                    continue
                                for until in desks[other].windows[since]:
                                    candidate = Path(
                                        (*path.legs, Leg(other, since, until)),
                                        widest,
                                        path.gap + gap,
                                    )
                                    if until == p.duration:
                                        if hops >= 2 and widest == target:
                                            add(candidate)
                                    elif (
                                        hops < hop_limit
                                        and until + p.min_stay_duration <= p.duration
                                    ):
                                        key = other, until, widest
                                        labels = states[key]
                                        # Same desk/end/hop count/scope has identical
                                        # feasible futures; only K best prefixes matter.
                                        if candidate not in labels:
                                            labels.append(candidate)
                                            labels.sort(key=lambda value: value.rank)
                                            del labels[limit:]
                frontier = [path for paths in states.values() for path in paths]
                if not frontier:
                    break
    # Duplicate complete routes can arise from scope-specific passes.
    unique = {path.legs_key: path for path in found}
    paths = sorted(unique.values(), key=lambda value: value.rank)
    return [_itinerary(path, desks, p, movement) for path in paths], limited


def _itinerary(path, desks, p, movement):
    origin = p.start.astimezone(UTC)

    def timestamp(minute, index):
        from zoneinfo import ZoneInfo

        return (origin + timedelta(minutes=minute)).astimezone(
            ZoneInfo(desks[index].desk.site_timezone)
        )

    stays = [
        Match(
            library=desks[leg.desk].room.library,
            room=desks[leg.desk].room.room,
            desks=[desks[leg.desk].desk, *desks[leg.desk].companions],
            start=timestamp(leg.start, leg.desk),
            end=timestamp(leg.end, leg.desk),
        )
        for leg in path.legs
    ]
    transfers = []
    for first, second in zip(path.legs, path.legs[1:]):
        tier, travel, estimated = movement(first.desk, second.desk)
        transfers.append(
            Transfer(
                start=timestamp(first.end, first.desk),
                end=timestamp(second.start, second.desk),
                scope=SCOPES[tier],
                gap_minutes=second.start - first.end,
                travel_minutes=travel,
                travel_estimated=estimated,
            )
        )
    score = (
        100.0
        if path.tier == 0
        else (100 - 25 * path.tier) + 24 / (1 + path.burden / 60)
    )
    return Itinerary(
        start=stays[0].start,
        end=stays[-1].end,
        stays=stays,
        transfers=transfers,
        hops=len(stays) - 1,
        scope=SCOPES[path.tier],
        seated_minutes=p.duration - path.gap,
        gap_minutes=path.gap,
        score=score,
    )
